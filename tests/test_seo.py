import json
import unittest
from unittest.mock import Mock

from pydantic import ValidationError

from pixeltrace.agents.seo.worker import SeoMetadata, generate


class SeoTests(unittest.TestCase):
    metadata = {
        "title": "Stone temple with marigold garlands",
        "landmark": None,
        "filename": "stone-temple-in-uttarakhand.jpg",
        "alt_text": "Marigold garlands around a stone temple below a rocky mountain",
        "caption": "Marigold garlands decorate this stone temple in the Uttarakhand Himalayas.",
        "tags": ["stone temple", "marigold garlands"],
    }

    def test_validates_seo_contract(self):
        self.assertEqual(SeoMetadata.model_validate(self.metadata).model_dump(), self.metadata)
        for updates in (
            {"filename": "Stone Temple.jpeg"},
            {"alt_text": "x" * 125},
            {"alt_text": "Image of a stone temple"},
            {"caption": "A temple. A mountain. A cloudy sky."},
            {"region": "Uttarakhand"},
            {"tags": "temple, marigolds"},
            {"tags": ["a" * 41]},
        ):
            with self.subTest(updates=updates), self.assertRaises(ValidationError):
                SeoMetadata.model_validate({**self.metadata, **updates})

    def test_repairs_invalid_model_output_and_passes_photo_context(self):
        inputs = {"filename_and_archive_folder": "temples/photo.jpg",
                  "visual_description": "A stone temple and marigold garlands."}
        responses = iter(["{}", json.dumps(self.metadata)])
        calls = []

        class Client:
            def chat(self, model, messages, **options):
                calls.append((model, list(messages), options))
                return {"content": next(responses)}

        self.assertEqual(generate(Client(), "local-seo", "SEO draft", inputs), self.metadata)
        self.assertEqual(len(calls), 2)
        self.assertEqual(json.loads(calls[0][1][1]["content"]), inputs)
        self.assertEqual(set(calls[0][2]["format_schema"]["properties"]), set(self.metadata))

    def test_normalizes_and_deduplicates_tags(self):
        metadata = SeoMetadata.model_validate({**self.metadata, "tags": ["Stone temple", "stone-temple"]})
        self.assertEqual(metadata.tags, ["stone temple"])

    def test_retries_when_seo_uses_a_different_trek(self):
        client = Mock()
        wrong = dict(self.metadata, filename="kedarnath-trekking.jpg")
        corrected = dict(self.metadata, filename="kedarkantha-trekking.jpg", landmark="Kedarkantha")
        client.chat.side_effect = [{"content": json.dumps(result)} for result in (wrong, corrected)]
        source = {"source_url_trek_clue": "Kedarkantha"}
        draft = generate(client, "local-seo", "SEO draft", source, trek_names=("Kedarkantha", "Kedarnath"))
        self.assertEqual(draft, dict(corrected, landmark=None))

    def test_handoff_yields_ready_photo_before_visual_batch_finishes(self):
        from queue import SimpleQueue

        from pixeltrace.agents.seo.worker import ready_files

        handoff = SimpleQueue()
        first = {"path": "first.jpg", "sha256": "one"}
        second = {"path": "second.jpg", "sha256": "two"}
        handoff.put("one")
        pending = ready_files([first, second], handoff, None)
        self.assertEqual(next(pending), first)
        handoff.put("two")
        self.assertEqual(next(pending), second)
        self.assertEqual(list(pending), [])


    def test_handoff_finishes_cached_files_and_propagates_failure(self):
        from queue import SimpleQueue

        from pixeltrace.agents.seo.worker import ready_files

        file = {"path": "cached.jpg", "sha256": "cached"}
        handoff = SimpleQueue()
        handoff.put(None)
        self.assertEqual(list(ready_files([file], handoff, None)), [file])

        handoff.put(ValueError("Visual analysis stopped"))
        with self.assertRaisesRegex(ValueError, "Visual analysis stopped"):
            list(ready_files([file], handoff, None))
