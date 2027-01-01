"""Turn GPS coordinates into a readable place name with OpenStreetMap's Nominatim service."""

import json
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ...identity import dump
from ...storage.evidence import gps_points, place_name, save_place_name

# The service allows at most one request per second. Only photos with GPS are looked up, and each place once.
PAUSE = 1.1
PER_RUN = 40
PARTS = (("tourism", "natural", "peak", "hamlet", "village", "neighbourhood", "suburb", "town"),
         ("town", "city", "municipality", "county"), ("state_district", "county"), ("state",), ("country",))


def rounded(latitude, longitude):
    """About 100 metres. That is enough for a place name, and the exact spot stays on this computer."""
    return f"{latitude:.3f},{longitude:.3f}"


def ask(url, point):
    latitude, longitude = point.split(",")
    query = urlencode({"lat": latitude, "lon": longitude, "format": "jsonv2", "zoom": 14, "accept-language": "en"})
    request = Request(f"{url}?{query}", headers={"User-Agent": "PixelTrace/1.0 (local photo review tool)"})
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def short_name(address):
    names = []
    for choices in PARTS:
        name = next((address[choice] for choice in choices if address.get(choice)), None)
        if name and name not in names:
            names.append(name)
    return ", ".join(names)


def look_up_places(db, settings, ask=ask, pause=time.sleep):
    points = {rounded(*row) for row in gps_points(db)}
    report = {"photos_with_gps": len(gps_points(db)), "places": 0}
    missing = []
    for point in sorted(points):
        if place_name(db, point) is None:
            missing.append(point)
        else:
            report["places"] += 1
    if not settings or not settings["enabled"]:
        return report
    for index, point in enumerate(missing[:PER_RUN]):
        if index:
            pause(PAUSE)
        try:
            answer = ask(settings["url"], point)
        except (OSError, ValueError):
            report["unavailable"] = "The place service did not answer. PixelTrace tries again on the next scan."
            break
        address = answer.get("address") or {}
        save_place_name(db, point, short_name(address), dump(address))
        report["places"] += 1
    return report
