from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from pixeltrace.agents.evidence.places import load_places
from pixeltrace.agents.labelling.ollama import Ollama
from pixeltrace.configuration.settings import read_config
from pixeltrace.doctor import report
from pixeltrace.storage.catalog import access
from pixeltrace.storage.evidence import place_map

ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "photos").mkdir()

    def config(self, **more):
        path = self.root / "pixeltrace.yaml"
        path.write_text(yaml.safe_dump({"media": "photos", "db": "c.db", "checkpoint": "k.db", "port": 0, **more}))
        return path

    def test_doctor_says_what_to_fix(self):
        text, ready = report(self.config())
        self.assertTrue(ready, text)
        self.assertIn("No photos in", text)
        config = self.config(media="nowhere", places="gone.yaml", mode="agent", model="one:1", vision_model="two")
        with patch.object(Ollama, "models", return_value={"two:latest": "x"}):
            text, ready = report(config)
        self.assertFalse(ready)
        for expected in ("photo folder does not exist", "gone.yaml does not exist", "✗ AI model one:1 is missing",
                         "ollama pull one:1", "✓ AI model two"):
            self.assertIn(expected, text)
        with patch.object(Ollama, "models", side_effect=ConnectionRefusedError()):
            self.assertIn("Ollama does not answer", report(config)[0])
        self.assertIn("has a mistake", report(self.config(medai="x"))[0])
        self.assertIn("does not exist", report(self.root / "none.yaml")[0])

    def test_example_settings_and_places_are_valid(self):
        settings = read_config(ROOT / "pixeltrace.example.yaml")
        self.assertEqual((settings.mode, settings.content.enabled), ("rules", False))
        guide = (ROOT / "docs/places.md").read_text().split("```yaml\n# my-places.yaml\n")[1].split("```")[0]
        (self.root / "places.yaml").write_text(guide)
        subprocess.run([sys.executable, "-m", "pixeltrace", "scan", "--media", self.root / "photos", "--db", self.root / "c.db"],
                       cwd=ROOT, check=True, capture_output=True)
        subprocess.run([sys.executable, "-m", "pixeltrace", "group", "--db", self.root / "c.db"], cwd=ROOT, check=True, capture_output=True)
        with access(self.root / "c.db") as db, db:
            load_places(db, None)
            self.assertEqual(place_map(db), {})
            load_places(db, self.root / "places.yaml")
            self.assertEqual({name: place["type"] for name, place in place_map(db).items()}, {"old-town": "trek", "town-hall": "building"})


if __name__ == "__main__":
    unittest.main()
