"""Packaged SQLite schema files."""

from importlib.resources import files


def schema(name):
    return files(__package__).joinpath(f"{name}.sql").read_text(encoding="utf-8")
