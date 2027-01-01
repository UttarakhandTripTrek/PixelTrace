from argparse import Namespace
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
from queue import SimpleQueue
import sqlite3
from threading import Event, Lock, Thread, Timer

from ..storage.connection import validate_catalog
from ..storage.catalog import read_catalog, revision
from ..storage.grouping_review import ready_count
from ..storage.reset import backup_and_reset
from ..agents.description.worker import ModelUnavailable
from .arrivals import Arrivals
from ..identity import key
from .graph import CONTENT_STAGES, DEPENDENCIES, GraphRunner, STAGES
from .match_job import MatchJob
from .progress import counters
from .updates import Updates
from .website import Website


# Raise this when scan or grouping rules change, so that a restart does not restore results of older rules.
RULES = "6"


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Watcher:
    def __init__(self, settings, execute):
        self.settings = settings
        self.website = Website(settings)
        settings.checkpoint.parent.mkdir(parents=True, exist_ok=True)
        self.arrivals = Arrivals(settings)
        self.stages = STAGES + (CONTENT_STAGES if settings.content.enabled else ())
        self.runner = GraphRunner(settings.checkpoint, execute, thread_id=key(str(settings.db), "group-review-v3"),
                                  stages=self.stages)
        self.pending = Event()
        self.manual = Event()
        self.reset = Event()
        self.regroup = Event()
        self.timer = None
        # Set when unfinished AI drafts should continue without reading the archive again.
        self.resume = Event()
        # Reports of file stages that the current run can reuse because no file changed.
        self.reuse = {}
        self.updates = Updates()
        self.match_job = MatchJob(settings, self.updates)
        self.lock = Lock()
        self.events = deque(maxlen=48)
        self.stage_events = {stage: deque(maxlen=24) for stage in self.stages}
        self.state = {
            "enabled": True, "phase": "starting", "stage": None, "runs": 0,
            "review_revision": 0,
            "stages": {stage: {"state": "waiting"} for stage in self.stages},
            "media": str(settings.media), "mode": settings.mode,
            "model": settings.model if settings.mode == "agent" else None,
            "vision_model": settings.vision_model if settings.mode == "agent" or settings.content.enabled else None,
            "seo_model": settings.content.seo_model if settings.content.enabled else None,
            "dino": settings.dino_model is not None, "error": None, "recent_arrivals": [],
        }
        self.configure()

    def configure(self):
        self.config_key = key(RULES, self.settings.model_dump(mode="json", exclude={"port", "retry_seconds",
                                                                              "retry_limit", "settle_seconds"}))

    def connect_website(self, change, *args):
        """Use other website data from now on, and read the photo folder again with it."""
        change(*args)
        self.arrivals.configure(self.settings)
        self.configure()
        self.request_run()

    def status(self):
        with self.lock:
            status = deepcopy({**self.state, "events": list(self.events),
                               "stage_events": {stage: list(items) for stage, items in self.stage_events.items()}})
        status["dependencies"] = DEPENDENCIES
        counters(status["stages"], status.get("discovered"))
        status["reset_pending"] = self.reset.is_set()
        return status

    def request_run(self):
        self.manual.set()
        self.pending.set()

    def request_update(self, *, regroup=False, delay=3):
        """Refresh results after a reviewer choice, once a burst of choices settles."""
        if regroup:
            self.regroup.set()
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.timer = Timer(delay, self.pending.set)
            self.timer.daemon = True
            self.timer.start()

    def request_content(self):
        self.resume.set()
        self.pending.set()

    def continue_content(self, report, restored):
        """AI drafts make way for a reviewer's choice, then go on. A restart also tries a missing AI again."""
        unfinished = [report.get(stage) or {} for stage in ("label", *CONTENT_STAGES) if stage in self.stages]
        if any(stage.get("paused") for stage in unfinished) or (
            restored and any(stage.get("unavailable") for stage in unfinished)
        ):
            self.request_content()

    def reused(self, stage):
        report = dict(self.reuse[stage])
        if stage == "group":
            with read_catalog(self.settings.db) as db:
                ready = ready_count(db)
            report.update(ready_groups=ready, held_groups=report["groups"] - ready)
        return report

    def request_reset(self):
        with self.lock:
            if self.reset.is_set() or self.state["phase"] == "resetting":
                return
            self.reset.set()
            self.updates.publish("pipeline")
        self.request_run()

    def record_review(self):
        with self.lock:
            self.state["review_revision"] += 1
            self.updates.publish("pipeline")

    def reset_catalog(self):
        with self.lock:
            self.state.update(phase="resetting", stage=None)
            self.reset.clear()
            self.updates.publish("pipeline")
        backup = (backup_and_reset(self.settings.db, self.settings.checkpoint.parent / "backups")
                  if self.settings.db.exists() else None)
        with self.lock:
            self.state.update(report={}, reset_backup=str(backup) if backup else None)
            self.event("scan", "reset")

    def event(self, stage, kind, **details):
        event = {"at": utc_now(), "stage": stage, "kind": kind, **details}
        if stage in self.stage_events:
            self.stage_events[stage].appendleft(event)
        if kind != "processing" or details.get("done", 0) <= 3 or details.get("tool"):
            self.events.appendleft(event)
        self.updates.publish("pipeline")

    def observe(self, stage, kind, **details):
        with self.lock:
            stage_state = self.state["stages"][stage]
            if kind == "started":
                self.state.update(stage=stage, phase="processing", error=None)
                stage_state.update(state="running", started_at=utc_now())
                stage_state.pop("error", None)
            elif kind in ("completed", "restored"):
                stage_state.update(state="completed", completed_at=utc_now(), **details)
                stage_state.pop("queue", None)
                stage_state.pop("error", None)
            elif kind == "failed":
                stage_state.update(state="failed", **details)
                self.state["stage"] = stage
            elif kind == "processing":
                stage_state.update(details)
                # The photos that come next are shown live. The activity log does not need them.
                details.pop("queue", None)
            self.event(stage, kind, **details)
        if stage == "describe" and kind in ("completed", "restored", "failed"):
            failure = ValueError("Visual analysis stopped before SEO could finish.") if kind == "failed" else None
            self.descriptions.put(failure)

    def note_arrivals(self, photos, previous):
        before = previous if previous is not None else {}
        added = sorted(photos.keys() - before.keys())
        with self.lock:
            self.state.update(phase="processing", stage=None, error=None, discovered=len(photos),
                              stages={stage: {"state": "waiting"} for stage in self.stages})
            for items in self.stage_events.values():
                items.clear()
            if previous is not None:
                for item in added[:8]:
                    self.event("scan", "discovered", item=item)
                self.state["recent_arrivals"] = (added + self.state["recent_arrivals"])[:8]
            changed = sum(photos[path] != before[path] for path in photos.keys() & before.keys())
            self.event("scan", "queued", added=len(added), removed=len(before.keys() - photos.keys()),
                       changed=changed)

    def process(self, fingerprint, stopped, force=False):
        for attempt in range(self.settings.retry_limit + 1):
            self.descriptions = SimpleQueue()
            try:
                return self.runner.run(fingerprint, self.observe, force=force and attempt == 0)
            except Exception as exc:
                with self.lock:
                    exhausted = attempt == self.settings.retry_limit
                    self.state.update(phase="error" if exhausted else "retrying", error=str(exc))
                    self.event(self.state["stage"] or "scan", "error", error=str(exc))
                if exhausted or stopped.is_set() or self.pending.wait(self.settings.retry_seconds):
                    return None

    def run(self, stopped):
        detector = Thread(target=self.arrivals.notify, args=(stopped, self.pending.set),
                          name="pixeltrace-arrivals", daemon=True)
        detector.start()
        previous = None
        last_revision = None
        last_files = None
        while not stopped.is_set():
            if not self.pending.wait(0.25) or stopped.is_set():
                continue
            self.pending.clear()
            if stopped.wait(self.settings.settle_seconds):
                break
            try:
                photos, inputs = self.arrivals.snapshot()
                force = self.manual.is_set()
                self.manual.clear()
                if self.reset.is_set():
                    self.reset_catalog()
                    force = True
                resume = self.resume.is_set()
                self.resume.clear()
                review_revision = None
                if self.settings.db.is_file():
                    with read_catalog(self.settings.db) as db:
                        review_revision = revision(db, "group_review")
                fingerprint = key(self.config_key, photos, inputs, review_revision)
                if not (force or resume) and fingerprint == last_revision:
                    continue
                self.note_arrivals(photos, previous)
                previous = photos
                regroup = self.regroup.is_set()
                self.regroup.clear()
                reports = self.state.get("report") or {}
                self.reuse = {stage: reports[stage] for stage in (("scan",) if regroup else ("scan", "group"))
                              if not force and last_files == (photos, inputs) and stage in reports}
                last_files = None
                first = last_revision is None
                report = self.process(fingerprint, stopped, force or resume or not self.settings.db.exists())
                if report is not None:
                    last_revision = fingerprint
                    last_files = photos, inputs
                    with self.lock:
                        self.state.update(phase="watching", stage=None, completed_at=utc_now(),
                                          report=report, error=None)
                        self.state["runs"] += 1
                        self.event("review", "ready")
                    self.continue_content(report, first and not force)
            except (OSError, ValueError, sqlite3.Error) as exc:
                with self.lock:
                    self.state.update(phase="error", error=str(exc))
                    self.event("scan", "error", error=str(exc))


