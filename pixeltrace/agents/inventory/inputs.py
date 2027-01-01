from collections import defaultdict
import csv
from html.parser import HTMLParser
from pathlib import PurePosixPath
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
WP_FILE = re.compile(r's:\d+:"(?:file|original_image)";s:\d+:"([^"/\\]+)";')


def relative_key(value):
    path = PurePosixPath(value.strip())
    if path.is_absolute() or path == PurePosixPath(".") or ".." in path.parts:
        return None
    return path.as_posix()


def read_sources(path, media):
    sources = defaultdict(list)
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = ("filename", "source_page", "image_url", "site_alt_text")
        if not reader.fieldnames or not set(columns).issubset(reader.fieldnames):
            raise ValueError(f"{path}: expected CSV columns {', '.join(columns)}")
        for row in reader:
            if any(row[column] is None for column in columns):
                raise ValueError(f"{path}:{reader.line_num}: incomplete source row")
            filename = relative_key(row["filename"])
            if filename is None:
                raise ValueError(f"{path}:{reader.line_num}: expected a relative filename")
            # The included manifest names paths relative to the media folder's parent.
            prefix = f"{media.name}/"
            if filename.startswith(prefix) and not (media / filename).is_file():
                filename = filename[len(prefix):]
            sources[filename].append({column: row[column] for column in columns[1:]})
    return sources


def read_wordpress(path, prefix=None):
    if path.name.lower().endswith((".sql", ".sql.gz")):
        from .wordpress_sql import read_sql
        return read_sql(path, prefix)
    if prefix:
        raise ValueError("--wp-prefix is only used with WordPress SQL dumps")
    attachments = defaultdict(dict)
    usage_by_path = defaultdict(list)
    usage_by_id = defaultdict(list)
    count = 0
    pages, parents = {}, []
    channel = None
    namespace = None
    root = None
    # Only keep attachment fields. Detach completed items to bound parser memory.
    with path.open("rb") as handle:
        events = ElementTree.iterparse(handle, events=("start", "end", "start-ns"))
        for event, node in events:
            if event == "start-ns":
                _, uri = node
                if uri.startswith(("http://wordpress.org/export/", "https://wordpress.org/export/")):
                    namespace = f"{{{uri}}}"
            elif event == "start" and root is None:
                root = node
                if root.tag != "rss":
                    raise ValueError(f"{path}: expected a WordPress WXR XML export")
            elif event == "start" and node.tag == "channel":
                channel = node
            elif event == "end" and node.tag == "item" and channel is not None:
                post_type = node.findtext(f"{namespace}post_type") if namespace else None
                if post_type == "attachment":
                    count += 1
                    record = wordpress_attachment(node, namespace)
                    if record["path"]:
                        attachments[record["path"]][record["id"]] = record
                        parents.append((record, node.findtext(f"{namespace}post_parent")))
                elif post_type in ("post", "page") and node.findtext(f"{namespace}status") != "trash":
                    meta = item_meta(node, namespace)
                    terms = [tag.text for tag in node.findall("category") if tag.text]
                    pages[node.findtext(f"{namespace}post_id")] = page_details(
                        node.findtext("link"), node.findtext("title"), terms, node.findtext(f"{namespace}post_name"), meta)
                    add_page_usages(usage_by_id, usage_by_path, node.findtext(CONTENT, ""),
                                    node.findtext("link", ""), node.findtext("title", ""), terms,
                                    focus=meta.get("_yoast_wpseo_focuskw"))
                channel.remove(node)
    if channel is None or namespace is None:
        raise ValueError(f"{path}: expected a WordPress WXR XML export")
    for record, parent in parents:
        record["uploaded_to"] = pages.get(parent)
    return index_attachments(attachments, usage_by_id, usage_by_path), count


def page_details(url, title, terms, slug, meta):
    """What the site says about the page that a photo was uploaded for."""
    return {"source_page": url or "", "title": title or "", "terms": terms, "slug": slug or "",
            "focus": meta.get("_yoast_wpseo_focuskw") or "", "summary": meta.get("_yoast_wpseo_metadesc") or ""}


