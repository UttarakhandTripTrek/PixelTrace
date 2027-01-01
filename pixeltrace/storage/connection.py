"""Open local SQLite catalogs with an exclusive writer lock."""

from contextlib import closing, contextmanager
import fcntl
import sqlite3


def validate_catalog(db_path, media, excluded):
    db_path = db_path.resolve()
    for suffix in ("", "-journal", "-wal", "-shm", "-scan-lock"):
        target = db_path.with_name(db_path.name + suffix)
        if target.resolve().is_relative_to(media) or target.resolve() in excluded:
            raise ValueError("catalog and its SQLite sidecars must be outside the media folder and input files")
        if target.is_symlink() or (target.exists() and target.stat().st_nlink > 1):
            raise ValueError(f"catalog path must not be linked: {target}")
    return db_path


@contextmanager
def open_catalog(path):
    lock_path = path.with_name(path.name + "-scan-lock")
    with lock_path.open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"another scan is using {path}") from exc
        with closing(sqlite3.connect(path)) as db:
            yield db
