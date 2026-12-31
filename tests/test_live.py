import json
from types import SimpleNamespace
import unittest

from photosakshi.web.stream import stream
from photosakshi.workflow.updates import Updates


class LiveTests(unittest.TestCase):
    def test_stream_sends_snapshot_then_only_changed_sections(self):
        updates = Updates()
        pipeline = {"enabled": True, "runs": 0}
        match = {"status": "idle"}
        messages = []

        def write(data):
            if not data.startswith(b"data: "):
                return
            messages.append(json.loads(data[6:]))
            if len(messages) == 1:
                pipeline["runs"] = 1
                updates.publish("pipeline")
            elif len(messages) == 2:
                match["status"] = "completed"
                updates.publish("match")
            else:
                raise BrokenPipeError()

        headers = {}
        handler = SimpleNamespace(
            connection=SimpleNamespace(settimeout=lambda seconds: None),
            wfile=SimpleNamespace(write=write),
            send_response=lambda status: self.assertEqual(status, 200),
            send_header=headers.__setitem__,
            end_headers=lambda: None,
        )
        watcher = SimpleNamespace(updates=updates, match_job=SimpleNamespace(status=lambda: dict(match)))
        stream(handler, watcher, lambda: dict(pipeline))
        self.assertEqual(headers["Content-Type"], "text/event-stream")
        self.assertEqual(messages, [
            {"pipeline": {"enabled": True, "runs": 0}, "match": {"status": "idle"}},
            {"pipeline": {"enabled": True, "runs": 1}},
            {"match": {"status": "completed"}},
        ])

    def test_idle_and_coalesced_updates(self):
        updates = Updates()
        self.assertEqual(updates.wait(0, 0), (0, []))
        for _ in range(130):
            updates.publish("pipeline")
        updates.publish("match")
        self.assertEqual(updates.wait(0, 0), (131, ["pipeline", "match"]))
        self.assertEqual(updates.wait(130, 0), (131, ["match"]))
