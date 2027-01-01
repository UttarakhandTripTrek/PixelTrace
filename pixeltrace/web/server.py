"""Loopback HTTP endpoints for the dashboard and review."""

from base64 import b64encode
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
import json
from pathlib import Path
import sqlite3
from time import time
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

from werkzeug.exceptions import HTTPException

from ..storage.evidence import place_map
from ..agents.grouping.vision import image_bytes, load_photo
from ..reporting.exporting import export_records, rejected_files, render_csv, render_rejected, render_sizes
from ..storage.catalog import access, media_root, read_catalog, require_grouped, revision
from ..identity import dump, key
from ..intake.archive import add_to_archive
from ..storage.inventory import file_record
from ..storage.review import group_for_path, group_row, member_for_path
from ..storage.review_tags import save_tags
from ..storage.similarity_review import save_choice
from ..storage.grouping_review import rejected_copies
from ..storage.content import write_content
from ..storage.library import approved_ids, duplicate_ids, group_data, possible_pairs, review_totals
from .stream import stream
from .uploads import import_folder
from .website import template
from .duplicates import update_group
from .agents import agent_results
from .evidence import evidence_page
from .guide import approve, confirm, confirm_page, reject, reopen, settle_similar, sort_page, unapprove, unreject
from .photo_details import update_details
from .review import apply_review, get_group, load_checks, queue
from .review_filters import filtered_review


def code_changed(started):
    """True after an update to the app, because Python code is read only at the start."""
    package = Path(__file__).resolve().parents[1]
    try:
        return any(file.stat().st_mtime > started for file in package.rglob("*.py"))
    except OSError:
        return False


