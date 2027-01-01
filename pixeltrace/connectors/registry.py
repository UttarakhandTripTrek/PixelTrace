"""Every connector by name. To add one, write a convert function and name it here."""

import json

from .site_file import load_site, parse_site


def wordpress(path, prefix=None):
    from .wordpress import convert
    return convert(path, prefix)


def table(path, prefix=None):
    from .table import convert
    return convert(path)


# The endings of the files that each connector reads. A PixelTrace site file (.json) needs no connector.
CONNECTORS = {"wordpress": (wordpress, (".sql", ".sql.gz", ".xml")), "csv": (table, (".csv", ".tsv"))}


def connector_for(name):
    name = name.lower()
    if name.endswith(".json"):
        return "json"
    for connector, (_, endings) in CONNECTORS.items():
        if name.endswith(endings):
            return connector
    known = [".json", *(ending for _, endings in CONNECTORS.values() for ending in endings)]
    raise ValueError(f"PixelTrace can't read this kind of file. Choose a file that ends in {', '.join(known)}.")


def site_text(path, connector, prefix=None, name=None):
    """Any supported file as the text of a checked site file, and the checked data."""
    name = name or path.name
    if connector == "json":
        site = load_site(path, name)
        return path.read_text(encoding="utf-8-sig"), site
    text = json.dumps(CONNECTORS[connector][0](path, prefix), ensure_ascii=False, indent=1) + "\n"
    return text, parse_site(text, name)
