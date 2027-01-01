"""Transactions for file records and the current inventory snapshot."""

import json
import sqlite3

from .schema import schema


def init_catalog(db, media):
    db.row_factory = sqlite3.Row
    # Keep dashboard reads and concurrent agent writes off the rollback journal.
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(schema("inventory"))
    with db:
        if "pixel_sha256" not in {row["name"] for row in db.execute("PRAGMA table_info(files)")}:
            db.execute("ALTER TABLE files ADD COLUMN pixel_sha256 TEXT")
        db.execute("INSERT OR IGNORE INTO archive VALUES (1, ?)", (str(media),))
        if db.execute("SELECT media_root FROM archive WHERE id = 1").fetchone()[0] != str(media):
            raise ValueError("catalog belongs to a different media folder")


def save_file(db, relative, fingerprint, scanned, attachment, sources):
    record = {"path": relative, "fingerprint": fingerprint, **vars(scanned),
              "wp_attachment_id": attachment["id"] if attachment else None,
              "wordpress_json": json.dumps(attachment) if attachment else None,
              "sources_json": json.dumps(sources)}
    fields = tuple(record)
    updates = ", ".join(f"{field} = excluded.{field}" for field in fields if field != "path")
    with db:
        db.execute(
            f"INSERT INTO files ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)}) "
            f"ON CONFLICT(path) DO UPDATE SET {updates}", tuple(record.values()),
        )


def refresh_links(db, relative, cached, attachment, sources):
    attachment_id = attachment["id"] if attachment else None
    wordpress_json = json.dumps(attachment) if attachment else None
    sources_json = json.dumps(sources)
    if (attachment_id, wordpress_json, sources_json) != (
        cached["wp_attachment_id"], cached["wordpress_json"], cached["sources_json"],
    ):
        with db:
            db.execute(
                "UPDATE files SET wp_attachment_id = ?, wordpress_json = ?, sources_json = ? WHERE path = ?",
                (attachment_id, wordpress_json, sources_json, relative),
            )


def start_scan(db):
    with db:
        db.execute("INSERT OR REPLACE INTO stage_state VALUES ('scan_in_progress','1')")


def file_record(db, relative):
    return db.execute("SELECT * FROM files WHERE path = ?", (relative,)).fetchone()


def finish_scan(db, selected, revision):
    with db:
        db.execute("DELETE FROM latest_inventory")
        db.executemany("INSERT INTO latest_inventory (path) VALUES (?)", selected)
        db.execute("INSERT OR REPLACE INTO stage_state VALUES ('scan',?)", (revision,))
        db.execute("DELETE FROM stage_state WHERE stage='scan_in_progress'")
