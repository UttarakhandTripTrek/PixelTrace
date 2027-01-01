"""Tests for the guided path: sort copies, confirm details, and quick refreshes."""

import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import unittest

from PIL import Image

from pixeltrace.agents.inventory.inputs import uploads_prefix
from pixeltrace.reporting.exporting import export_records, render_sizes
from pixeltrace.storage.catalog import access
from pixeltrace.storage.content import save_description, save_seo
from pixeltrace.storage.library import review_totals
from pixeltrace.storage.merged import merged_details
from pixeltrace.storage.review_tags import save_photo_tags
from pixeltrace.web.agents import agent_results
from pixeltrace.web.guide import approve, confirm, confirm_page, explain, reopen, settle_similar, sort_page, unapprove


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = sorted((ROOT / "photos/fixtures").glob("*.jpg"))


class GuideTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / "catalog.db"
        self.media = self.root / "photos"
        self.media.mkdir()

    def command(self, name, *args):
        result = subprocess.run(
            [sys.executable, "-m", "pixeltrace", name, "--db", str(self.db), *map(str, args),
             *(["--places", "places/himalaya.yaml"] if name in ("evidence", "pipeline") else [])],
            cwd=ROOT, capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def photo(self, index, name, crop=False):
        with Image.open(SAMPLES[index]) as source:
            image = source.convert("RGB")
        image.save(self.media / f"{name}.jpg", quality=93)
        if crop:
            image.crop((40, 30, image.width - 90, image.height - 60)).save(self.media / f"{name}-edit.jpg", quality=93)

    def test_photos_reach_confirm_only_after_approval(self):
        self.photo(13, "one", crop=True)
        self.photo(35, "two", crop=True)
        self.photo(2, "three")
        self.command("scan", "--media", self.media)
        self.assertEqual(self.command("group")["held_groups"], 2)
        for stage in ("evidence", "label"):
            self.command(stage)
        with access(self.db) as db, db:
            page = sort_page(db, {})
            self.assertEqual((page["bucket"], page["counts"]["choose"], page["counts"]["single"]), ("choose", 2, 1))
            self.assertEqual(confirm_page(db, {})["total"], 0)
            result = approve(db, {"all": "choose"})
            self.assertTrue(result["changed"])
            single = sort_page(db, {})["groups"][0]
            with self.assertRaises(ValueError):
                approve(db, {"items": [{"group_id": single["id"], "signature": "old"}]})
            first = approve(db, {"items": [{"group_id": single["id"], "signature": single["signature"],
                                            "path": "three.jpg"}]})
            self.assertFalse(first["changed"])
            self.assertEqual([group["original_file"] for group in confirm_page(db, {})["groups"]], ["three.jpg"])
            self.assertEqual(review_totals(db)["to_sort"], 0)
            self.assertEqual(review_totals(db)["to_confirm"], 3)
            unapprove(db, first)
            self.assertEqual(confirm_page(db, {})["total"], 0)
            self.assertEqual(sort_page(db, {})["bucket"], "single")
        # Approvals stay valid after the next full grouping.
        self.assertEqual(self.command("group")["held_groups"], 0)
        with access(self.db) as db:
            self.assertEqual(sort_page(db, {})["counts"]["done"], 2)

    def test_main_photos_chosen_before_approvals_existed_are_set_aside(self):
        self.photo(13, "one", crop=True)
        self.command("scan", "--media", self.media)
        self.command("group")
        with access(self.db) as db, db:
            approve(db, {"all": "choose"})
            db.execute("DROP TABLE group_approvals")
        with access(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM group_overrides").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM earlier_group_overrides").fetchone()[0], 2)
        self.assertEqual(self.command("group")["held_groups"], 1)

    def test_details_of_all_copies_reach_the_main_photo_and_every_size(self):
        with Image.open(SAMPLES[13]) as source:
            full = source.convert("RGB").resize((1200, 900), Image.Resampling.LANCZOS)
        full.save(self.media / "IMG_2041.jpg", quality=93)
        exif = Image.Exif()
        exif[271], exif[272], exif[36867] = "NIKON CORPORATION", "NIKON D90", "2013:07:10 07:14:07"
        full.resize((full.width // 2, full.height // 2)).save(self.media / "kedarkantha-camp.jpg", exif=exif)
        with (self.root / "sources.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["filename", "source_page", "image_url", "site_alt_text"])
            writer.writerow(["kedarkantha-camp.jpg", "https://x.example/camp", "", "Tents on the Kedarkantha trek"])
            writer.writerow(["IMG_2041.jpg", "", "", "https://x.example/IMG_2041.jpg"])
        self.command("scan", "--media", self.media, "--sources-csv", self.root / "sources.csv")
        for stage in ("group", "evidence", "label"):
            self.command(stage)
        with access(self.db) as db, db:
            group = sort_page(db, {})["groups"][0]
            details = {field: (item["value"], item["file"]) for field, item in group["details"].items()}
            copy = "kedarkantha-camp.jpg"
            self.assertEqual(group["pick"], "IMG_2041.jpg")
            self.assertEqual(details, {
                "title": ("kedarkantha camp", copy), "alt_text": ("Tents on the Kedarkantha trek", copy),
                "taken": ("2013-07-10 07:14", copy), "camera": ("NIKON D90", copy)})
            self.assertEqual(group["missing"], ["caption"])
            approve(db, {"items": [{"group_id": group["id"], "signature": group["signature"], "path": "IMG_2041.jpg"}]})
            item = confirm_page(db, {})["groups"][0]
            confirm(db, {"action": "confirm", "trek": "kedarkantha", "items": [
                {"group_id": item["id"], "version": item["version"], "texts": {"caption": "Evening at camp"},
                 "tags": ["Camp", "tents", "camp"]}]})
            records = export_records(db)
            self.assertEqual(agent_results(db)["summary"],
                             {"files": 2, "left": 0, "photos": 1, "sizes": 1, "exact": 0, "crops": 0, "joined": 0})
        self.assertEqual((records[0]["caption"], records[0]["camera"]), ("Evening at camp", "NIKON D90"))
        self.assertEqual(records[0]["tags"], ["camp", "tents"])
        rows = list(csv.DictReader(render_sizes(records).splitlines()))
        self.assertEqual([(row["file"], row["caption"], row["alt_text"]) for row in rows], [
            (name, "Evening at camp", "Tents on the Kedarkantha trek") for name in ("IMG_2041.jpg", copy)])

    def test_ai_drafts_offer_a_name_and_tags(self):
        self.photo(0, "IMG_2041")
        self.photo(2, "kedarkantha-camp")
        self.command("scan", "--media", self.media)
        self.command("group")
        with access(self.db) as db:
            files = db.execute("SELECT * FROM files ORDER BY path").fetchall()
        for file, draft in zip(files, ({"title": "Tents at dusk", "filename": "tents.jpg"}, {"title": "Snowy ridge", "filename": "ridge.jpg"})):
            save_description(self.db, file["sha256"], "one", "vision", "Tents.")
            save_seo(self.db, file, "one", {"revision": "one"}, "writer",
                     {**draft, "alt_text": "Tents", "caption": "Tents.", "tags": ["dusk", "tents"]})
        with access(self.db) as db, db:
            camera, named = (merged_details(db, row) for row in db.execute(
                "SELECT * FROM photo_groups WHERE active ORDER BY original_file"))
            self.assertEqual((camera["details"]["title"]["value"], camera["details"]["title"]["draft"]), ("Tents at dusk", True))
            self.assertEqual((named["details"]["title"]["value"], named["drafts"]["title"]), ("kedarkantha camp", "Snowy ridge"))
            self.assertEqual(camera["tags"], ["dusk", "tents"])
            # A removed tag does not come back from the draft.
            group = db.execute("SELECT * FROM photo_groups WHERE active ORDER BY original_file").fetchone()
            save_photo_tags(db, group, [])
            self.assertEqual(merged_details(db, group)["tags"], [])

    def test_lookalikes_are_joined_or_kept_apart(self):
        for index, name in enumerate(("a", "b", "c", "d")):
            self.photo(index, name)
        self.command("scan", "--media", self.media)
        self.command("group")
        with access(self.db) as db, db:
            db.executemany("INSERT OR REPLACE INTO unsure_matches VALUES (?,?,'test',.9)",
                           [("a.jpg", "b.jpg"), ("b.jpg", "c.jpg")])
            page = sort_page(db, {})
            self.assertEqual((page["bucket"], page["counts"]["similar"], page["counts"]["single"]), ("similar", 1, 1))
            groups = {group["original_file"]: group for group in page["sets"][0]["groups"]}
            shown = {group["id"]: group["signature"] for group in groups.values()}
            with self.assertRaises(ValueError):
                approve(db, {"items": [{"group_id": groups["a.jpg"]["id"], "signature": groups["a.jpg"]["signature"]}]})
            a, b = groups["a.jpg"]["id"], groups["b.jpg"]["id"]
            settle_similar(db, {"groups": shown, "join": [a, b], "best": b})
            page = sort_page(db, {})
            self.assertEqual((page["counts"]["similar"], page["counts"]["copies"], page["counts"]["single"]), (0, 1, 2))
            group = page["groups"][0]
            self.assertEqual((group["original_file"], len(group["members"])), ("b.jpg", 2))
            approve(db, {"all": "copies"})
        self.command("group")
        with access(self.db) as db:
            again = sort_page(db, {"bucket": ["done"]})["groups"]
            self.assertEqual([(item["id"], item["signature"]) for item in again], [(group["id"], group["signature"])])
        # A wrong join can be taken back, and the files are sorted again.
        with access(self.db) as db, db:
            with self.assertRaises(ValueError):
                reopen(db, {"group_id": group["id"], "signature": "old"})
            self.assertTrue(reopen(db, {"group_id": group["id"], "signature": group["signature"]})["regroup"])
        self.command("group")
        with access(self.db) as db:
            counts = sort_page(db, {})["counts"]
            self.assertEqual((counts["copies"], counts["single"], counts["done"]), (0, 4, 0))

    def test_enlarged_uploads_need_no_choice_but_real_detail_does(self):
        with Image.open(SAMPLES[0]) as source:
            full = source.convert("RGB").resize((1200, 900), Image.Resampling.LANCZOS)
        small = full.resize((480, 360), Image.Resampling.LANCZOS)
        small.save(self.media / "blurry.jpg", quality=90)
        with Image.open(self.media / "blurry.jpg") as image:
            image.crop((60, 0, 420, 360)).resize((800, 800), Image.Resampling.LANCZOS).save(
                self.media / "blurry-800x800.jpg", quality=82)
        # The larger file of this photo is the better one, so a person must still see it.
        with Image.open(SAMPLES[1]) as source:
            sharp = source.convert("RGB")
        noise = Image.effect_noise((1200, 900), 60).convert("RGB")
        sharp = Image.blend(sharp.resize((1200, 900), Image.Resampling.LANCZOS), noise, .3)
        sharp.save(self.media / "sharp-1200x900.jpg", quality=92)
        sharp.resize((480, 360), Image.Resampling.LANCZOS).save(self.media / "sharp.jpg", quality=90)
        self.command("scan", "--media", self.media)
        self.command("group")
        with access(self.db) as db:
            found = {row["path"]: row["match_method"] for row in db.execute("SELECT * FROM group_members")}
            page = sort_page(db, {"bucket": ["choose"]})
            self.assertEqual([group["pick"] for group in page["groups"]], ["sharp-1200x900.jpg"])
            self.assertIn("largest real photo", page["groups"][0]["reason"])
            with db:
                self.assertEqual(len(approve(db, {"all": "choose"})["signatures"]), 1)
            self.assertIn("sharp-1200x900.jpg", [row["original_file"] for row in db.execute(
                "SELECT original_file FROM workflow_ready_groups")])
        self.assertEqual(found["blurry-800x800.jpg"], "generated_size")
        self.assertNotEqual(found["sharp-1200x900.jpg"], "generated_size")

    def test_square_scaled_file_needs_no_choice(self):
        with Image.open(SAMPLES[2]) as source:
            full = source.convert("RGB").resize((3600, 2700), Image.Resampling.BICUBIC)
        full.save(self.media / "peak.jpg", quality=85)
        full.crop((450, 0, 3150, 2700)).resize((2560, 2560)).save(self.media / "peak-scaled.jpg", quality=82)
        self.command("scan", "--media", self.media)
        report = self.command("group")
        self.assertEqual((report["groups"], report["held_groups"]), (1, 0))

    def test_group_summary_states_the_reason(self):
        def member(path, width, height, relation):
            return {"path": path, "width": width, "height": height, "relation": relation,
                    "match_method": "perceptual_hash_and_pixels"}

        original = member("04/hill.jpg", 1000, 750, "original")
        group = {"original_file": original["path"], "grouping_ready": False, "members": [
            original, member("04/hill-1.jpg", 1000, 750, "exact"), member("04/hill-s.jpg", 500, 375, "scaled"),
            member("04/hill-t.jpg", 300, 225, "scaled"), member("04/hill-c.jpg", 700, 700, "crop")]}
        text = explain(group)
        self.assertEqual(text["reason"], "This is the largest real photo.")
        self.assertEqual(text["others"], "It stands for 4 other files: 1 identical file, 1 cropped version, 2 smaller sizes.")
        self.assertIn("cropped", text["check"])
        group["members"].append(member("04/hill-2048.jpg", 2048, 2048, "crop"))
        text = explain(group)
        self.assertNotIn("largest real", text["reason"])
        self.assertIn("bigger (2048 × 2048)", text["check"])
        self.assertEqual(text["rival"], "04/hill-2048.jpg")

    def test_confirm_in_bulk_change_undo_and_no_trek(self):
        for index in range(3):
            self.photo(index, f"kedarkantha-{index}")
        self.photo(3, "img-3")
        self.photo(4, "kedarkantha-har-ki-dun-4")
        with (self.root / "sources.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["filename", "source_page", "image_url", "site_alt_text"])
            for index in range(3):
                writer.writerow([f"kedarkantha-{index}.jpg", "", "", "Hikers on the Kedarkantha trek"])
        self.command("scan", "--media", self.media, "--sources-csv", self.root / "sources.csv")
        for stage in ("group", "evidence", "label"):
            self.command(stage)

        def items(page, count=None):
            return [{"group_id": group["id"], "version": group["version"]} for group in page["groups"][:count]]

        with access(self.db) as db, db:
            page = confirm_page(db, {}, approved_only=False)
            self.assertEqual([(item["id"], item["count"]) for item in page["buckets"]],
                             [("kedarkantha", 3), ("conflict", 1), ("none", 1)])
            aside = confirm_page(db, {"aside": [page["groups"][2]["id"]]}, approved_only=False)
            self.assertEqual(aside["buckets"][0]["count"], 2)
            self.assertEqual(aside["buckets"][-1]["name"], "Set aside")

            saved = confirm(db, {"action": "confirm", "trek": "kedarkantha", "items": items(page, 2)})
            self.assertEqual(confirm_page(db, {}, approved_only=False)["total"], 3)
            with self.assertRaises(ValueError):
                confirm(db, {"action": "reject", "items": items(page, 2)})  # These versions are out of date.
            confirm(db, {"action": "undo", "items": saved})
            self.assertEqual(confirm_page(db, {}, approved_only=False)["total"], 5)

            page = confirm_page(db, {}, approved_only=False)
            confirm(db, {"action": "confirm", "trek": "kedarkantha", "items": items(page, 1)})
            confirm(db, {"action": "confirm", "trek": "har_ki_dun" if any(
                place["id"] == "har_ki_dun" for place in page["places"]) else "har-ki-dun",
                "items": items(page)[1:2]})
            confirm(db, {"action": "reject", "items": items(page)[2:3]})
            confirm(db, {"action": "confirm", "trek": None, "items": items(confirm_page(db, {"bucket": ["none"]}, approved_only=False))})
            for bad in ({"action": "confirm", "items": []}, {"action": "approve", "items": items(page, 1)}):
                with self.assertRaises(ValueError):
                    confirm(db, bad)
        exported = self.command("export", "--format", "json")
        self.assertEqual(len(exported), 3)

    def test_rejected_photos_leave_the_report_and_can_come_back(self):
        from pixeltrace.reporting.exporting import rejected_files
        from pixeltrace.web.agents import agent_results
        from pixeltrace.web.guide import reject, unreject

        self.photo(13, "one", crop=True)
        self.photo(2, "two")
        self.command("scan", "--media", self.media)
        for stage in ("group", "evidence", "label"):
            self.command(stage)
        before = sorted(path.name for path in self.media.iterdir())
        with access(self.db) as db, db:
            group = sort_page(db, {"bucket": ["choose"]})["groups"][0]
            with self.assertRaises(ValueError):
                reject(db, {"items": [{"group_id": group["id"], "signature": "old"}]})
            rejected = reject(db, {"items": [{"group_id": group["id"], "signature": group["signature"]}]})["rejected"]
            page = sort_page(db, {})
            self.assertEqual((page["counts"]["rejected"], page["counts"]["choose"]), (1, 0))
            self.assertEqual(sorted(row["file"] for row in rejected_files(db)), ["one-edit.jpg", "one.jpg"])
            self.assertEqual(confirm_page(db, {})["total"], 0)
            unreject(db, {"rejected": rejected})
            self.assertEqual(rejected_files(db), [])
            self.assertEqual(sort_page(db, {})["counts"]["rejected"], 0)
            found = agent_results(db)
            self.assertEqual(list(found), ["scan", "wordpress", "group", "evidence", "label", "describe", "seo",
                                           "summary", "add", "sort", "confirm", "export", "rejected"])
            self.assertEqual(len(found["sort"]["items"]), 2)
            self.assertEqual(found["group"]["facts"][:2], [["Files", 3], ["Real photos", 2]])
        self.assertEqual(sorted(path.name for path in self.media.iterdir()), before)

    def test_gps_places_are_looked_up_once_and_only_when_switched_on(self):
        from pixeltrace.agents.evidence.geocode import look_up_places

        self.photo(0, "one")
        self.photo(2, "two")
        self.command("scan", "--media", self.media)
        asked = []

        def ask(url, point):
            asked.append(point)
            return {"address": {"village": "Munsiyari", "state": "Uttarakhand", "country": "India"}}

        def offline(url, point):
            raise OSError("offline")

        on = {"enabled": True, "url": "https://example.invalid"}
        with access(self.db) as db, db:
            db.execute("UPDATE files SET gps_latitude=30.06691,gps_longitude=80.23861")
            look_up_places(db, {**on, "enabled": False}, ask)
            self.assertEqual(asked, [])
            self.assertIn("unavailable", look_up_places(db, on, offline))
            self.assertEqual(look_up_places(db, on, ask)["places"], 1)
            look_up_places(db, on, ask)
            self.assertEqual(asked, ["30.067,80.239"])
            self.assertEqual(db.execute("SELECT name FROM place_lookups").fetchone()[0], "Munsiyari, Uttarakhand, India")

    def test_small_model_may_call_a_trek_the_subject(self):
        from pixeltrace.agents.labelling.loop import validated_submission

        places = {"roopkund": {"id": "roopkund", "name": "Roopkund", "type": "trek", "parent_place": None},
                  "leh": {"id": "leh", "name": "Leh", "type": "trek", "parent_place": None}}
        rules = {"trek": None, "camera_location": None, "subject": None, "evidence_ids": []}
        clues = [{"id": "e1", "source": "filename", "strength": 2, "place_id": "roopkund", "origin_id": "a"}]
        found = validated_submission({"trek": None, "camera_location": "roopkund", "subject": "roopkund",
                                      "evidence_ids": []}, clues, places, rules)
        self.assertEqual((found["trek"], found["subject"], found["camera_location"]), ("roopkund", None, None))
        self.assertEqual(found["evidence_ids"], ["e1"])
        with self.assertRaises(ValueError):
            validated_submission({"trek": "leh", "camera_location": None, "subject": None, "evidence_ids": ["e1"]},
                                 clues, places, rules)

    def test_uploads_prefix(self):
        self.assertEqual(uploads_prefix(Path("/site/uploads/2015")), "2015/")
        self.assertEqual(uploads_prefix(Path("/site/uploads")), "")
        self.assertEqual(uploads_prefix(Path("/site/photos/2015")), "")

    def test_wordpress_records_match_when_only_one_year_is_opened(self):
        year = self.root / "uploads" / "2015"
        year.mkdir(parents=True)
        with Image.open(SAMPLES[0]) as image:
            image.save(year / "hill.jpg")
        export = self.root / "export.xml"
        export.write_text("""<rss xmlns:wp="http://wordpress.org/export/1.2/"><channel><item>
          <wp:post_type>attachment</wp:post_type><wp:post_id>12</wp:post_id>
          <wp:postmeta><wp:meta_key>_wp_attached_file</wp:meta_key>
          <wp:meta_value>2015/hill.jpg</wp:meta_value></wp:postmeta></item></channel></rss>""")
        report = self.command("scan", "--media", year, "--wp-export", export)
        self.assertEqual(report["wordpress"]["matched_files"], 1)

    def test_ai_drafts_pause_for_a_choice_and_then_continue(self):
        from pixeltrace.config import read_config
        from pixeltrace.workflow.service import Watcher

        self.photo(0, "one")
        self.command("scan", "--media", self.media)
        config = self.root / "config.yaml"
        config.write_text("media: photos\ndb: catalog.db\nsettle_seconds: 0.05\nforce_polling: true\n"
                          "content:\n  enabled: true\n")
        answers = [{"paused": True}, {"generated": 1}, {"unavailable": "No AI"}, {"generated": 1}]
        described = []

        def execute(stage, observer):
            if stage == "describe":
                described.append(answers[len(described)])
                return described[-1]
            return {}

        def runs(count):
            watcher, stopped = Watcher(read_config(config), execute), Event()
            worker = Thread(target=watcher.run, args=(stopped,))
            worker.start()
            try:
                deadline = time.monotonic() + 8
                while len(described) < count and time.monotonic() < deadline:
                    time.sleep(0.02)
                if count == 2:
                    watcher.request_content()
                    while len(described) < 3 and time.monotonic() < deadline:
                        time.sleep(0.02)
                time.sleep(0.5)
            finally:
                stopped.set()
                watcher.pending.set()
                worker.join(5)
            return len(described)

        self.assertEqual(runs(2), 3)  # The paused drafts go on by themselves. A missing AI is not asked again and again.
        self.assertEqual(runs(4), 4)  # A restart tries the missing AI once more.

    def test_choices_refresh_without_reading_unchanged_photos_again(self):
        from pixeltrace.config import read_config
        from pixeltrace.workflow.service import Watcher

        self.photo(0, "one")
        self.command("scan", "--media", self.media)
        config = self.root / "config.yaml"
        config.write_text("media: photos\ndb: catalog.db\nsettle_seconds: 0.05\nforce_polling: true\n")
        reused = []

        def execute(stage, observer):
            if stage == "scan":
                reused.append(sorted(watcher.reuse))
            return {}

        def choose(value, regroup):
            with access(self.db) as db, db:
                db.execute("INSERT OR REPLACE INTO stage_state VALUES ('group_review',?)", (value,))
            watcher.request_update(regroup=regroup, delay=0)

        watcher, stopped = Watcher(read_config(config), execute), Event()
        worker = Thread(target=watcher.run, args=(stopped,))
        worker.start()
        try:
            for run, action in enumerate((
                lambda: None, lambda: choose("main", False), lambda: choose("separate", True),
                lambda: self.photo(1, "two"), watcher.request_run,
            ), 1):
                action()
                deadline = time.monotonic() + 8
                while watcher.status()["runs"] < run and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(watcher.status()["runs"], run, watcher.status()["error"])
        finally:
            stopped.set()
            watcher.request_run()
            worker.join(5)
        self.assertEqual(reused, [[], ["group", "scan"], ["scan"], [], []])


if __name__ == "__main__":
    unittest.main()
