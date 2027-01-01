"""Read website data from a web address: a file, or a WordPress site that shares its photo list."""

from collections import defaultdict
from html import unescape
import json
from pathlib import PurePosixPath
import re
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from ..agents.inventory.inputs import add_page_usages, index_attachments, relative_key, upload_key
from .registry import connector_for
from .wordpress import site_file

PAGE_SIZE = 100
RESPONSE_MAX = 64 * 1024 * 1024
WAITS = 1, 4
API = "https://api.w.org/"
# Types that WordPress uses for itself. Every other public type can hold pages with photos.
INTERNAL = {"attachment", "nav_menu_item"}
PHOTO_FIELDS = "id,date,slug,title,alt_text,caption,description,media_details,source_url,post"
PAGE_FIELDS = "id,link,slug,title,content,featured_media,categories,tags,yoast_head_json.description"


class Stopped(Exception):
    pass


def check_address(raw):
    try:
        url = urlsplit(raw)
        valid = url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Enter a web address such as https://example.com, without a password in it.")
    return raw


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_address(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def certificates():
    context = ssl.create_default_context()
    try:
        # Python from python.org on a Mac has no certificates of its own.
        import certifi
        context.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return context


class Web:
    def __init__(self, timeout, stopped=lambda: False):
        self.timeout = timeout
        self.stopped = stopped
        self.opener = build_opener(Redirects(), HTTPSHandler(context=certificates()))

    def open(self, url):
        """Open an address, and try again when the website is busy."""
        request = Request(check_address(url), headers={"User-Agent": "PixelTrace/0.1"})
        host = urlsplit(url).hostname
        for wait in (*WAITS, None):
            if self.stopped():
                raise Stopped()
            try:
                return self.opener.open(request, timeout=self.timeout)
            except HTTPError as exc:
                if wait is None or exc.code not in (429, 500, 502, 503, 504):
                    raise
            except (URLError, TimeoutError, ConnectionError) as exc:
                if wait is None:
                    reason = getattr(exc, "reason", None) or exc
                    raise ValueError(f"{host} could not be reached: {reason}. Check the address and your connection.") from exc
            time.sleep(wait)

    def blocks(self, response, limit):
        size = 0
        while block := response.read(1 << 20):
            size += len(block)
            if size > limit:
                raise ValueError(f"The answer of the website is larger than {limit // 1024 // 1024} MB.")
            if self.stopped():
                raise Stopped()
            yield block

    def json(self, url):
        with self.open(url) as response:
            body = b"".join(self.blocks(response, RESPONSE_MAX))
            return json.loads(body), response.headers


def plain(field):
    """The text of a field that WordPress sends as HTML."""
    text = field.get("rendered") if isinstance(field, dict) else field
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", " ", text or ""))).strip()


def file_kind(url, content_type):
    """The name and connector of a file behind an address, or None for a page."""
    name = unquote(PurePosixPath(urlsplit(url).path).name)
    try:
        return name, connector_for(name)
    except ValueError:
        for kind, ending in (("application/json", ".json"), ("text/csv", ".csv")):
            if content_type == kind:
                return (name or "download") + ending, connector_for(ending)
    return None


def find_api(web, address):
    """The address of the WordPress REST API, or the file that is at the address."""
    try:
        response = web.open(address)
    except HTTPError as exc:
        raise ValueError(f"{address} answered with error {exc.code}. Check the address.") from None
    url = response.geturl()
    if kind := file_kind(url, response.headers.get_content_type()):
        return response, kind, None
    with response:
        for link in response.headers.get_all("Link") or []:
            if found := re.search(r'<([^>]+)>\s*;[^,]*rel="?' + re.escape(API), link):
                return None, None, urljoin(url, found[1])
        page = b"".join([response.read(2 * 1024 * 1024)]).decode("utf-8", "replace")
    for tag in re.findall(r"<link\b[^>]*>", page):
        if API in tag and (found := re.search(r"""href=["']([^"']+)""", tag)):
            return None, None, urljoin(url, unescape(found[1]))
    guess = url.partition("?")[0].partition("#")[0].rstrip("/") + "/wp-json/"
    try:
        data, _ = web.json(guess)
        if "wp/v2" in data.get("namespaces", ()):
            return None, None, guess
    except (HTTPError, ValueError, AttributeError):
        pass
    raise ValueError(f"{urlsplit(url).hostname} does not look like a WordPress site, or it hides its photo list. "
                     "Enter the link of a JSON or CSV file, or choose a file below.")


def api_url(root, route, **query):
    # Some sites use https://example.com/?rest_route=/ instead of https://example.com/wp-json/.
    return f"{root.rstrip('/')}/wp/v2/{route}" + (("&" if "?" in root else "?") + urlencode(query) if query else "")


def collection(web, root, route, progress=None, **query):
    """Every entry of one list, page by page."""
    entries, page, total = {}, 1, None
    while total is None or page <= total:
        batch, headers = web.json(api_url(root, route, per_page=PAGE_SIZE, page=page, orderby="id", order="asc", **query))
        if not isinstance(batch, list):
            raise ValueError("The website sent an unexpected answer.")
        entries.update((entry["id"], entry) for entry in batch)
        count = headers.get("X-WP-Total", "")
        pages = headers.get("X-WP-TotalPages", "")
        total = int(pages) if pages.isdecimal() else page + (len(batch) == PAGE_SIZE)
        if progress:
            progress(len(entries), int(count) if count.isdecimal() else None)
        page += 1
    return list(entries.values())


def page_types(web, root):
    try:
        types, _ = web.json(api_url(root, "types"))
        found = [(entry["rest_base"], entry.get("name") or name) for name, entry in types.items()
                 if name not in INTERNAL and not name.startswith("wp_") and entry.get("rest_base")
                 and entry.get("rest_namespace", "wp/v2") == "wp/v2"]
    except (HTTPError, ValueError, AttributeError, KeyError, TypeError):
        found = []
    return found or [("posts", "Posts"), ("pages", "Pages")]


def optional(web, root, route, progress=None, **query):
    """A list that some websites keep private."""
    try:
        return collection(web, root, route, progress, **query)
    except HTTPError:
        return []


def photo_record(entry, pages):
    details = entry.get("media_details")
    details = details if isinstance(details, dict) else {}
    url = entry.get("source_url") or ""
    path = relative_key(details.get("file") or "") or upload_key(url)
    if not path:
        return None
    folder = PurePosixPath(path).parent
    sizes = details.get("sizes")
    names = {size.get("file") for size in sizes.values() if isinstance(size, dict)} if isinstance(sizes, dict) else set()
    original = details.get("original_image")
    meta = details.get("image_meta")
    return {"id": entry["id"], "path": path, "url": url, "title": plain(entry.get("title")),
            "alt_text": entry.get("alt_text") or "", "caption": plain(entry.get("caption")),
            "description": plain(entry.get("description")), "attachment_metadata": "",
            # The size called "full" has the name of the photo itself.
            "sizes": sorted({str(folder / name) for name in names if name} - {path}),
            "original_file": str(folder / original) if original else "",
            "image_meta": meta if isinstance(meta, dict) else {},
            "uploaded_at": entry.get("date") or "", "uploaded_to": pages.get(entry.get("post"))}


def read_wordpress_site(web, root, progress):
    """What a WordPress site shows to everyone, as a site file."""
    try:
        photos = collection(web, root, "media", lambda done, total: progress("Reading photos", done, total),
                            media_type="image", _fields=PHOTO_FIELDS)
    except HTTPError as exc:
        raise ValueError(f"This website does not share its photo list (error {exc.code}). "
                         "Export it from WordPress instead, and choose the file below.") from None
    if not photos:
        raise ValueError("This website shares no photos.")
    names = {entry["id"]: plain(entry.get("name")) for route in ("categories", "tags")
             for entry in optional(web, root, route, _fields="id,name")}
    pages, by_id, by_path = {}, defaultdict(list), defaultdict(list)
    for route, label in page_types(web, root):
        for entry in optional(web, root, route, lambda done, total: progress(f"Reading {label.lower()}", done, total),
                              _fields=PAGE_FIELDS):
            url, title = entry.get("link") or "", plain(entry.get("title"))
            terms = sorted(filter(None, (names.get(term) for term in
                                         [*(entry.get("categories") or []), *(entry.get("tags") or [])])))
            head = entry.get("yoast_head_json")
            pages[entry["id"]] = {"source_page": url, "title": title, "terms": terms, "slug": entry.get("slug") or "",
                                  "focus": "", "summary": (head.get("description") or "") if isinstance(head, dict) else ""}
            content = entry.get("content")
            add_page_usages(by_id, by_path, (content.get("rendered") or "") if isinstance(content, dict) else "",
                            url, title, terms, entry.get("featured_media") or None)
    attachments = defaultdict(dict)
    for record in filter(None, (photo_record(entry, pages) for entry in photos)):
        attachments[record["path"]][record["id"]] = record
    index_attachments(attachments, by_id, by_path)
    return site_file([record for records in attachments.values() for record in records.values()])


def read_address(address, folder, settings, progress, stopped=lambda: False):
    """Put the data behind an address into a file in the folder. Returns the file, its name and its connector."""
    address = address.strip()
    if address and "://" not in address:
        address = "https://" + address
    check_address(address)
    web = Web(settings.download_timeout_seconds, stopped)
    progress("Opening the website", 0, None)
    response, kind, root = find_api(web, address)
    if kind:
        name, connector = kind
        path = folder / ("download" + "".join(PurePosixPath(name.lower()).suffixes[-2:]))
        with response, path.open("xb") as target:
            length = response.headers.get("Content-Length", "")
            total = int(length) // 1000 if length.isdecimal() else None
            done = 0
            for block in web.blocks(response, settings.upload_max_mb * 1024 * 1024):
                target.write(block)
                done += len(block)
                progress("Downloading (KB)", done // 1000, total)
        return path, name, connector
    site = read_wordpress_site(web, root, progress)
    site["site"]["url"] = address
    path = folder / "website.json"
    path.write_text(json.dumps(site, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path, urlsplit(address).hostname, "online"
