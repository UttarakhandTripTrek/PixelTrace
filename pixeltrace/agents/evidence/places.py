"""Load place configuration, resolve aliases and compare coordinates."""

from importlib import resources
import math
import re
import unicodedata

import yaml

from ...identity import key
from ...storage.evidence import replace_places

UNKNOWN = "unknown"
# A main place is saved as "trek", the name from the first version, so that older catalogs keep working.
MAIN_TYPES = ("main", "trek")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))



def load_places(db, path):
    content = path.read_bytes() if path else resources.files("pixeltrace.configuration").joinpath("places.yaml").read_bytes()
    document = yaml.safe_load(content)
    if not isinstance(document, dict) or not isinstance(document.get("places"), list):
        raise ValueError("place YAML must define a places list")
    places = {}
    aliases = []
    for item in document["places"]:
        if not isinstance(item, dict) or any(not isinstance(item.get(field), str)
                                             or not item[field].strip()
                                             for field in ("id", "name", "type")):
            raise ValueError("each place needs a non-empty id, name and type")
        place_id = item["id"]
        if place_id in places or place_id == UNKNOWN:
            raise ValueError(f"duplicate or reserved place ID: {place_id}")
        coordinates = item.get("coordinates") or {}
        if not isinstance(coordinates, dict):
            raise ValueError(f"coordinates must be a mapping for {place_id}")
        lat, lon = coordinates.get("latitude"), coordinates.get("longitude")
        radius = coordinates.get("radius_m", 200)
        if coordinates and not (
            isinstance(lat, (int, float)) and -90 <= lat <= 90
            and isinstance(lon, (int, float)) and -180 <= lon <= 180
            and isinstance(radius, (int, float)) and 0 < radius <= 5000
        ):
            raise ValueError(f"invalid coordinates for {place_id}")
        places[place_id] = (item["name"], "trek" if item["type"] in MAIN_TYPES else item["type"], item.get("parent"), lat, lon, radius)
        variants = item.get("aliases", [])
        if not isinstance(variants, list) or any(not isinstance(alias, str) for alias in variants):
            raise ValueError(f"aliases must be a list of strings for {place_id}")
        aliases.extend((normalize(alias), place_id) for alias in [item["name"], *variants]
                       if normalize(alias))
    for place_id, fields in places.items():
        seen = {place_id}
        parent = fields[2]
        while parent:
            if parent not in places or parent in seen:
                raise ValueError(f"missing or cyclic parent place for {place_id}")
            seen.add(parent)
            parent = places[parent][2]
    version = key(content.hex())
    replace_places(db, places, aliases, version)
    return version



def find_places(text, aliases):
    normalized = f" {normalize(text)} "
    found = []
    occupied = set()
    for alias, places in aliases:
        for match in re.finditer(f"(?<= ){re.escape(alias)}(?= )", normalized):
            positions = set(range(match.start(), match.end()))
            if positions.isdisjoint(occupied):
                found.extend(places)
                occupied.update(positions)
    return sorted(set(found))



def distance_m(lat_a, lon_a, lat_b, lon_b):
    lat_a, lon_a, lat_b, lon_b = map(math.radians, (lat_a, lon_a, lat_b, lon_b))
    value = math.sin((lat_b - lat_a) / 2) ** 2
    value += math.cos(lat_a) * math.cos(lat_b) * math.sin((lon_b - lon_a) / 2) ** 2
    return 12742000 * math.asin(min(1, math.sqrt(value)))



def trek_for(place, places):
    while place in places:
        entry = places[place]
        if entry["type"] == "trek":
            return place
        place = entry["parent_place"]
    return None

