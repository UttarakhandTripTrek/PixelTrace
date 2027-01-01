"""Match review text across recognized places and saved photo content."""

from difflib import get_close_matches

from ..agents.evidence.places import normalize
from ..agents.evidence.rules import FIELDS

QUERY_FILLER = {
    "photo", "photos", "picture", "pictures", "image", "images",
    "show", "find", "me", "please", "all", "the", "a", "an", "of", "in", "with", "from", "and",
}


def query_terms(query, places):
    place_terms = {term for place in places for term in normalize(place["name"]).split() if len(term) >= 6}
    terms = []
    for term in normalize(query).split():
        if term in QUERY_FILLER:
            continue
        if len(term) >= 6 and term not in place_terms:
            terms.append((term, *get_close_matches(term, place_terms, n=1, cutoff=.88)))
        else:
            terms.append((term,))
    return terms


def matches_photo(terms, group, content, place_names, facet_terms=()):
    labels = group["decision"] or group["suggestion"] or {}
    parts = [*group["tags"], *facet_terms, *(member["path"] for member in group["members"])]
    parts.extend(place_names.get(labels.get(field), "") for field in FIELDS)
    for description, seo, scene in content:
        parts.extend((description, *(seo.get(key) or "" for key in ("landmark", "filename", "alt_text", "caption"))))
        parts.extend(seo.get("tags") or [])
        parts.extend(scene.get(key) or "" for key in ("light", "time_of_day", "season"))
    words = set(normalize(" ".join(parts)).split())
    preceding = all(any(term in words for term in alternatives) for alternatives in terms[:-1])
    if not preceding or not terms:
        return preceding
    last = terms[-1]
    return any(term in words or (len(term) >= 3 and any(word.startswith(term) for word in words)) for term in last)
