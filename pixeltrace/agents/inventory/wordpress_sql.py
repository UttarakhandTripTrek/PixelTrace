"""Read core WordPress records from a MySQL dump without executing its SQL."""

from collections import defaultdict
import gzip
import re

from .inputs import add_page_usages, index_attachments, page_details, relative_key, upload_key

CORE_COLUMNS = {
    "posts": ("ID", "post_author", "post_date", "post_date_gmt", "post_content", "post_title",
              "post_excerpt", "post_status", "comment_status", "ping_status", "post_password",
              "post_name", "to_ping", "pinged", "post_modified", "post_modified_gmt",
              "post_content_filtered", "post_parent", "guid", "menu_order", "post_type",
              "post_mime_type", "comment_count"),
    "postmeta": ("meta_id", "post_id", "meta_key", "meta_value"),
    "terms": ("term_id", "name", "slug", "term_group"),
    "term_taxonomy": ("term_taxonomy_id", "term_id", "taxonomy", "description", "parent", "count"),
    "term_relationships": ("object_id", "term_taxonomy_id", "term_order"),
}
META_KEYS = {"_wp_attached_file", "_wp_attachment_metadata", "_wp_attachment_image_alt", "_thumbnail_id",
             "_yoast_wpseo_focuskw", "_yoast_wpseo_metadesc"}
INSERT = re.compile(
    r"\s*INSERT(?:\s+IGNORE)?\s+INTO\s+(?:`[^\x60]+`\.)?`?(\w+)`?"
    r"\s*(?:\(([^()]+)\))?\s+VALUES\s*", re.I,
)
CREATE = re.compile(r"\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\(", re.I)
COLUMN = re.compile(r"^\s*`(\w+)`\s+", re.M)
PUNCTUATION = re.compile(r"['\"\x60;\\]")
VALUE = re.compile(r"""\s*(?:('(?:[^'\\]|\\[\s\S]|'')*')|([+-]?\d+(?:\.\d+)?|NULL)|([(),]))""", re.I)
ESCAPE = re.compile(r"\\([\s\S])")
ESCAPES = {"0": "\0", "n": "\n", "r": "\r", "t": "\t", "b": "\b", "Z": "\x1a"}


def statements(handle):
    quote = None
    parts = []
    for line in handle:
        if quote is None and not parts and line.lstrip().startswith(("--", "#", "/*")):
            continue
        start = 0
        escaped_through = -1
        for match in PUNCTUATION.finditer(line):
            token = match[0]
            index = match.start()
            if index <= escaped_through:
                continue
            if quote and token == "\\":
                escaped_through = index + 1
            elif quote and token == quote:
                if index + 1 < len(line) and line[index + 1] == quote:
                    escaped_through = index + 1
                else:
                    quote = None
            elif quote is None and token in ("'", '"', "`"):
                quote = token
            elif quote is None and token == ";":
                parts.append(line[start:index])
                yield "".join(parts)
                parts.clear()
                start = index + 1
        tail = line[start:]
        if tail.strip() or quote is not None:
            parts.append(tail)
    if quote or any(part.strip() for part in parts):
        raise ValueError("WordPress SQL dump ends inside a statement")


def rows(statement, start):
    position = start
    row = None
    after_value = False
    after_row = False
    while position < len(statement):
        match = VALUE.match(statement, position)
        if match is None:
            if not statement[position:].strip():
                break
            raise ValueError("unsupported value in WordPress SQL INSERT")
        string, atom, punctuation = match.groups()
        position = match.end()
        if row is None:
            if punctuation == "," and after_row:
                after_row = False
            elif punctuation == "(" and not after_row:
                row = []
                after_value = False
            else:
                raise ValueError("invalid row separator in WordPress SQL INSERT")
        elif punctuation == ")" and after_value:
            yield row
            row = None
            after_row = True
        elif punctuation == "," and after_value:
            after_value = False
        elif punctuation is None and not after_value:
            if string is not None:
                value = ESCAPE.sub(lambda entry: ESCAPES.get(entry[1], entry[1]),
                                   string[1:-1].replace("''", "'"))
            else:
                value = None if atom.upper() == "NULL" else atom
            row.append(value)
            after_value = True
        else:
            raise ValueError("invalid tuple in WordPress SQL INSERT")
    if row is not None or not after_row:
        raise ValueError("truncated WordPress SQL INSERT")


