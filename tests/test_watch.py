from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest

HAS_EVENTS = find_spec("langgraph") is not None and find_spec("watchfiles") is not None


@unittest.skipUnless(HAS_EVENTS, "install PixelTrace with the events extra")
class WatchTests(unittest.TestCase):
    def test_graph_recovers_the_failed_stage_after_reopening_sqlite(self):
        from pixeltrace.graph import GraphRunner

        with TemporaryDirectory() as folder:
            path = Path(folder) / "checkpoint.db"
            calls = []
            fail = True

            def execute(stage, observer):
                calls.append(stage)
                if stage == "evidence" and fail:
                    raise ValueError("Fixture failure")
                return {"stage": stage}

            def log(*args, **kwargs):
                pass

            with self.assertRaisesRegex(ValueError, "Fixture failure"):
                GraphRunner(path, execute).run("fixture", log)
            fail = False
            result = GraphRunner(path, execute).run("fixture", log)
            self.assertEqual(calls, ["scan", "group", "evidence", "evidence", "label"])
            self.assertEqual(result["label"], {"stage": "label"})

    def test_seo_starts_before_parallel_description_branch_finishes(self):
        from pixeltrace.workflow.graph import CONTENT_STAGES, STAGES, GraphRunner

        describing = Event()
        collecting = Event()
        seo_started = Event()

        def execute(stage, observer):
            if stage == "describe":
                describing.set()
                self.assertTrue(collecting.wait(3))
                self.assertTrue(seo_started.wait(3))
            if stage == "evidence":
                collecting.set()
                self.assertTrue(describing.wait(3))
            if stage == "seo":
                seo_started.set()
            return {"stage": stage}

        with TemporaryDirectory() as folder:
            runner = GraphRunner(Path(folder) / "checkpoint.db", execute, stages=STAGES + CONTENT_STAGES)
            reports = runner.run("archive", lambda *args, **kwargs: None)
        self.assertEqual(set(reports), set(STAGES + CONTENT_STAGES))

    def test_resume_restores_completed_stages_inside_the_archive_branch(self):
        from pixeltrace.workflow.graph import CONTENT_STAGES, STAGES, GraphRunner

        fail = True
        events = []

        def execute(stage, observer):
            if stage == "label" and fail:
                raise ValueError("Fixture failure")
            return {"stage": stage}

        def observe(stage, kind, **details):
            events.append((stage, kind))

        with TemporaryDirectory() as folder:
            runner = GraphRunner(Path(folder) / "checkpoint.db", execute, stages=STAGES + CONTENT_STAGES)
            with self.assertRaisesRegex(ValueError, "Fixture failure"):
                runner.run("archive", observe)
            fail = False
            events.clear()
            runner.run("archive", observe)
        self.assertIn(("group", "restored"), events)
        self.assertIn(("evidence", "restored"), events)
        self.assertNotIn(("group", "started"), events)

    def test_detects_an_arrival_without_an_http_client(self):
        from pixeltrace.config import read_config
        from pixeltrace.watch import Watcher

        with TemporaryDirectory() as folder:
            root = Path(folder)
            media = root / "photos"
            media.mkdir()
            (media / "first.jpg").write_bytes(b"fixture")
            config = root / "config.yaml"
            config.write_text("media: photos\nsettle_seconds: 0.05\nforce_polling: true\ncontent:\n  enabled: true\n")
            settings = read_config(config)
            stopped = Event()
            calls = []
            content_calls = []

            def execute(stage, observer):
                if stage in ("describe", "seo"):
                    content_calls.append((stage, sorted(item.name for item in media.iterdir())))
                if stage == "scan":
                    calls.append(sorted(item.name for item in media.iterdir()))
                return {"files_selected": len(list(media.iterdir()))}

            watcher = Watcher(settings, execute)
            worker = Thread(target=watcher.run, args=(stopped,))
            worker.start()
            try:
                self.wait_for(watcher, 1)
                (media / "second.jpg").write_bytes(b"second")
                self.wait_for(watcher, 2)
                self.assertEqual(calls, [["first.jpg"], ["first.jpg", "second.jpg"]])
                status = watcher.status()
                self.assertEqual(status["phase"], "watching")
                self.assertTrue(any(event.get("item") == "second.jpg" for event in status["events"]))
                self.assertEqual(status["stages"]["label"]["state"], "completed")
                self.assertCountEqual(content_calls, [
                    ("describe", ["first.jpg"]), ("seo", ["first.jpg"]),
                    ("describe", ["first.jpg", "second.jpg"]), ("seo", ["first.jpg", "second.jpg"]),
                ])
            finally:
                stopped.set()
                watcher.request_run()
                worker.join(5)
            self.assertFalse(worker.is_alive())

    def test_detects_new_files_inside_a_linked_folder(self):
        from pixeltrace.config import read_config
        from pixeltrace.watch import Watcher

        for polling in ("true", "false"):
            with self.subTest(polling=polling), TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                media = root / "photos"
                outside = root / "elsewhere" / "trek"
                media.mkdir()
                outside.mkdir(parents=True)
                (outside / "first.jpg").write_bytes(b"fixture")
                config = root / "config.yaml"
                config.write_text(f"media: photos\nsettle_seconds: 0.05\nforce_polling: {polling}\n")
                stopped = Event()
                watcher = Watcher(read_config(config), lambda stage, observer: {})
                worker = Thread(target=watcher.run, args=(stopped,))
                worker.start()
                try:
                    self.wait_for(watcher, 1)
                    (media / "linked").symlink_to(outside, target_is_directory=True)
                    self.wait_for(watcher, 2)
                    time.sleep(1.5)
                    (outside / "second.jpg").write_bytes(b"second")
                    self.wait_for(watcher, 3)
                    self.assertEqual(watcher.status()["discovered"], 2)
                finally:
                    stopped.set()
                    watcher.request_run()
                    worker.join(5)

    def wait_for(self, watcher, count):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if watcher.status()["runs"] >= count:
                return
            time.sleep(0.02)
        self.fail(watcher.status())
