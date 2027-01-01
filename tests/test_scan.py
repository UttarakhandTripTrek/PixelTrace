import csv
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from PIL import Image


class ScanAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.media = self.root / "photos"
        self.media.mkdir()
        self.db = self.root / "catalog.db"

    def image(self, relative, exif=None):
        path = self.media / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        kwargs = {"exif": exif} if exif else {}
        with Image.new("RGB", (12, 8), "red") as image:
            image.save(path, **kwargs)
        return path

    def run_scan(self, *flags, ok=True):
        result = subprocess.run(
            [sys.executable, "-m", "pixeltrace", "scan", "--media", str(self.media),
             "--db", str(self.db), *flags],
            capture_output=True, text=True, timeout=15,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return result.stderr

    def test_read_only_inventory_and_corrupt_file_isolation(self):
        from PIL.TiffImagePlugin import IFDRational

        exif = Image.Exif()
        exif[36867] = "2020:01:01 01:02:03"
        exif[34853] = {
            1: "N", 2: (IFDRational(30), IFDRational(2), IFDRational(1)),
            3: "E", 4: (IFDRational(78), IFDRational(3), IFDRational(1)),
        }
        original = self.image("original.jpg", exif)
        self.image("valid.png")
        for index in range(5):
            (self.media / f"broken{index}.jpg").write_bytes(b"corrupt")
        (self.media / "notes.txt").write_text("notes")
        (self.media / ".DS_Store").write_bytes(b"hidden")
        (self.media / "linked.jpg").symlink_to(original)
        checksums = {p: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in self.media.iterdir() if p.is_file()}

        report = self.run_scan("--limit", "500")

        self.assertEqual(report["files_selected"], 8)
        self.assertEqual(report["extensions"], {".jpg": 6, ".png": 1, ".txt": 1})
        self.assertEqual(report["decoded_formats"], {"JPEG": 1, "PNG": 1})
        self.assertEqual(report["exif"], {
            "decoded_images": 2, "with_exif": 1, "with_capture_time": 1, "with_gps": 1,
        })
        self.assertEqual(report["unsupported_files"], 1)
        self.assertEqual([error["path"] for error in report["errors"]],
                         [f"broken{i}.jpg" for i in range(5)])
        with sqlite3.connect(self.db) as db:
            row = db.execute("SELECT sha256, width, height, gps_latitude FROM files WHERE path = ?",
                             ("original.jpg",)).fetchone()
        self.assertEqual(row[:3], (checksums[original], 12, 8))
        self.assertAlmostEqual(row[3], 30 + 2/60 + 1/3600)
        self.assertEqual(checksums, {p: hashlib.sha256(p.read_bytes()).hexdigest()
                                     for p in self.media.iterdir() if p.is_file()})

    def test_kill_resume_limit_and_changed_file(self):
        for name in ("a.jpg", "b.jpg", "c.jpg"):
            self.image(name)
        marker = self.root / "parked"
        script = """
import sys, time
from pathlib import Path
from pixeltrace import scan

scan_file = scan.scan_file
def park(path):
    if path.name == 'b.jpg':
        Path(sys.argv[3]).touch()
        time.sleep(60)
    return scan_file(path)

scan.scan_file = park
scan.inventory(Path(sys.argv[1]), Path(sys.argv[2]), limit=500)
"""
        with subprocess.Popen([sys.executable, "-c", script, str(self.media),
                               str(self.db), str(marker)]) as process:
            try:
                deadline = time.monotonic() + 10
                while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)

        limited = self.run_scan("--limit", "1")
        self.assertEqual((limited["files_selected"], limited["scanned"], limited["reused"]),
                         (1, 0, 1))
        self.assertTrue(limited["limited"])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT path FROM latest_inventory").fetchall(), [("a.jpg",)])
        resumed = self.run_scan("--limit", "500")
        self.assertEqual((resumed["scanned"], resumed["reused"]), (2, 1))
        self.assertEqual(self.run_scan()["reused"], 3)
        (self.media / "a.jpg").write_bytes(b"changed")
        changed = self.run_scan()
        self.assertEqual((changed["scanned"], changed["reused"]), (1, 2))
        self.assertEqual(changed["errors"][0]["path"], "a.jpg")
        (self.media / "c.jpg").unlink()
        self.run_scan()
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT path FROM latest_inventory ORDER BY path").fetchall(),
                             [("a.jpg",), ("b.jpg",)])

    def test_wxr_exact_paths_and_distinct_sample_provenance(self):
        self.image("2024/01/same file.jpg")
        self.image("2024/02/same file.jpg")
        sources = self.media / "sources.csv"
        with sources.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["filename", "source_page", "image_url", "site_alt_text"])
            writer.writerow(["photos/2024/02/same file.jpg", "https://example.org/story",
                             "https://example.org/image.jpg", "A sample clue"])

        export = self.root / "export.xml"
        export.write_text("""<rss xmlns:wp="http://wordpress.org/export/1.2/">
  <channel><item><title>Attachment title</title>
    <wp:post_type>attachment</wp:post_type><wp:post_id>12</wp:post_id>
    <wp:postmeta><wp:meta_key>_wp_attached_file</wp:meta_key>
      <wp:meta_value>2024/01/same file.jpg</wp:meta_value></wp:postmeta>
    <wp:postmeta><wp:meta_key>_wp_attachment_image_alt</wp:meta_key>
      <wp:meta_value>Attachment clue</wp:meta_value></wp:postmeta>
  </item></channel></rss>""")
        report = self.run_scan("--wp-export", str(export), "--sources-csv", str(sources))
        self.assertEqual(report["files_selected"], 2)
        self.assertEqual(report["wordpress"]["attachments"], 1)
        self.assertEqual(report["wordpress"]["matched_files"], 1)
        self.assertEqual(report["sources_csv"]["matched_files"], 1)

        without_inputs = self.run_scan()
        self.assertEqual(without_inputs["reused"], 2)
        self.assertIsNone(without_inputs["wordpress"])
        self.assertIsNone(without_inputs["sources_csv"])
        with sqlite3.connect(self.db) as db:
            inputs = db.execute("SELECT wp_attachment_id, sources_json FROM files ORDER BY path").fetchall()
        self.assertEqual(inputs, [(None, "[]"), (None, "[]")])

    def test_catalog_must_be_outside_media(self):
        self.db = self.media / "catalog.db"
        self.assertIn("outside the media folder", self.run_scan(ok=False))
        self.assertFalse(self.db.exists())

    def test_wxr_generated_file_and_post_usage(self):
        self.image("2024/01/hill.jpg")
        self.image("2024/01/hill-300x200.jpg")
        export = self.root / "export.xml"
        export.write_text("""<rss xmlns:wp="http://wordpress.org/export/1.2/"
          xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel>
            <item><title>Trail journal</title><link>https://example.org/trail</link>
              <wp:post_type>post</wp:post_type><content:encoded><![CDATA[
              <p>We reached the ridge.</p><figure><img class="wp-image-12"
              src="https://example.org/wp-content/uploads/2024/01/hill-300x200.jpg"
              alt="A red ridge"><figcaption>Looking north</figcaption></figure>
              ]]></content:encoded></item>
            <item><wp:post_type>attachment</wp:post_type><wp:post_id>12</wp:post_id>
              <wp:postmeta><wp:meta_key>_wp_attached_file</wp:meta_key>
                <wp:meta_value>2024/01/hill.jpg</wp:meta_value></wp:postmeta>
              <wp:postmeta><wp:meta_key>_wp_attachment_metadata</wp:meta_key>
                <wp:meta_value>s:4:"file";s:16:"hill-300x200.jpg";</wp:meta_value>
              </wp:postmeta>
            </item>
          </channel></rss>""")
        report = self.run_scan("--wp-export", str(export))
        self.assertEqual(report["wordpress"]["matched_files"], 2)
        with sqlite3.connect(self.db) as db:
            attachment_id, metadata = db.execute(
                "SELECT wp_attachment_id,wordpress_json FROM files WHERE path=?",
                ("2024/01/hill-300x200.jpg",),
            ).fetchone()
        usage = json.loads(metadata)["usages"][0]
        self.assertEqual(attachment_id, 12)
        self.assertEqual((usage["caption"], usage["context"]), ("Looking north", "We reached the ridge."))

    def test_sql_import_matches_attachments_usage_terms_and_ignores_unrelated_tables(self):
        self.image("2024/01/hill.jpg")
        self.image("2024/01/hill-300x200.jpg")
        export = self.root / "archive.sql"
        export.write_text(r"""
-- Ordinary mysqldump data with explicit columns.
INSERT INTO `trail_users` VALUES (1,'private@example.org');
INSERT INTO `trail_posts`
  (`ID`,`post_type`,`post_title`,`post_content`,`post_excerpt`,`post_status`,`guid`) VALUES
  (12,'attachment','Hiker\'s hill','A description','A caption','inherit','https://example.org/?p=12'),
  (16,'post','Trail journal','<p>North; ridge</p><img class="wp-image-12" alt="Red ridge" src="/wp-content/uploads/2024/01/hill-300x200.jpg">','','publish','https://example.org/?p=16');
INSERT INTO `trail_postmeta` VALUES
  (1,12,'_wp_attached_file','2024/01/hill.jpg'),
  (2,12,'_wp_attachment_metadata','s:4:"file";s:16:"hill-300x200.jpg";'),
  (3,12,'_wp_attachment_image_alt','It''s a ridge');
INSERT INTO `trail_terms` VALUES (5,'Hiking','hiking',0);
INSERT INTO `trail_term_taxonomy` VALUES (8,5,'category','',0,1);
INSERT INTO `trail_term_relationships` VALUES (16,8,0);
""")
        report = self.run_scan("--wp-export", str(export))
        self.assertEqual(report["wordpress"]["matched_files"], 2)
        with sqlite3.connect(self.db) as db:
            metadata = db.execute("SELECT wordpress_json FROM files ORDER BY path LIMIT 1").fetchone()[0]
        self.assertNotIn("private@example.org", metadata)
        attachment = json.loads(metadata)
        self.assertEqual((attachment["title"], attachment["alt_text"]), ("Hiker's hill", "It's a ridge"))
        self.assertEqual(attachment["usages"][0]["context"], "North; ridge")
        self.assertEqual(attachment["usages"][0]["terms"], ["Hiking"])

        multisite = self.root / "multisite.sql.gz"
        with gzip.open(multisite, "wt", encoding="utf-8") as handle:
            handle.write(export.read_text())
            handle.write("CREATE TABLE `other_posts` (`ID` bigint);\n")
        self.assertIn("multiple WordPress sites", self.run_scan("--wp-export", str(multisite), ok=False))
        report = self.run_scan("--wp-export", str(multisite), "--wp-prefix", "trail_")
        self.assertEqual(report["wordpress"]["matched_files"], 2)

    def test_wordpress_page_and_camera_data_become_evidence(self):
        from pixeltrace.agents.evidence.worker import collect
        from pixeltrace.agents.grouping.worker import grouped
        from pixeltrace.storage.catalog import access
        from pixeltrace.web.evidence import evidence_page

        self.image("WA0001.jpg")
        export = self.root / "archive.sql"
        export.write_text(r"""
INSERT INTO `t_posts`
  (`ID`,`post_type`,`post_title`,`post_name`,`post_content`,`post_excerpt`,`post_status`,`guid`,`post_parent`,`post_date`) VALUES
  (12,'attachment','WA0001','wa','','','inherit','https://example.org/wp-content/uploads/WA0001.jpg',16,'2017-06-14 06:59:54'),
  (16,'page','Roopkund Trek','roopkund-trek','Text','','publish','https://example.org/?page_id=16',0,'2016-01-01 00:00:00');
INSERT INTO `t_postmeta` VALUES
  (1,12,'_wp_attached_file','WA0001.jpg'),
  (2,12,'_wp_attachment_metadata','a:1:{s:10:"image_meta";a:5:{s:8:"aperture";s:3:"5.6";s:6:"camera";s:9:"Canon 60D";s:17:"created_timestamp";s:10:"1460544382";s:3:"iso";s:3:"100";s:13:"shutter_speed";s:5:"0.005";}}'),
  (3,16,'_yoast_wpseo_focuskw','roopkund trek');
""")
        self.run_scan("--wp-export", str(export))
        with access(self.db) as db:
            grouped(db)
            collect(db, Path("places/himalaya.yaml"))
            page = evidence_page(db, {})
        rows = {row["label"]: row for row in page["items"][0]["site"]}
        self.assertEqual(rows["Uploaded for page"]["value"], "Roopkund Trek")
        self.assertIn("Points to Roopkund", rows["Uploaded for page"]["use"])
        self.assertEqual(rows["Page keyword"]["value"], "roopkund trek")
        self.assertEqual((rows["Camera"]["value"], rows["Settings"]["value"], rows["Taken on"]["value"]),
                         ("Canon 60D", "1/200 s · f/5.6 · ISO 100", "2016-04-13 10:46"))
        self.assertEqual(rows["Uploaded on"]["value"], "2017-06-14")
        self.assertFalse(rows["Name"]["used"])
        self.assertEqual(page["used"], {"text": 0, "place": 1, "camera": 1})

    def test_catalog_cannot_be_reused_for_another_media_root(self):
        self.run_scan()
        self.media = self.root / "another"
        self.media.mkdir()
        self.assertIn("different media folder", self.run_scan(ok=False))


if __name__ == "__main__":
    unittest.main()
