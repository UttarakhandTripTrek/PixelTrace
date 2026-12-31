"""Back up and clear a catalog before a full rescan."""

from contextlib import closing
from datetime import datetime, timezone
import sqlite3

from .catalog import access, media_root
from .inventory import init_catalog
from .schema import schema


def backup_and_reset(path, backup_dir):
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = backup_dir / f"{path.stem}-{stamp}.db"
    with access(path) as db, closing(sqlite3.connect(backup)) as saved, closing(sqlite3.connect(":memory:")) as empty:
        db.backup(saved)
        if saved.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Catalog backup did not pass the database check. Reset cancelled.")
        init_catalog(empty, media_root(db))
        empty.executescript(schema("catalog"))
        empty.backup(db)
    return backup