def serve(db_path, port, limit, open_browser, checks_path=None, *, watcher=None, on_ready=None):
    started = time()
    checks = {}
    if checks_path or not watcher or db_path.is_file():
        with access(db_path) as db:
            checks = load_checks(checks_path, db)

    @contextmanager
    def review_catalog():
        # Short transactions let reviewers save while the later pipeline stages run.
        with write_content(db_path) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def pipeline_status():
        result = watcher.status() if watcher else {"enabled": False}
        if watcher and result["stages"]["group"]["state"] == "completed":
            try:
                with read_catalog(db_path) as db:
                    result.update(review_totals(db))
            except sqlite3.Error:
                pass
        if watcher:
            result["restart"] = code_changed(started)
        return result

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, content, content_type, attachment=None, *, style_digest=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if attachment:
                self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
            policy = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
            if style_digest:
                policy += f"; style-src 'sha256-{style_digest}'"
            self.send_header("Content-Security-Policy", policy)
            self.end_headers()
            self.wfile.write(content)

        def json(self, status, data):
            self.send(status, dump(data).encode(), "application/json; charset=utf-8")

        def local(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if not self.local():
                self.json(403, {"error": "Open the review page on 127.0.0.1"})
                return
            request = urlsplit(self.path)
            if request.path == "/api/events":
                stream(self, watcher, pipeline_status)
                return
            if request.path == "/api/pipeline":
                self.json(200, pipeline_status())
                return
            if request.path == "/api/match" and watcher:
                self.json(200, watcher.match_job.status())
                return
            if request.path == "/api/website/online" and watcher:
                self.json(200, watcher.website.online())
                return
            if request.path == "/api/website" and watcher:
                self.json(200, watcher.website.status())
                return
            if request.path.startswith("/api/match/preview/") and watcher:
                parts = request.path.removeprefix("/api/match/preview/").split("/")
                data = watcher.match_job.preview(*parts) if len(parts) == 2 else None
                if data:
                    self.send(200, data, "image/jpeg")
                else:
                    self.json(404, {"error": "This match preview is no longer available."})
                return
            if request.path == "/workflow":
                page = resources.files("pixeltrace.web.assets").joinpath("workflow.html").read_bytes()
                page = page.replace(b"<!-- dashboard-link -->", b'<a class="nav-dashboard" href="/">Open PixelTrace</a>')
                style = page.partition(b"<style>")[2].partition(b"</style>")[0]
                digest = b64encode(sha256(style).digest()).decode("ascii")
                self.send(200, page, "text/html; charset=utf-8", style_digest=digest)
                return
            assets = {"/": ("review.html", "text/html"), "/review.css": ("review.css", "text/css"),
                      "/motion.css": ("motion.css", "text/css"), "/motion.js": ("motion.js", "application/javascript"),
                      "/guide.js": ("guide.js", "application/javascript"),
                      "/guide.css": ("guide.css", "text/css"),
                      "/review.js": ("review.js", "application/javascript"),
                      "/review_queue.js": ("review_queue.js", "application/javascript"),
                      "/grouping.js": ("grouping.js", "application/javascript"),
                      "/library.js": ("library.js", "application/javascript"),
                      "/match.js": ("match.js", "application/javascript"),
                      "/pipeline.js": ("pipeline.js", "application/javascript"),
                      "/factory.js": ("factory.js", "application/javascript"),
                      "/live.js": ("live.js", "application/javascript"),
                      "/connectors.js": ("connectors.js", "application/javascript"),
                      "/workflow.js": ("workflow.js", "application/javascript"),
                      **{f"/product/{name}{theme}.webp": (f"product/{name}{theme}.webp", "image/webp")
                         for name in ("pipeline", "grouping", "review") for theme in ("", "-light")},
                      "/product/demo.mp4": ("product/demo.mp4", "video/mp4"),
                      "/product/demo-light.mp4": ("product/demo-light.mp4", "video/mp4")}
            if request.path in assets:
                name, mime = assets[request.path]
                asset = resources.files("pixeltrace.web.assets").joinpath(*name.split("/")).read_bytes()
                self.send(200, asset, f"{mime}; charset=utf-8" if mime.startswith(("text/", "application/")) else mime)
                return
            try:
                with read_catalog(db_path) as db:
                    params = parse_qs(request.query)
                    if request.path == "/api/group/rejected":
                        self.json(200, {"copies": rejected_copies(db)})
                    elif request.path == "/api/agents":
                        self.json(200, agent_results(db))
                    elif request.path == "/api/photo":
                        row = file_record(db, params.get("path", [""])[0])
                        if row is None or row["status"] != "decoded":
                            self.json(404, {"error": "This photo is not in the catalog"})
                            return
                        size = min(640, max(48, int(params.get("size", ["320"])[0])))
                        with load_photo(media_root(db), row) as image:
                            image.thumbnail((size, size))
                            self.send(200, image_bytes(image), "image/jpeg")
                    elif request.path == "/api/evidence":
                        self.json(200, evidence_page(db, params))
                    elif request.path == "/api/website/template":
                        self.send(200, template(db).encode("utf-8-sig"), "text/csv; charset=utf-8", "photos-for-pixeltrace.csv")
                    elif request.path == "/api/guide/sort":
                        self.json(200, sort_page(db, params))
                    elif request.path == "/api/guide/confirm":
                        self.json(200, confirm_page(db, params, approved_only=bool(watcher)))
                    elif request.path == "/api/queue":
                        data = (filtered_review(db, params, min(limit, 20), checks, approved_only=bool(watcher)) if "view" in params
                                else queue(db, limit, "reviewed" in params, checks))
                        self.json(200, data)
                    elif request.path in ("/api/duplicates", "/api/approved"):
                        require_grouped(db)
                        offset = max(0, int(params.get("offset", ["0"])[0]))
                        approved = request.path == "/api/approved"
                        total, ids = (approved_ids if approved else duplicate_ids)(db, limit, offset)
                        data = {"total": total, "offset": offset, "limit": limit,
                                "groups": [get_group(db, group_id) for group_id in ids],
                                "places": list(place_map(db).values())}
                        if not approved:
                            possible_offset = max(0, int(params.get("possible_offset", ["0"])[0]))
                            data["possible_total"], data["possible_pairs"] = possible_pairs(db, limit, possible_offset)
                        self.json(200, data)
                    elif request.path in ("/api/group", "/api/group/details"):
                        require_grouped(db)
                        group_id = params.get("id", [""])[0]
                        if request.path == "/api/group":
                            row = group_for_path(db, params.get("path", [""])[0])
                            if not row:
                                self.json(404, {"error": "This photo is not ready for review yet"})
                                return
                            group_id = row["id"]
                        group = get_group(db, group_id)
                        if group["decision"] and group["decision"]["action"] in ("approve", "correct"):
                            group["approved_data"] = group_data(db, group_id)
                        self.json(200, {"group": group, "places": list(place_map(db).values())})
                    elif request.path == "/api/export":
                        fmt = params.get("format", ["json"])[0]
                        if fmt == "rejected":
                            body = render_rejected(rejected_files(db)).encode()
                            self.send(200, body, "text/csv; charset=utf-8", "delete-list.csv")
                            return
                        if fmt not in ("json", "csv", "sizes"):
                            raise ValueError("choose JSON or CSV")
                        records = export_records(db)
                        body = (json.dumps(records, indent=2) if fmt == "json" else
                                render_csv(records) if fmt == "csv" else render_sizes(records))
                        mime = "application/json" if fmt == "json" else "text/csv"
                        name = {"json": "approved.json", "csv": "approved.csv", "sizes": "approved-all-sizes.csv"}[fmt]
                        self.send(200, body.encode(), f"{mime}; charset=utf-8", name)
                    elif request.path.startswith("/api/image/"):
                        group_id = request.path.rsplit("/", 1)[1]
                        group_row(db, group_id)
                        row = member_for_path(db, group_id, params.get("path", [""])[0])
                        if row is None:
                            self.json(404, {"error": "Image is not in this photo group"})
                            return
                        size = min(1500, max(48, int(params.get("size", ["1500"])[0])))
                        with load_photo(media_root(db), row) as image:
                            image.thumbnail((size, size))
                            self.send(200, image_bytes(image), "image/jpeg")
                    else:
                        self.json(404, {"error": "Page not found"})
            except (OSError, ValueError, sqlite3.Error) as exc:
                busy = watcher and watcher.status()["phase"] in ("starting", "waiting", "processing", "resetting")
                self.json(409 if busy else 400, {"error": "The pipeline is updating the catalog. Try again shortly."
                                               if busy else str(exc)})

        def do_POST(self):
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if not self.local() or self.headers.get("Origin") != origin:
                self.json(403, {"error": "Review actions must come from this local page"})
                return
            if self.path == "/api/pipeline/ai" and watcher:
                watcher.request_content()
                self.json(202, {"queued": True})
                return
            if self.path == "/api/pipeline/run" and watcher:
                watcher.request_run()
                self.json(202, {"queued": True})
                return
            service_routes = ("/api/match", "/api/archive/add", "/api/group/change", "/api/pipeline/reset",
                              "/api/website/check", "/api/website/use", "/api/website/forget",
                              "/api/website/online", "/api/website/stop")
            sort_routes = {"/api/guide/approve": approve, "/api/guide/unapprove": unapprove,
                           "/api/guide/similar": settle_similar, "/api/guide/reject": reject,
                           "/api/guide/unreject": unreject, "/api/guide/reopen": reopen}
            if self.path not in ("/api/decision", "/api/review/tags", "/api/group/choose", "/api/photo/details", "/api/guide/confirm") and not (
                watcher and (self.path in service_routes or self.path in sort_routes)
            ):
                self.json(404, {"error": "Page not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.path == "/api/match" and self.headers.get_content_type() == "application/octet-stream":
                    limit = watcher.settings.intake.download_max_mb * 1024 * 1024
                    if not 0 < length <= limit:
                        raise ValueError("The image is empty or exceeds the configured upload limit.")
                    name = unquote(self.headers.get("X-Photo-Name", "image.jpg"))
                    self.connection.settimeout(30)
                    data = self.rfile.read(length)
                    if len(data) != length:
                        raise ValueError("The image upload was incomplete.")
                    watcher.match_job.start(name, upload=data, estimate=self.headers.get("X-Estimate-Conditions") == "1")
                    self.json(202, {"queued": True})
                    return
                if self.path == "/api/archive/add" and self.headers.get_content_type() == "multipart/form-data":
                    self.connection.settimeout(30)
                    limit = watcher.settings.intake.upload_max_mb * 1024 * 1024
                    result = import_folder(self.rfile, self.headers["Content-Type"], length, watcher.settings.media, limit)
                    watcher.pending.set()
                    self.json(201, result)
                    return
                if self.path == "/api/website/check":
                    if not 0 < length <= watcher.settings.intake.upload_max_mb * 1024 * 1024:
                        raise ValueError("The file is empty or larger than the configured upload limit.")
                    self.connection.settimeout(30)
                    self.json(200, watcher.website.receive(self.rfile, length, unquote(self.headers.get("X-File-Name", "")),
                                                           unquote(self.headers.get("X-Table-Prefix", ""))))
                    return
                if not 0 < length <= 65536 or self.headers.get_content_type() != "application/json":
                    raise ValueError("expected a JSON review of up to 64 KiB")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("expected a JSON object")
                if self.path == "/api/match":
                    watcher.match_job.start(payload.get("source"), estimate=payload.get("estimate", False))
                    self.json(202, {"queued": True})
                    return
                if self.path == "/api/archive/add":
                    result = add_to_archive(payload.get("source"), watcher.settings.media, watcher.settings.intake)
                    watcher.pending.set()
                    self.json(201, result)
                    return
                if self.path == "/api/website/online":
                    self.json(202, watcher.website.start_online(payload.get("address")))
                    return
                if self.path == "/api/website/stop":
                    watcher.website.stop_online()
                    self.json(200, {"stopped": True})
                    return
                if self.path == "/api/website/use":
                    watcher.connect_website(watcher.website.use, payload.get("id"))
                    self.json(202, {"queued": True})
                    return
                if self.path == "/api/website/forget":
                    watcher.connect_website(watcher.website.forget)
                    self.json(202, {"queued": True})
                    return
                if self.path == "/api/pipeline/reset":
                    if payload.get("confirm") != "RESET":
                        raise ValueError("Type RESET to confirm the catalog reset.")
                    watcher.request_reset()
                    self.json(202, {"queued": True})
                    return
                if self.path in sort_routes:
                    with review_catalog() as db:
                        result = sort_routes[self.path](db, payload)
                        if result["changed"]:
                            db.execute("INSERT OR REPLACE INTO stage_state VALUES ('group_review',?)",
                                       (key(revision(db, "group_review"), payload),))
                    if result["changed"]:
                        watcher.request_update(regroup=result.get("regroup", False))
                    watcher.record_review()
                    self.json(200, result)
                    return
                if self.path == "/api/group/change":
                    with review_catalog() as db:
                        update_group(db, payload)
                        db.execute("INSERT OR REPLACE INTO stage_state VALUES ('group_review',?)",
                                   (key(revision(db, "group_review"), payload),))
                    # A main photo applies at once. Other membership changes need a new grouping pass.
                    watcher.request_update(regroup=payload.get("action") not in (None, "select_main"))
                    watcher.record_review()
                    self.json(202, {"queued": True})
                    return
                if self.path == "/api/group/choose":
                    with review_catalog() as db:
                        require_grouped(db)
                        save_choice(db, payload["path"], payload["candidate"], payload["source_sha256"],
                                    payload["candidate_sha256"], payload["choice"])
                    if watcher:
                        watcher.record_review()
                    self.json(200, {"choice": payload["choice"]})
                    return
                with review_catalog() as db:
                    if self.path == "/api/review/tags":
                        require_grouped(db)
                        group = group_row(db, payload["group_id"])
                        if payload.get("signature") != group["signature"]:
                            raise ValueError("This group changed. Reopen it before editing tags.")
                        result = save_tags(db, group, payload.get("tags"))
                    elif self.path == "/api/photo/details":
                        result = update_details(db, payload)
                    elif self.path == "/api/guide/confirm":
                        result = confirm(db, payload)
                    else:
                        result = apply_review(db, payload, checks)
                if watcher:
                    watcher.record_review()
                self.json(200, {"result": result})
            except HTTPException as exc:
                self.json(exc.code, {"error": exc.description})
            except (KeyError, TypeError, ValueError, OSError, sqlite3.Error) as exc:
                self.json(400, {"error": str(exc)})

        def log_message(self, fmt, *args):
            message = fmt % args
            if "/api/events" in message or "GET /api/website/online" in message:
                return
            print(f"[PixelTrace] {self.address_string()} - {message}", flush=True)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"PixelTrace review at {url}", flush=True)
        if on_ready:
            on_ready()
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