def table_parts(name):
    for kind in CORE_COLUMNS:
        if name.endswith("_" + kind):
            return name[:-len(kind)], kind
    return None


def read_sql(path, prefix=None):
    opener = gzip.open if path.name.lower().endswith(".gz") else open
    catalogs = defaultdict(lambda: defaultdict(list))
    schemas = {}
    prefixes = set()
    with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
        for statement in statements(handle):
            match = INSERT.match(statement) or CREATE.match(statement)
            if not match:
                continue
            table = match[1]
            parts = table_parts(table)
            if parts is None:
                continue
            table_prefix, kind = parts
            if prefix and table_prefix != prefix:
                continue
            if kind == "posts":
                prefixes.add(table_prefix)
            if match.re is CREATE:
                schemas[table] = tuple(COLUMN.findall(statement))
                continue
            columns = (tuple(column.strip(" `\n\r\t") for column in match[2].split(","))
                       if match[2] else schemas.get(table) or CORE_COLUMNS[kind])
            for values in rows(statement, match.end()):
                if len(values) != len(columns):
                    raise ValueError(f"{table}: row length does not match the exported columns")
                row = dict(zip(columns, values))
                if kind == "posts" and row.get("post_type") not in ("attachment", "post", "page"):
                    continue
                if kind == "postmeta" and row.get("meta_key") not in META_KEYS:
                    continue
                catalogs[table_prefix][kind].append(row)
    if len(prefixes) != 1:
        if prefixes:
            raise ValueError("This export holds multiple WordPress sites. Write the table prefix of the one you want: "
                             + ", ".join(sorted(prefixes)))
        raise ValueError("SQL dump has no matching WordPress posts table")
    return collect_catalog(catalogs[next(iter(prefixes))])


def collect_catalog(tables):
    meta = defaultdict(dict)
    for row in tables["postmeta"]:
        meta[row["post_id"]][row["meta_key"]] = row["meta_value"] or ""
    names = {row["term_id"]: row["name"] for row in tables["terms"]}
    taxonomy = {row["term_taxonomy_id"]: names.get(row["term_id"]) for row in tables["term_taxonomy"]}
    tags = defaultdict(set)
    for row in tables["term_relationships"]:
        name = taxonomy.get(row["term_taxonomy_id"])
        if name:
            tags[row["object_id"]].add(name)
    by_id, by_path, attachments = defaultdict(list), defaultdict(list), defaultdict(dict)
    count = 0
    pages = {post["ID"]: page_details(post.get("guid"), post.get("post_title"), sorted(tags[post["ID"]]),
                                      post.get("post_name"), meta[post["ID"]])
             for post in tables["posts"]
             if post["post_type"] != "attachment" and post.get("post_status") not in ("trash", "auto-draft")}
    for post in tables["posts"]:
        post_id = post["ID"]
        metadata = meta[post_id]
        url = post.get("guid") or ""
        title = post.get("post_title") or ""
        description = post.get("post_content") or ""
        if post["post_type"] == "attachment":
            count += 1
            relative = relative_key(metadata.get("_wp_attached_file", "")) or upload_key(url)
            if relative:
                attachment_id = int(post_id)
                attachments[relative][attachment_id] = {
                    "id": attachment_id, "path": relative, "url": url, "title": title,
                    "alt_text": metadata.get("_wp_attachment_image_alt", ""),
                    "caption": post.get("post_excerpt") or "", "description": description,
                    "attachment_metadata": metadata.get("_wp_attachment_metadata", ""),
                    "uploaded_at": post.get("post_date") or "", "uploaded_to": pages.get(post.get("post_parent")),
                }
        elif post.get("post_status") not in ("trash", "auto-draft"):
            thumbnail = metadata.get("_thumbnail_id", "")
            add_page_usages(by_id, by_path, description, url, title, sorted(tags[post_id]),
                            int(thumbnail) if thumbnail.isdecimal() else None,
                            metadata.get("_yoast_wpseo_focuskw"))
    return index_attachments(attachments, by_id, by_path), count
