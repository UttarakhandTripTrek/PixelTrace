import json
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


class MatchTests(unittest.TestCase):
    def test_one_command_matches_folder_against_unindexed_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive"
            incoming = root / "incoming"
            archive.mkdir()
            incoming.mkdir()
            seed = ROOT / "photos/har-ki-dun-trek-images/01-black-peak-view-from-har-ki-dun-valley-1024x768.jpg"
            shutil.copyfile(seed, archive / "original.jpg")
            shutil.copyfile(seed, incoming / "exact.jpg")
            with Image.open(seed) as image:
                image.resize((512, 384)).save(incoming / "smaller.jpg", quality=90)
            plain = Image.new("RGB", (100, 100), "gray")
            exif = Image.Exif()
            exif[271] = "Camera model"
            plain.save(archive / "camera.png", exif=exif)
            plain.save(incoming / "stripped.png")
            (incoming / "notes.txt").write_text("skip")
            (incoming / "broken.jpg").write_bytes(b"not an image")
            config = root / "photosakshi.yaml"
            config.write_text("media: archive\n")
            result = subprocess.run(
                [sys.executable, "-m", "photosakshi", "match", "--config", str(config), "--source", str(incoming)],
                cwd=ROOT, check=True, capture_output=True, text=True,
            )
            report = json.loads(result.stdout)
            self.assertEqual(report["source_images"], 4)
            matches = {item["source"]: item for item in report["results"]}
            self.assertEqual(matches["exact.jpg"]["matches"][0]["relation"], "exact")
            self.assertEqual(matches["smaller.jpg"]["matches"][0]["relation"], "scaled")
            self.assertEqual(matches["stripped.png"]["matches"][0]["method"], "identical_pixels")
            self.assertEqual(matches["broken.jpg"]["status"], "error")
            self.assertFalse((root / "catalog.db").exists())

    def test_url_without_file_extension_matches_the_archive(self):
        from photosakshi.configuration.settings import read_config
        from photosakshi.intake.matcher import match_source

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive"
            archive.mkdir()
            seed = ROOT / "photos/har-ki-dun-trek-images/01-black-peak-view-from-har-ki-dun-valley-1024x768.jpg"
            image = seed.read_bytes()
            (archive / "original.jpg").write_bytes(image)
            config = root / "photosakshi.yaml"
            config.write_text("media: archive\n")
            response = BytesIO(image)
            response.headers = {"Content-Length": str(len(image))}
            source = "https://photo.example.test/media/123?token=fixture"
            with patch("photosakshi.intake.sources.build_opener") as opener:
                opener.return_value.open.return_value = response
                result = match_source(source, read_config(config))["results"][0]
            self.assertEqual(result["source"], "https://photo.example.test/media/123")
            self.assertEqual(result["matches"][0]["relation"], "exact")

    def test_match_previews_stay_available_after_upload_scratch_is_cleaned(self):
        from photosakshi.configuration.settings import read_config
        from photosakshi.intake.matcher import match_source
        from photosakshi.intake.previews import MatchPreviews

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive"
            archive.mkdir()
            archived = archive / "original.jpg"
            image = Image.new("RGB", (90, 60), "blue")
            exif = Image.Exif()
            exif[271] = "Fixture camera"
            image.save(archived, exif=exif)
            config = root / "photosakshi.yaml"
            config.write_text("media: archive\n")
            previews = MatchPreviews("test-job")
            self.addCleanup(previews.close)
            result = match_source("upload.jpg", read_config(config), upload=archived.read_bytes(), previews=previews)
            source = result["results"][0]["details"]
            candidate = result["reference_details"]["original.jpg"]
            self.assertEqual(source["file"]["width"], 90)
            self.assertEqual(candidate["file"]["exif"]["ifd0"]["271"], "Fixture camera")
            filename = source["preview"].rsplit("/", 1)[-1]
            with Image.open(BytesIO(previews.read("test-job", filename))) as preview:
                self.assertEqual(preview.size, (90, 60))
                self.assertFalse(preview.getexif())
            self.assertIsNone(previews.read("previous-job", filename))

    def test_upload_is_available_to_the_image_estimator(self):
        from photosakshi.agents.grouping.vision import load_photo
        from photosakshi.configuration.settings import read_config
        from photosakshi.intake.matcher import match_source

        def inspect(client, model, root, row, prompt):
            with load_photo(root, row) as image:
                self.assertGreater(image.width, 0)
            return {"light": "daylight", "time_of_day": "unknown", "season": "unknown",
                    "clues": "Bright outdoor light."}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "archive"
            archive.mkdir()
            config = root / "photosakshi.yaml"
            config.write_text("media: archive\n")
            image = BytesIO()
            Image.new("RGB", (100, 100), "#c6cbd5").save(image, format="JPEG")
            with patch("photosakshi.intake.conditions.inspect_photo", side_effect=inspect):
                result = match_source("Source image.jpg", read_config(config),
                                      upload=image.getvalue(), estimate=True)["results"][0]
            self.assertEqual(result["source"], "Source image.jpg")
            self.assertEqual(result["conditions"]["light"], "daylight")
