"""Filter and paginate the review gallery before sending cards to the browser."""

from ..storage.content import review_content
from .photo_search import matches_photo, query_terms
from .review import queue

FILTERS = ("trek", "category", "grouping", "light", "time_of_day", "season", "tag", "seo_tag")
LABELS = {
    "suggested": "Suggested", "conflict": "Conflicting clues", "unsure": "Possible copy", "unknown": "Unknown",
    "confirmed": "Confirmed group", "possible": "Possible copy", "single": "Single photo",
    "approve": "Approved", "correct": "Corrected", "reject": "Rejected", "skip": "Skipped",
    "held": "Waiting for a main photo",
}


def facet_label(key, value, place_names):
    if key == "trek":
        return place_names.get(value, "Unknown place")
    if key in ("tag", "seo_tag"):
        return value
    return LABELS.get(value, value.replace("_", " ").capitalize())


def review_facets(group):
    labels = group["decision"] or group["suggestion"] or {}
    conditions = group["conditions"]
    grouping = ["confirmed"] if len(group["members"]) > 1 else []
    if group["unsure_matches"]:
        grouping.append("possible")
    return {
        "trek": [labels.get("trek") or "unknown"],
        "category": [group["decision"]["action"] if group["decision"] else
                     group["category"] if group["grouping_ready"] else "held"],
        "grouping": grouping or ["single"],
        **{key: [conditions.get(key) or "unknown"] for key in ("light", "time_of_day", "season")},
        "tag": group["tags"],
        "seo_tag": group["seo_tags"],
    }


def filtered_review(db, params, limit, checks, *, approved_only=False):
    view = params["view"][0]
    search_all = view == "search"
    reviewed = view in ("reviewed", "rejected", "search")
    data = queue(db, limit, include_reviewed=reviewed, checks=None if search_all else checks,
                 all_items=True, include_held=search_all,
                 approved_only=approved_only and not search_all)
    groups = data["reviewed" if reviewed else "pending"]
    if search_all:
        groups = [*data["pending"], *data["reviewed"]]
    if view == "rejected":
        groups = [group for group in groups if group["decision"]["action"] == "reject"]
    filters = {key: params[key][0].casefold() for key in FILTERS if key in params}
    search = query_terms(params.get("q", [""])[0], data["places"])
    place_names = {place["id"]: place["name"] for place in data["places"]}
    content = review_content(db)
    group_by = params.get("group_by", [""])[0]
    facets = {key: set() for key in FILTERS}
    matches = []
    for group in groups:
        photo_content = content.get(group["id"], [])
        group["seo_tags"] = sorted({tag for _, seo, _ in photo_content for tag in seo.get("tags") or []})
        tags = review_facets(group)
        for key, values in tags.items():
            facets[key].update(values)
        if any(value not in {tag.casefold() for tag in tags[key]} for key, value in filters.items()):
            continue
        if search:
            facet_terms = (term for key, values in tags.items() for value in values
                           for term in (value, facet_label(key, value, place_names)))
            if not matches_photo(search, group, photo_content, place_names, facet_terms):
                continue
        group["facets"] = tags
        matches.append(group)
    if group_by in ("trek", "category"):
        matches.sort(key=lambda group: group["facets"][group_by][0])
    offset = max(0, int(params.get("offset", ["0"])[0]))
    return {"groups": matches[offset:offset + limit], "total": len(matches), "unfiltered": len(groups),
            "facets": {key: sorted(values) for key, values in facets.items()}, "places": data["places"],
            "facet_labels": {key: {value: facet_label(key, value, place_names) for value in values}
                             for key, values in facets.items()}}
