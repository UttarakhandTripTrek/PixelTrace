import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from pixeltrace.connectors.site_file import load_site, parse_site, read_site
from pixeltrace.storage.catalog import access
from pixeltrace.web.evidence import evidence_page

ROOT = Path(__file__).resolve().parents[1]
DUMP = r"""
INSERT INTO `t_posts`
  (`ID`,`post_type`,`post_title`,`post_name`,`post_content`,`post_excerpt`,`post_status`,`guid`,`post_parent`,`post_date`) VALUES
  (12,'attachment','Camp','camp','','Tents','inherit','https://example.org/wp-content/uploads/2017/camp-scaled.jpg',16,'2017-06-14 06:59:54'),
  (16,'page','Roopkund Trek','roopkund-trek','<p>Day two</p><img class="wp-image-12" alt="Our camp">','','publish','https://example.org/?page_id=16',0,'2016-01-01 00:00:00');
INSERT INTO `t_users` VALUES (1,'private@example.org');
INSERT INTO `t_postmeta` VALUES
  (1,12,'_wp_attached_file','2017/camp-scaled.jpg'),
  (2,12,'_wp_attachment_metadata','a:3:{s:5:"sizes";a:1:{s:6:"medium";a:1:{s:4:"file";s:16:"camp-300x200.jpg";}}s:10:"image_meta";a:3:{s:6:"camera";s:9:"Canon 60D";s:17:"created_timestamp";s:10:"1460544382";s:3:"iso";s:3:"100";}s:14:"original_image";s:8:"camp.jpg";}'),
  (3,16,'_yoast_wpseo_focuskw','roopkund trek');
"""


def site(*photos, **more):
    return json.dumps({"format": "pixeltrace-site", "version": 1, "photos": photos, **more})


class SiteFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def command(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-m", "pixeltrace", *map(str, args),
                                 *(["--places", "places/himalaya.yaml"] if args[0] == "evidence" else [])], cwd=ROOT,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        return json.loads(result.stdout) if ok else result.stderr

    def media(self, name, *files):
        folder = self.root / name
        for index, path in enumerate(files):
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            Image.effect_noise((120 + 40 * index, 80 + 30 * index), 60).convert("RGB").save(target)
        return folder

    def problem(self, text):
        with self.assertRaises(ValueError) as caught:
            parse_site(text, "site.json")
        return str(caught.exception)

    def test_problems_say_where_and_what_to_write(self):
        self.assertIn('photos number 2 (a.jpg), alt: PixelTrace does not know this field. Did you mean "alt_text"?',
                      self.problem(site({"file": "b.jpg"}, {"file": "a.jpg", "alt": "Hill"})))
        self.assertIn('Put details that the format does not know under "extra".',
                      self.problem(site({"file": "a.jpg", "weather": "rain"})))
        self.assertIn("needs a file or a url", self.problem(site({"title": "Hill"})))
        self.assertIn("write a path inside the photo folder", self.problem(site({"file": "../a.jpg"})))
        self.assertIn("write a date such as", self.problem(site({"file": "a.jpg", "uploaded": "31/05/2024"})))
        self.assertIn('no page has the id "9"', self.problem(site({"file": "a.jpg", "uploaded_for": "9"})))
        self.assertIn('format: write "pixeltrace-site"', self.problem('{"format": "x", "version": 1, "photos": [{"file": "a"}]}'))
        self.assertIn("reads version 1", self.problem('{"format": "pixeltrace-site", "version": 2, "photos": [{"file": "a"}]}'))
        self.assertIn("is not valid JSON", self.problem("{"))
        self.assertIn("photos: this field is missing", self.problem('{"format": "pixeltrace-site", "version": 1}'))
        self.assertIn("and 5 more", self.problem(site(*({"title": "x"} for _ in range(15)))))

    def test_example_is_valid_and_its_photos_are_found(self):
        example = ROOT / "docs" / "site-file.example.json"
        self.assertEqual(self.command("check", example)["photos"], 2)
        media = self.media("photos", "2024/05/lake.jpg", "2024/05/bridge.jpg")
        database = self.root / "catalog.db"
        report = self.command("scan", "--media", media, "--db", database, "--site-data", example)
        self.assertEqual(report["wordpress"], {"attachments": 2, "matched_files": 2, "ambiguous_files": 0})
        for stage in ("group", "evidence"):
            self.command(stage, "--db", database)
        with access(database) as db:
            shown = {item["path"]: {row["label"]: row["value"] for row in item["site"]}
                     for item in evidence_page(db, {})["items"]}
        self.assertEqual(shown["2024/05/lake.jpg"]["Event"], "Spring ride 2024")
        self.assertEqual(shown["2024/05/lake.jpg"]["Settings"], "1/200 s · f/5.6 · ISO 100")
        self.assertEqual(shown["2024/05/bridge.jpg"]["Name"], "Old bridge")

    def test_address_that_fits_two_photos_is_not_guessed(self):
        path = self.root / "site.json"
        path.write_text(site({"url": "https://example.org/a/hill.jpg"}, {"url": "https://example.org/b/hill.jpg"}))
        index, count = read_site(path)
        self.assertEqual((count, len(index["hill.jpg"]), len(index["a/hill.jpg"])), (2, 2, 1))

    def test_converted_wordpress_gives_the_same_result_as_reading_it_directly(self):
        dump = self.root / "dump.sql"
        dump.write_text(DUMP)
        converted = self.root / "site.json"
        self.assertEqual(self.command("connect", "wordpress", dump, converted)["photos"], 1)
        self.assertIn("exists", self.command("connect", "wordpress", dump, converted, ok=False))
        self.assertNotIn("private@example.org", converted.read_text())
        self.assertEqual(load_site(converted).photos[0].original_file, "2017/camp.jpg")
        # The photo folder is one year inside the uploads folder.
        media = self.media("uploads/2017", "camp-300x200.jpg", "camp-scaled.jpg", "camp.jpg")
        results = []
        for flag, source in (("--wp-export", dump), ("--site-data", converted)):
            database = self.root / f"{source.stem}.db"
            self.command("scan", "--media", media, "--db", database, flag, source)
            for stage in ("group", "evidence", "label"):
                self.command(stage, "--db", database)
            with access(database) as db:
                members = [tuple(row) for row in db.execute("SELECT path,relation,match_method FROM group_members ORDER BY path")]
                clues = sorted(tuple(row) for row in db.execute("SELECT source,raw_text,place_id,strength FROM evidence"))
                results.append((members, clues, evidence_page(db, {})["items"]))
        self.assertEqual(len(results[0][0]), 3)
        self.assertEqual(results[0], results[1])


if __name__ == "__main__":
    unittest.main()