def serve_watch(settings, pipeline, open_browser):
    from ..web.server import serve

    if not settings.media.is_dir():
        raise ValueError("watch media must be an existing folder")
    excluded = {getattr(settings, name) for name in ("sources_csv", "site_data", "wp_export", "places", "dino_model",
                                                     "reference_csv", "checks")} - {None}
    guard = settings.db.with_name(settings.db.name + "-watch-lock")
    validate_catalog(settings.db, settings.media, excluded | {settings.checkpoint, guard})
    validate_catalog(settings.checkpoint, settings.media, excluded | {settings.db, guard})
    validate_catalog(guard, settings.media, excluded | {settings.db, settings.checkpoint})
    settings.db.parent.mkdir(parents=True, exist_ok=True)

    def execute_stage(stage, observer):
        if stage in watcher.reuse:
            return watcher.reused(stage)
        args = Namespace(**settings.model_dump(), command=stage, handoff=watcher.descriptions,
                         stop=watcher.pending.is_set)
        if stage not in CONTENT_STAGES:
            return pipeline(args, observer)
        try:
            return pipeline(args, observer)
        except (ModelUnavailable, OSError) as exc:
            # Sorting, confirming and exporting work without the AI.
            reason = str(exc) if isinstance(exc, ModelUnavailable) else "The local AI stopped answering."
            return {"unavailable": reason}

    with guard.open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("PixelTrace is already watching this catalog") from exc
        watcher = Watcher(settings, execute_stage)
        stopped = Event()
        worker = Thread(target=watcher.run, args=(stopped,), name="pixeltrace-graph", daemon=True)
        try:
            serve(settings.db, settings.port, 100, open_browser, settings.checks,
                  watcher=watcher, on_ready=worker.start)
        finally:
            stopped.set()
            watcher.pending.set()
            if worker.is_alive():
                worker.join(timeout=2)
