"""Run a dashboard match without blocking the local HTTP server."""

from copy import deepcopy
from threading import Lock, Thread
from uuid import uuid4

from ..intake.matcher import match_source
from ..intake.previews import MatchPreviews


class MatchJob:
    def __init__(self, settings, updates):
        self.settings = settings
        self.updates = updates
        self.lock = Lock()
        self.state = {"status": "idle"}
        self.previews = None

    def status(self):
        with self.lock:
            return deepcopy(self.state)

    def start(self, source, *, upload=None, estimate=False):
        if not isinstance(source, str) or not source.strip() or len(source) > 4096:
            raise ValueError("Enter a folder, image file or direct image URL.")
        if not isinstance(estimate, bool):
            raise ValueError("Choose whether to estimate photo conditions.")
        with self.lock:
            if self.state["status"] == "running":
                raise ValueError("A match is already running.")
            job_id = uuid4().hex
            previews = MatchPreviews(job_id)
            if self.previews:
                self.previews.close()
            self.previews = previews
            self.state = {"id": job_id, "status": "running", "stage": "source", "steps": {}}
            self.updates.publish("match")
        Thread(target=self.run, args=(source.strip(), upload, estimate), daemon=True).start()

    def preview(self, job_id, filename):
        with self.lock:
            if self.state["status"] == "completed":
                return self.previews.read(job_id, filename)
            return None

    def progress(self, stage, done, total, item=None):
        with self.lock:
            self.state["stage"] = stage
            self.state["steps"][stage] = {"done": done, "total": total, "item": item}
            self.updates.publish("match")

    def run(self, source, upload, estimate):
        try:
            result = match_source(source, self.settings, self.progress, upload=upload, estimate=estimate,
                                  previews=self.previews)
        except Exception as exc:
            with self.lock:
                self.state.update(status="error", error=str(exc))
                self.updates.publish("match")
        else:
            with self.lock:
                self.state.update(status="completed", result=result)
                self.updates.publish("match")
