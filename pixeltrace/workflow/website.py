"""Website data that the person connects from the dashboard, without editing pixeltrace.yaml."""

from datetime import datetime, timezone
import json
import tempfile
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from ..agents.inventory.worker import discover, website_matches
from ..agents.inventory.inputs import uploads_prefix
from ..connectors.registry import connector_for, site_text
from ..connectors.site_file import index_site
from ..identity import dump

EXAMPLES = 3


class Website:
    def __init__(self, settings):
        self.settings = settings
        self.configured = settings.site_data, settings.wp_export, settings.wp_prefix
        # The same folder can hold several catalogs, so each has its own files.
        base = settings.db.with_name(settings.db.stem)
        self.saved = base.with_name(base.name + "-website.json")
        self.source = base.with_name(base.name + "-website-source.json")
        self.candidate = base.with_name(base.name + "-website-new.json")
        self.found = None
        # Reading a website takes a while, so it runs next to the page and reports its progress.
        self.job = None
        self.lock = Lock()
        self.apply()

    def apply(self):
        """A connected file wins over the one in pixeltrace.yaml."""
        site_data, wp_export, wp_prefix = (self.saved, None, None) if self.saved.is_file() else self.configured
        self.settings.wp_export = None
        self.settings.site_data = site_data
        self.settings.wp_prefix = wp_prefix
        self.settings.wp_export = wp_export

    def status(self):
        if self.saved.is_file():
            try:
                source = json.loads(self.source.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                source = {"name": self.saved.name, "connector": "json"}
            return {**source, "from": "here", "also_configured": any(self.configured[:2])}
        site_data, wp_export, _ = self.configured
        path = site_data or wp_export
        if path is None:
            return {"from": None}
        return {"name": path.name, "connector": "json" if site_data else "wordpress", "from": "config"}

    def receive(self, handle, length, name, prefix=None):
        """Read an uploaded file. The upload itself is removed at once, because a database dump can hold private data."""
        connector = connector_for(name)
        self.stop_online()
        ending = ".sql.gz" if name.lower().endswith(".sql.gz") else "." + name.lower().rsplit(".", 1)[1]
        upload = self.candidate.with_name(f"{self.candidate.stem}-{uuid4().hex}{ending}")
        upload.parent.mkdir(parents=True, exist_ok=True)
        try:
            with upload.open("xb") as target:
                upload.chmod(0o600)
                while length:
                    block = handle.read(min(length, 1 << 20))
                    if not block:
                        raise ValueError("The file did not arrive completely. Try again.")
                    target.write(block)
                    length -= len(block)
            return self.check(upload, name, connector, prefix)
        finally:
            upload.unlink(missing_ok=True)

    def check(self, path, name, connector, prefix=None, address=None):
        """Convert a file and say how well it fits the photo folder. Nothing changes until it is used."""
        try:
            text, site = site_text(path, "json" if connector == "online" else connector, prefix or None, name)
        except ValueError:
            raise
        except Exception as exc:
            # A connector reads files of other programs, so anything can be wrong in them.
            raise ValueError(f"{name} could not be read: {exc}") from exc
        index = index_site(site)
        media, uploads = self.settings.media, uploads_prefix(self.settings.media)
        files = matched = 0
        examples, missing = [], []
        for photo in discover(media, {media / "sources.csv"}, []):
            files += 1
            relative = photo.relative_to(media).as_posix()
            matches = website_matches(index, uploads, photo, relative)
            if len(matches) != 1:
                if len(missing) < EXAMPLES:
                    missing.append(relative)
                continue
            matched += 1
            record = next(iter(matches.values()))
            if len(examples) < EXAMPLES and relative.rsplit("/", 1)[-1] == record["path"].rsplit("/", 1)[-1]:
                examples.append({"path": relative, "title": record["title"], "alt_text": record["alt_text"],
                                 "caption": record["caption"], "pages": len(record["usages"])})
        photos = site.photos
        found = {"id": uuid4().hex, "name": name, "connector": connector, "photos": len(photos), "pages": len(site.pages),
                 "address": address, "files": files, "matched": matched, "examples": examples,
                 "unmatched": missing if not matched else [],
                 "listed": [photo.file or photo.url for photo in photos[:EXAMPLES]] if not matched else [],
                 "filled": {field: sum(bool(getattr(photo, field)) for photo in photos)
                            for field in ("title", "alt_text", "caption", "used_on")}}
        with self.lock:
            self.candidate.parent.mkdir(parents=True, exist_ok=True)
            self.candidate.write_text(text, encoding="utf-8")
            self.candidate.chmod(0o600)
            self.found = found
        return found

    def start_online(self, address):
        if not isinstance(address, str) or not address.strip() or len(address) > 2000:
            raise ValueError("Enter the address of your website or of a file.")
        with self.lock:
            if self.job and self.job["status"] == "running":
                raise ValueError("PixelTrace is already reading a website.")
            self.job = job = {"id": uuid4().hex, "status": "running", "text": "Opening the website", "done": 0, "total": None,
                              "address": address.strip()}
        Thread(target=self.read_online, args=(job,), name="pixeltrace-online", daemon=True).start()
        return dict(job)

    def read_online(self, job):
        from ..connectors.online import Stopped, read_address

        def progress(text, done, total):
            job.update(text=text, done=done, total=total)

        try:
            with tempfile.TemporaryDirectory(prefix="pixeltrace-") as folder:
                path, name, connector = read_address(job["address"], Path(folder), self.settings.intake, progress,
                                                     lambda: job["status"] != "running")
                progress("Comparing with your photos", 0, None)
                found = self.check(path, name, connector, address=job["address"])
            if job["status"] == "running":
                job.update(status="done", found=found)
        except Stopped:
            pass
        except Exception as exc:
            # Anything can come back from a website. The page shows the reason, and the old data stays in use.
            job.update(status="error", error=str(exc) or type(exc).__name__)

    def online(self):
        return dict(self.job) if self.job else {"status": "idle"}

    def stop_online(self):
        with self.lock:
            if self.job:
                self.job["status"] = "stopped"

    def use(self, identifier):
        with self.lock:
            if not self.found or self.found["id"] != identifier:
                raise ValueError("This file is no longer waiting. Choose it again.")
            source = {name: self.found[name] for name in ("name", "connector", "photos", "pages", "address")}
            source["connected_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.source.write_text(dump(source), encoding="utf-8")
            self.candidate.replace(self.saved)
            self.found = self.job = None
            self.apply()

    def forget(self):
        """Go back to pixeltrace.yaml. Only PixelTrace's own copy is removed, never the original file."""
        with self.lock:
            self.saved.unlink(missing_ok=True)
            self.source.unlink(missing_ok=True)
            self.apply()