def add_page_usages(by_id, by_path, html, page, title, terms, featured_id=None, focus=None):
    content = PageImages()
    content.feed(html)
    page_info = {"source_page": page, "title": title, "terms": terms, **({"focus": focus} if focus else {})}
    used_ids = set()
    for attrs, nearby, caption in content.images:
        url = attrs.get("src") or attrs.get("data-src") or ""
        usage = {**page_info, "site_alt_text": attrs.get("alt") or "",
                 "image_url": url, "context": nearby, "caption": caption}
        image_id = re.search(r"\bwp-image-(\d+)\b", attrs.get("class") or "")
        from_url = upload_key(url)
        if image_id:
            used_ids.add(int(image_id[1]))
            by_id[int(image_id[1])].append(usage)
        elif from_url:
            by_path[from_url].append(usage)
    if featured_id is not None and featured_id not in used_ids:
        by_id[featured_id].append(page_info)


def index_attachments(attachments, usage_by_id, usage_by_path):
    indexed = defaultdict(dict)
    for attachment_path, records in attachments.items():
        for record in records.values():
            variants = {attachment_path, *record.get("sizes", ()), *filter(None, [record.get("original_file")])}
            variants.update(str(PurePosixPath(attachment_path).parent / name)
                            for name in WP_FILE.findall(record["attachment_metadata"]))
            record["usages"] = usage_by_id[record["id"]] + [
                usage for variant in sorted(variants) for usage in usage_by_path[variant]
            ]
            for variant in variants:
                indexed[variant][record["id"]] = record
    return indexed


class PageImages(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.images = []
        self.recent_text = ""
        self.figure_start = None
        self.in_caption = False
        self.caption = ""

    def handle_starttag(self, tag, attrs):
        if tag == "figure":
            self.figure_start = len(self.images)
            self.caption = ""
        elif tag == "figcaption" and self.figure_start is not None:
            self.in_caption = True
        elif tag == "img":
            self.images.append((dict(attrs), self.recent_text.strip(), ""))

    def handle_data(self, data):
        self.recent_text = (self.recent_text + " " + data.strip())[-600:]
        if self.in_caption:
            self.caption = (self.caption + " " + data.strip())[:600]

    def handle_endtag(self, tag):
        if tag == "figcaption":
            self.in_caption = False
        elif tag == "figure" and self.figure_start is not None:
            for index in range(self.figure_start, len(self.images)):
                attrs, text, _ = self.images[index]
                self.images[index] = attrs, text, self.caption.strip()
            self.figure_start = None


def upload_key(url):
    if url:
        _, separator, path = unquote(urlsplit(url).path).partition("/wp-content/uploads/")
        if separator:
            return relative_key(path)
    return None


def uploads_prefix(media):
    """Path of the media folder inside a WordPress uploads folder, such as "2015/" for uploads/2015."""
    parts = media.parts
    if "uploads" not in parts:
        return ""
    inner = parts[len(parts) - parts[::-1].index("uploads"):]
    return "".join(f"{part}/" for part in inner)


def imported_attachment_matches(attachments, url):
    host = urlsplit(url).hostname
    return {attachment_id: record for attachment_id, record in
            attachments.get(upload_key(url), {}).items()
            if urlsplit(record["url"]).hostname == host}


def item_meta(item, namespace):
    return {entry.findtext(f"{namespace}meta_key"): entry.findtext(f"{namespace}meta_value", "")
            for entry in item.findall(f"{namespace}postmeta")}


def wordpress_attachment(item, namespace):
    meta = item_meta(item, namespace)
    attachment_id = item.findtext(f"{namespace}post_id", "")
    if not attachment_id.isascii() or not attachment_id.isdecimal():
        raise ValueError("WordPress attachment is missing a numeric post ID")
    url = item.findtext(f"{namespace}attachment_url", "")
    return {
        "id": int(attachment_id),
        "path": relative_key(meta.get("_wp_attached_file", "")) or upload_key(url),
        "url": url,
        "title": item.findtext("title", ""),
        "alt_text": meta.get("_wp_attachment_image_alt", ""),
        "caption": excerpt_text(item),
        "description": item.findtext(CONTENT, ""),
        "attachment_metadata": meta.get("_wp_attachment_metadata", ""),
        "uploaded_at": item.findtext(f"{namespace}post_date") or "", "uploaded_to": None,
    }


def excerpt_text(item):
    for child in item:
        if child.tag.startswith(("{http://wordpress.org/export/", "{https://wordpress.org/export/")) and (
            child.tag.endswith("/excerpt/}encoded")
        ):
            return child.text or ""
    return ""
