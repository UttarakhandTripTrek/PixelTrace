from argparse import Namespace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from photosakshi.agents.description.conditions import inspect_photo
from photosakshi.agents.inventory import inventory
from photosakshi.cli import execute
from photosakshi.storage.catalog import access


class DescriptionRecoveryTests(unittest.TestCase):
    def test_truncated_scene_recovers_with_two_short_valid_responses(self):
        client = Mock()
        conditions = {
            "clues": "Bright overcast sky over the river.",
            "light": "daylight",
            "time_of_day": "unknown",
            "season": "unknown",
            "confidence": {"light": 94, "time_of_day": 40, "season": 15},
        }
        client.chat.side_effect = [
            {"content": '{"description":"An incomplete response'},
            {"content": json.dumps(conditions)},
            {"content": '{"description":"A river passes through a rocky valley."}'},
        ]
        with patch("photosakshi.agents.description.conditions.load_photo", return_value=Image.new("RGB", (16, 16))):
            outcome = inspect_photo(client, "qwen", Path("."), {}, "Estimate conditions.", "Describe the picture.")
        self.assertEqual(outcome["description"], "A river passes through a rocky valley.")
        self.assertEqual(outcome["confidence"], {"light": 94, "time_of_day": 0, "season": 0})
        self.assertEqual(client.chat.call_count, 3)

    def test_description_stage_records_completion_while_label_holds_catalog_lock(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            media = root / "photos"
            media.mkdir()
            catalog = root / "catalog.db"
            inventory(media, catalog)
            args = Namespace(command="describe", db=catalog, vision_model="qwen",
                             content={}, ollama={}, handoff=None)
            with access(catalog) as labelling_db, patch(
                "photosakshi.agents.description.worker.describe", return_value={"generated": 0}
            ):
                self.assertEqual(execute(args), {"generated": 0})
                self.assertEqual(labelling_db.execute("SELECT step FROM pipeline_runs").fetchone()[0],
                                 "describe")
