import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from PIL import Image

from pixeltrace.connectors.registry import connector_for, site_text
from pixeltrace.workflow.website import Website


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def table(self, text, encoding="utf-8"):
        path = self.root / "photos.csv"
        path.write_bytes(text.encode(encoding))
        return site_text(path, "csv")[1]

    def test_table_becomes_photos_with_their_pages(self):
        site = self.table("\ufeffFilename;Alt text;page_url;page_title;taken;Weather\r\n"
                          "a.jpg;Lake at dawn;https://example.org/one;One;2024-05-31;rain\r\n"
                          "a.jpg;;https://example.org/two;Two;;\r\n\r\n"
                          "b.jpg;\"Two; lines\nhere\";;;;\r\n")
        lake, other = site.photos
        self.assertEqual((lake.file, lake.alt_text, lake.camera.taken, lake.extra),
                         ("a.jpg", "Lake at dawn", "2024-05-31", {"Weather": "rain"}))
        self.assertEqual([use.page for use in lake.used_on], ["https://example.org/one", "https://example.org/two"])
        self.assertEqual([page.title for page in site.pages], ["One", "Two"])
        self.assertEqual(other.alt_text, "Two; lines\nhere")

    def test_table_problems_are_explained(self):
        for text, expected, encoding in (
                ("title,alt\nx,y\n", "one of them must be", "utf-8"), ("file,title\n", "no photos", "utf-8"),
                ("", "first line must name", "utf-8"), ("file,title\n,Hill\n", "Line 2 names no photo", "utf-8"),
                ("file,title\na.jpg,Hill, big\n", "Put quotes around", "utf-8"),
                ("file,alt,alt_text\na.jpg,x,y\n", "Two columns mean", "utf-8"),
                ("file,title\na.jpg,Café\n", "CSV UTF-8", "latin-1"), ("file,taken\na.jpg,31/05/2024\n", "write a date", "utf-8")):
            with self.subTest(expected), self.assertRaisesRegex(ValueError, expected):
                self.table(text, encoding)

    def test_file_kind_comes_from_its_name(self):
        self.assertEqual([connector_for(name) for name in ("a.SQL", "a.sql.gz", "a.xml", "a.csv", "a.json")],
                         ["wordpress"] * 3 + ["csv", "json"])
        with self.assertRaisesRegex(ValueError, "can't read this kind"):
            connector_for("photos.zip")

    def website(self):
        media = self.root / "photos"
        media.mkdir(exist_ok=True)
        for name in ("a.jpg", "b.jpg"):
            Image.new("RGB", (30, 20)).save(media / name)
        self.settings = SimpleNamespace(media=media, db=self.root / "data" / "catalog.db", site_data=None,
                                        wp_export=self.root / "dump.sql", wp_prefix="wp_")
        return Website(self.settings)

    def send(self, website, name, text):
        data = text.encode()
        return website.receive(io.BytesIO(data), len(data), name)

    def test_connected_file_replaces_the_configured_one_until_it_is_disconnected(self):
        website = self.website()
        self.assertEqual(website.status()["from"], "config")
        found = self.send(website, "my.csv", "file,title\na.jpg,Lake\nc.jpg,Hill\n")
        self.assertEqual((found["matched"], found["files"], found["photos"]), (1, 2, 2))
        self.assertEqual(found["examples"][0]["title"], "Lake")
        # Nothing changes before the person accepts it, and the upload is gone.
        self.assertEqual(self.settings.wp_export, self.root / "dump.sql")
        self.assertEqual([path.name for path in (self.root / "data").iterdir()], ["catalog-website-new.json"])
        with self.assertRaisesRegex(ValueError, "no longer waiting"):
            website.use("other")
        website.use(found["id"])
        self.assertEqual((self.settings.site_data, self.settings.wp_export, self.settings.wp_prefix), (website.saved, None, None))
        self.assertEqual(json.loads(website.saved.read_text())["format"], "pixeltrace-site")
        # A restart keeps it.
        again = self.website()
        self.assertEqual((again.status()["name"], self.settings.site_data), ("my.csv", again.saved))
        again.forget()
        self.assertEqual((again.status()["from"], self.settings.site_data), ("config", None))

    def test_broken_file_leaves_everything_as_it_was(self):
        website = self.website()
        for name, text in (("x.json", '{"photos": 1}'), ("x.xml", "<a>"), ("x.sql", "nothing"), ("x.sql.gz", "nothing")):
            with self.subTest(name), self.assertRaises(ValueError):
                self.send(website, name, text)
        with self.assertRaisesRegex(ValueError, "did not arrive completely"):
            website.receive(io.BytesIO(b"file"), 50, "a.csv")
        self.assertEqual(list((self.root / "data").iterdir()), [])
        self.assertEqual(website.status()["from"], "config")

    def test_file_that_fits_no_photo_shows_both_paths(self):
        found = self.send(self.website(), "x.csv", "file\n2024/z.jpg\n")
        self.assertEqual((found["matched"], found["unmatched"], found["listed"]), (0, ["a.jpg", "b.jpg"], ["2024/z.jpg"]))


if __name__ == "__main__":
    unittest.main()
