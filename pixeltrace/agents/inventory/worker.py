from collections import Counter
import hashlib
import json
import os
from pathlib import Path

from ...intake.provenance import imported_source
from ...connectors.site_file import inside_media, read_site
from ...storage.connection import open_catalog, validate_catalog

from ...storage.inventory import (
    file_record, finish_scan, init_catalog, refresh_links, save_file, start_scan,
)
from .. import QUEUE
from .image import scan_file, signature
from .inputs import imported_attachment_matches, read_sources, read_wordpress, uploads_prefix


def discover(root, excluded, errors, folders=None):
    def record_error(exc):
        errors.append({"path": str(exc.filename), "stage": "discovery", "error": str(exc)})

    seen_dirs = set()
    for base, directories, files in os.walk(root, followlinks=True, onerror=record_error):
        try:
            stat = os.stat(base)
            dir_key = (stat.st_dev, stat.st_ino)
        except OSError as exc:
            record_error(exc)
            directories[:] = []
            continue
        if dir_key in seen_dirs:
            directories[:] = []
            continue
        seen_dirs.add(dir_key)
        if folders is not None:
            folders.append(Path(base))
        directories[:] = sorted(name for name in directories if not name.startswith("."))
        for name in sorted(files):
            path = Path(base) / name
            if not name.startswith(".") and path not in excluded and not path.is_symlink():
                try:
                    if path.is_file():
                        yield path
                except OSError as exc:
                    record_error(exc)


def website_matches(attachments, uploads, path, relative):
    """What the website data says about one file. Several answers mean that none is sure."""
    if imported := imported_source(path):
        return imported_attachment_matches(attachments, imported["image_url"])
    return attachments.get(uploads + relative) or attachments.get(relative, {})


def inventory(media, db_path, *, limit=None, wp_export=None, sources_csv=None, wp_prefix=None, site_data=None,
              progress=None):
    media = media.resolve(strict=True)
    if not media.is_dir():
        raise ValueError(f"media path is not a folder: {media}")
    inputs = {path.resolve(strict=True) for path in (wp_export, sources_csv, site_data) if path is not None}
    inputs.add(media / "sources.csv")
    db_path = validate_catalog(db_path, media, inputs)
    if wp_prefix and not wp_export:
        raise ValueError("--wp-prefix requires --wp-export")
    if wp_export and site_data:
        raise ValueError("use either site_data or wp_export, not both")
    attachments, attachment_count = (read_site(site_data) if site_data
                                     else read_wordpress(wp_export, wp_prefix) if wp_export else ({}, 0))
    sources = read_sources(sources_csv, media) if sources_csv else {}
    errors = []
    exif_errors = []
    counts = Counter()
    extensions = Counter()
    formats = Counter()
    selected = []
    revision = hashlib.sha256()
    limited = False
    uploads = uploads_prefix(media)
    with open_catalog(db_path) as db:
        init_catalog(db, media)
        start_scan(db)
        found = list(discover(media, inputs, errors))
        for index, path in enumerate(found, 1):
            if counts["selected"] == limit:
                limited = True
                break
            counts["selected"] += 1
            if progress:
                progress(item=path.relative_to(media).as_posix(), done=index, total=min(len(found), limit or len(found)),
                         queue=[item.relative_to(media).as_posix() for item in found[index:index + QUEUE]])
            extensions[path.suffix.lower() or "(none)"] += 1
            relative = path.relative_to(media).as_posix()
            imported = imported_source(path)
            matches = website_matches(attachments, uploads, path, relative)
            attachment = next(iter(matches.values())) if len(matches) == 1 else None
            if attachment and uploads and not imported:
                # Later stages compare this path with catalog paths, which start at the media folder.
                attachment = inside_media(attachment, relative, uploads)
            source_rows = sources.get(relative, [])
            counts["wp_matched"] += bool(attachment)
            counts["wp_ambiguous"] += len(matches) > 1
            counts["source_matched"] += bool(source_rows)
            if imported:
                source_rows = [*source_rows, imported]

            try:
                fingerprint = signature(path.stat())
            except OSError as exc:
                errors.append({"path": relative, "stage": "stat", "error": str(exc)})
                continue
            cached = file_record(db, relative)
            if cached and cached["fingerprint"] == fingerprint and cached["pixel_sha256"] is not None:
                counts["reused"] += 1
                refresh_links(db, relative, cached, attachment, source_rows)
                record = cached
            else:
                counts["scanned"] += 1
                scanned = scan_file(path)
                # Retry an unreadable or actively changing file on the next invocation.
                try:
                    unchanged = fingerprint == signature(path.stat())
                except OSError:
                    unchanged = False
                if not unchanged:
                    scanned.status = "error"
                    scanned.error = "file changed during scan"
                checkpoint = fingerprint if unchanged and scanned.sha256 else ""
                save_file(db, relative, checkpoint, scanned, attachment, source_rows)
                record = vars(scanned)

            selected.append((relative,))
            revision.update(json.dumps([
                relative, record["sha256"], record["status"], attachment, source_rows,
            ], sort_keys=True).encode())
            if record["status"] == "decoded":
                formats[record["format"]] += 1
                counts["exif"] += bool(record["exif_json"])
                counts["capture_time"] += bool(record["captured_at"])
                counts["gps"] += record["gps_latitude"] is not None
            elif record["status"] == "error":
                errors.append({"path": relative, "stage": "file", "error": record["error"]})
            else:
                counts["unsupported"] += 1
            if record["exif_error"]:
                exif_errors.append({"path": relative, "error": record["exif_error"]})

        finish_scan(db, selected, revision.hexdigest())

    return {
        "media": str(media),
        "catalog": str(db_path),
        "limit": limit,
        "limited": limited,
        "files_selected": counts["selected"],
        "scanned": counts["scanned"],
        "reused": counts["reused"],
        "extensions": dict(sorted(extensions.items())),
        "decoded_formats": dict(sorted(formats.items())),
        "unsupported_files": counts["unsupported"],
        "exif": {"decoded_images": sum(formats.values()), "with_exif": counts["exif"],
                 "with_capture_time": counts["capture_time"], "with_gps": counts["gps"]},
        "wordpress": {"attachments": attachment_count, "matched_files": counts["wp_matched"],
                      "ambiguous_files": counts["wp_ambiguous"]} if wp_export or site_data else None,
        "sources_csv": {"matched_files": counts["source_matched"]} if sources_csv else None,
        "errors": errors,
        "exif_errors": exif_errors,
    }
