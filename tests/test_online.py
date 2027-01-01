"""Reading website data from a web address, with a small stand-in for a WordPress site."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from pixeltrace.connectors import online
from pixeltrace.connectors.site_file import load_site
from pixeltrace.workflow.website import Website

INTAKE = SimpleNamespace(download_timeout_seconds=5, upload_max_mb=1)


def photo(number, file, **details):
    name = file.rsplit("/", 1)[-1]
    return {"id": number, "date": "2024-05-31T17:45:00", "title": {"rendered": f"Hill &amp; lake {number}"},
            "alt_text": "Green hill", "caption": {"rendered": "<p>A caption</p>\n"},
            "description": {"rendered": '<p class="attachment"><a href="x"><img src="y"></a></p>'},
            "source_url": f"https://cdn.example.org/{file}", "post": 50, "media_details": {
                "file": file, "sizes": {"medium": {"file": name.replace(".jpg", "-300x200.jpg")}, "full": {"file": name}},
                "image_meta": {"camera": "Canon 60D", "created_timestamp": "1460544382", "iso": "100", "keywords": []}, **details}}


class Site(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", code=200, **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": len(body), **headers}.items():
            self.send_header(name.replace("_", "-"), str(value))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        site = self.server
        url = urlsplit(self.path)
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        base = f"http://127.0.0.1:{site.server_port}"
        if url.path in site.files:
            return self.reply(*site.files[url.path])
        route = query.get("rest_route") or url.path.removeprefix("/wp-json")
        if route == "/":
            return self.reply(b"<html></html>", "text/html", **({"Link": f'<{base}{site.root}>; rel="https://api.w.org/"'} if site.root else {}))
        if route not in site.lists:
            return self.reply({}, code=404)
        answer = site.lists[route]
        if isinstance(answer, int):
            site.lists[route] = site.later.pop(route, answer)
            return self.reply({}, code=answer)
        if isinstance(answer, dict):
            return self.reply(answer)
        size, page = int(query["per_page"]), int(query["page"])
        part = answer[(page - 1) * size:page * size]
        if page > 1 and not part:
            return self.reply({}, code=400)
        self.reply(part, X_WP_Total=len(answer), X_WP_TotalPages=-(-len(answer) // size))


class OnlineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.site.files, self.site.later, self.site.root = {}, {}, "/wp-json/"
        self.site.lists = {
            "/wp/v2/media": [photo(1, "2024/05/hill-scaled.jpg", original_image="hill.jpg"), photo(2, "2024/05/lake.jpg")],
            "/wp/v2/types": {"post": {"rest_base": "posts", "name": "Posts"}, "trip": {"rest_base": "trip", "name": "Trips"},
                             "page": {"rest_base": "pages"}, "wp_block": {"rest_base": "blocks"}, "attachment": {"rest_base": "media"}},
            "/wp/v2/categories": [{"id": 3, "name": "Treks &amp; trips"}], "/wp/v2/pages": 401,
            "/wp/v2/trip": [{"id": 50, "link": "https://example.org/one", "slug": "one", "title": {"rendered": "Day &#8211; one"},
                             "content": {"rendered": '<p>Snow fell</p><figure><img class="wp-image-1" src="x" alt="On page">'
                                                     "<figcaption>Cap</figcaption></figure>"}, "featured_media": 2, "categories": [3],
                             "yoast_head_json": {"description": "A snowy day"}}]}
        Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        self.address = f"http://127.0.0.1:{self.site.server_port}"
        waits = patch.object(online, "WAITS", (0, 0))
        waits.start()
        self.addCleanup(waits.stop)

    def read(self, address=None, progress=lambda *args: None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            path, name, connector = online.read_address(address or self.address, Path(folder), INTAKE, progress)
            return path.read_bytes(), name, connector, load_site(path) if path.suffix == ".json" else None

    def test_wordpress_site_gives_its_photos_sizes_and_pages(self):
        _, name, connector, site = self.read()
        self.assertEqual((name, connector), ("127.0.0.1", "online"))
        hill, lake = site.photos
        self.assertEqual((hill.file, hill.original_file, hill.sizes),
                         ("2024/05/hill-scaled.jpg", "2024/05/hill.jpg", ["2024/05/hill-scaled-300x200.jpg"]))
        self.assertEqual((hill.title, hill.caption, hill.description, hill.uploaded),
                         ("Hill & lake 1", "A caption", "", "2024-05-31T17:45:00"))
        self.assertEqual((hill.camera.model, hill.camera.taken, hill.camera.iso), ("Canon 60D", "2016-04-13 10:46", 100))
        self.assertEqual((hill.used_on[0].alt_text, hill.used_on[0].caption, len(lake.used_on)), ("On page", "Cap", 1))
        self.assertEqual([(page.title, page.summary, page.categories) for page in site.pages],
                         [("Day – one", "A snowy day", ["Treks & trips"])])

    def test_long_lists_are_read_to_the_end_with_progress(self):
        self.site.lists["/wp/v2/media"] = [photo(number, f"{number}.jpg") for number in range(1, 251)]
        self.site.root = "/?rest_route=/"
        steps = []
        self.assertEqual(len(self.read(progress=lambda *step: steps.append(step))[3].photos), 250)
        self.assertIn(("Reading photos", 200, 250), steps)

    def test_busy_website_is_asked_again(self):
        self.site.later["/wp/v2/media"] = self.site.lists["/wp/v2/media"]
        self.site.lists["/wp/v2/media"] = 503
        self.assertEqual(len(self.read()[3].photos), 2)

    def test_link_to_a_file_is_downloaded(self):
        self.site.files = {"/photos.csv": (b"file,title\na.jpg,Hill\n", "text/plain"), "/export": (b"file\na.jpg\n", "text/csv"),
                           "/big.csv": (b"x" * (1 << 20) + b"x", "text/csv")}
        self.assertEqual(self.read(self.address + "/photos.csv")[:3], (b"file,title\na.jpg,Hill\n", "photos.csv", "csv"))
        self.assertEqual(self.read(self.address + "/export")[1:3], ("export.csv", "csv"))
        with self.assertRaisesRegex(ValueError, "larger than 1 MB"):
            self.read(self.address + "/big.csv")

    def test_problems_are_explained(self):
        self.site.lists["/wp/v2/media"] = 401
        with self.assertRaisesRegex(ValueError, "does not share its photo list"):
            self.read()
        self.site.root = ""
        with self.assertRaisesRegex(ValueError, "does not look like a WordPress site"):
            self.read()
        with self.assertRaisesRegex(ValueError, "error 404"):
            self.read(self.address + "/nothing")
        with self.assertRaisesRegex(ValueError, "could not be reached"):
            self.read("http://127.0.0.1:1")
        for address in ("file:///etc/passwd", "https://me:secret@example.org", "https://"):
            with self.subTest(address), self.assertRaisesRegex(ValueError, "Enter a web address"):
                self.read(address)

    def test_dashboard_reads_a_website_and_waits_for_approval(self):
        media = self.root / "uploads" / "2024"
        (media / "05").mkdir(parents=True)
        for name in ("lake.jpg", "lake-300x200.jpg", "other.jpg"):
            Image.new("RGB", (30, 20)).save(media / "05" / name)
        settings = SimpleNamespace(media=media, db=self.root / "data" / "catalog.db", site_data=None, wp_export=None,
                                   wp_prefix=None, intake=INTAKE)
        website = Website(settings)
        website.start_online(self.address)
        for _ in range(100):
            if (job := website.online())["status"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job["status"], "done", job)
        self.assertEqual((job["found"]["matched"], job["found"]["files"]), (2, 3))
        self.assertIsNone(settings.site_data)
        website.use(job["found"]["id"])
        self.assertEqual((website.status()["address"], settings.site_data), (self.address, website.saved))
        self.assertEqual(website.online(), {"status": "idle"})


if __name__ == "__main__":
    unittest.main()
