from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.test import EnvironBuilder

from pixeltrace.agents.grouping import grouped
from pixeltrace.agents.inventory.worker import inventory
from pixeltrace.intake.archive import add_to_archive, url_filename
from pixeltrace.storage.catalog import access, read_catalog
from pixeltrace.web.uploads import import_folder


class ArchiveIntakeTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.archive = self.root / "archive"
        self.archive.mkdir()
        self.settings = SimpleNamespace(download_max_mb=1, download_timeout_seconds=2)

    def test_adds_folder_subtree_by_symlink_without_copying(self):
        source = self.root / "source"
        (source / "hike").mkdir(parents=True)
        original = source / "hike" / "photo.png"
        Image.new("RGB", (8, 8), "orange").save(original)
        (source / "notes.txt").write_text("notes")

        result = add_to_archive(str(source), self.archive, self.settings)

        batch = self.archive / result["directory"]
        self.assertEqual((result["added"], result["skipped"]), (1, 0))
        self.assertTrue(batch.is_symlink())
        self.assertEqual(batch.resolve(), source.resolve())
        self.assertEqual((batch / "hike" / "photo.png").read_bytes(), original.read_bytes())
        self.assertEqual(list(self.archive.iterdir()), [batch])

        catalog = self.root / "catalog.db"
        report = inventory(self.archive, catalog)
        self.assertEqual(report["files_selected"], 2)
        with access(catalog) as db:
            self.assertEqual(grouped(db)["ready_groups"], 1)
        with self.assertRaisesRegex(ValueError, "outside the watched archive"):
            add_to_archive(str(self.root), self.archive, self.settings)

    def test_direct_url_keeps_downloaded_bytes_and_import_provenance(self):
        image = BytesIO()
        Image.new("RGB", (8, 8), "blue").save(image, format="PNG")
        data = image.getvalue()
        response = BytesIO(data)
        response.headers = {"Content-Length": str(len(data))}

        base_url = "https://photos.example.test/wp-content/uploads/2018/10/north-ridge.jpg"
        with patch("pixeltrace.intake.sources.build_opener") as opener:
            opener.return_value.open.return_value = response
            result = add_to_archive(base_url + "?signature=private#preview", self.archive, self.settings)

        self.assertEqual(result["added"], 1)
        imported = self.archive / result["directory"] / "north-ridge.png"
        self.assertEqual(imported.read_bytes(), data)

        catalog = self.root / "catalog.db"
        attachment = {"id": 42, "url": base_url}
        with patch("pixeltrace.agents.inventory.worker.read_wordpress", return_value=(
            {"2018/10/north-ridge.jpg": {42: attachment, 99: {"url": base_url.replace("photos.", "another.")}}},
            2,
        )):
            export = self.root / "wordpress.xml"
            export.touch()
            report = inventory(self.archive, catalog, wp_export=export)
        self.assertEqual(report["files_selected"], 1)
        with read_catalog(catalog) as db:
            file = db.execute("SELECT * FROM files").fetchone()
            self.assertEqual(file["wp_attachment_id"], 42)
            self.assertIn(base_url, file["sources_json"])
            self.assertNotIn("private", file["sources_json"])
            self.assertNotIn("#preview", file["sources_json"])

    def test_jpeg_url_preserves_the_original_filename(self):
        self.assertEqual(url_filename("https://example.test/trek/kedarkantha-trekking.jpg", "JPEG"),
                         "kedarkantha-trekking.jpg")
        self.assertEqual(url_filename("https://example.test/trek/Har%20Ki%20Dun", "JPEG"),
                         "Har Ki Dun.jpg")

    def upload(self, name, data, limit=100_000):
        builder = EnvironBuilder(method="POST", data={"photos": (BytesIO(data), name)})
        self.addCleanup(builder.close)
        env = builder.get_environ()
        return import_folder(env["wsgi.input"], env["CONTENT_TYPE"],
                             int(env["CONTENT_LENGTH"]), self.archive, limit)

    def test_browser_folder_preserves_relative_paths_and_bytes(self):
        image = BytesIO()
        Image.new("RGB", (8, 8), "green").save(image, format="PNG")
        result = self.upload("Trek/North ridge/view.png", image.getvalue())

        self.assertEqual(result["added"], 1)
        imported = self.archive / result["directory"] / "Trek/North ridge/view.png"
        self.assertEqual(imported.read_bytes(), image.getvalue())

    def test_browser_folder_rejects_traversal_and_oversize_uploads(self):
        with self.assertRaisesRegex(ValueError, "invalid relative path"):
            self.upload("../outside.png", b"photo")
        with self.assertRaises(RequestEntityTooLarge):
            self.upload("Folder/photo.png", b"photo", limit=1)
        self.assertEqual(list(self.archive.iterdir()), [])
