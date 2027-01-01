"""Bounded tool execution and evidence validation for the labelling agent."""

from collections import defaultdict
from urllib.error import URLError

from ...identity import dump, key
from ...storage.evidence import aliases_by_length
from ...storage.labelling import alias_place_ids, page_context
from ..evidence.places import find_places, normalize, trek_for
from ..evidence.rules import FIELDS
from ..evidence.worker import INSTRUCTION_TEXT
from .prompts import AGENT_PROMPT, TOOLS, TOOL_SCHEMA
from .tools import scene, similar_verified


def validated_submission(args, clues, places, rules):
    if set(args) != {*FIELDS, "evidence_ids"}:
        raise ValueError("submission fields do not match schema")
    ids = args["evidence_ids"]
    allowed = {clue["id"]: clue for clue in clues}
    if not isinstance(ids, list) or len(ids) > 25 or any(
        not isinstance(item, str) or item not in allowed for item in ids
    ):
        raise ValueError("invalid evidence IDs")
    args = dict(args)
    named = places.get(args["subject"]) if isinstance(args["subject"], str) else None
    if named and named["type"] == "trek":
        # Small models often name the trek as the subject.
        args["trek"], args["subject"] = args["trek"] or named["id"], None
    output, unsupported = {}, []
    for field in FIELDS:
        place = args[field]
        if place is not None and (not isinstance(place, str) or place not in places):
            raise ValueError("unknown place ID")
        if place is not None:
            supporting = []
            # A small model can name the right place and forget to cite the clue that proves it.
            for clue in allowed.values():
                if not clue["strength"]:
                    continue
                source, matched = clue["source"], clue["place_id"]
                if field == "camera_location" and source != "exif_gps":
                    continue
                if field == "trek" and source == "scene_description":
                    continue
                if source == "similar_verified" and clue.get("field") not in (None, field):
                    continue
                if matched == place or (field == "trek" and trek_for(matched, places) == place):
                    supporting.append(clue)
            supporting = [clue for clue in supporting if clue["id"] in ids] or supporting
            support = any(clue["source"] != "similar_verified" for clue in supporting)
            support = support or len({clue["origin_id"] for clue in supporting}) >= 2
            if not support or ((field == "trek") != (places[place]["type"] == "trek")):
                unsupported.append(field)
                place = None
            else:
                ids = [*ids, *(clue["id"] for clue in supporting if clue["id"] not in ids)]
        output[field] = rules[field] or place
    if unsupported and not any(output[field] for field in FIELDS):
        raise ValueError(f"unsupported {', '.join(unsupported)}")
    output["evidence_ids"] = sorted(set(rules["evidence_ids"]) | set(ids))
    output["reason"] = "agent" if any(output[field] for field in FIELDS) else "agent_unknown"
    return output


def visual_clue(group, run_id, source, text, place, origin, field):
    return {
        "id": "e_" + key(group["id"], run_id, source, text, place, origin, field),
        "group_id": group["id"], "version": group["evidence_version"],
        "path": group["original_file"], "source": source, "raw_text": text,
        "place_id": place, "strength": 1, "origin_id": origin, "field": field,
    }


def run_agent(db, group, client, model, vision_model, places, clues, rules, dino, run_id,
              verified_set=None, on_tool=None):
    trace = []
    visual = {}
    aliases = {}

    def display_clue(clue):
        evidence_id = clue["id"]
        alias = aliases.setdefault(evidence_id, f"E{len(aliases) + 1}")
        display = {field: clue[field] for field in ("source", "place_id", "strength")}
        return {**display, "id": alias, "raw_text": clue["raw_text"][:400]}

    messages = [
        {"role": "system", "content": AGENT_PROMPT},
        {"role": "user", "content": "Review the evidence available through your tools."},
    ]
    remaining = 6
    invalid = 0
    while remaining and invalid < 2:
        offered = TOOL_SCHEMA if remaining > 1 else [TOOL_SCHEMA[-1]]
        finalize = getattr(client, "finish", None)
        if remaining == 1 and finalize:
            try:
                message = finalize(model, messages, places, list(aliases.values()))
            except (ValueError, KeyError, TypeError) as exc:
                trace.append({"tool": "submit", "error": f"invalid structured response: {exc}"})
                break
        else:
            message = client.chat(model, messages, tools=offered)
        calls = message.get("tool_calls", [])[:remaining]
        if remaining > 1 and len(calls) == remaining and not any(
            call.get("function", {}).get("name") == "submit" for call in calls
        ):
            calls = calls[:-1]
        if calls:
            message = {**message, "tool_calls": calls}
        messages.append(message)
        if not calls:
            invalid += 1
            remaining -= 1
            trace.append({"error": "missing tool call"})
            messages.append({"role": "user", "content": "Call an available tool or submit."})
            continue
        for call in calls:
            remaining -= 1
            function = call.get("function", {})
            name, args = function.get("name"), function.get("arguments")
            if on_tool and name in TOOLS:
                on_tool(name)
            try:
                if name in TOOLS and not TOOLS[name][1] and isinstance(args, dict):
                    args = {}
                if (name not in TOOLS or (remaining == 0 and name != "submit")
                        or not isinstance(args, dict) or set(args) != set(TOOLS[name][1])):
                    raise ValueError("invalid tool or arguments")
                if name == "submit":
                    if isinstance(args.get("evidence_ids"), list):
                        by_alias = {value: evidence_id for evidence_id, value in aliases.items()}
                        args = {**args, "evidence_ids": [
                            by_alias.get(item, item) if isinstance(item, str) else item
                            for item in args["evidence_ids"]
                        ]}
                    output = validated_submission(args, [*clues, *visual.values()], places, rules)
                    trace.append({"tool": "submit", "result": output})
                    return output, trace, [visual[eid] for eid in output["evidence_ids"] if eid in visual]
                if name == "get_evidence":
                    result = [display_clue(clue) for clue in [*clues[:18], *visual.values()]]
                elif name == "get_post_context":
                    result = page_context(db, group["id"])
                elif name == "lookup_place":
                    query = args["query"]
                    if not isinstance(query, str) or not query.strip():
                        raise ValueError("expected a place query")
                    result = [entry for entry in places.values()
                              if query.casefold() in (entry["name"].casefold(), entry["id"].casefold())]
                    if not result:
                        result = [places[place] for place in alias_place_ids(db, normalize(query))]
                elif name == "describe_scene":
                    result = scene(db, group, client, vision_model)
                    text = result["visible_content"]
                    place_aliases = defaultdict(list)
                    for alias, place in aliases_by_length(db):
                        place_aliases[alias].append(place)
                    observed = ([] if INSTRUCTION_TEXT.search(normalize(text))
                                else find_places(text, place_aliases.items()))
                    evidence = [visual_clue(group, run_id, "scene_description", text, place,
                                            run_id, "subject") for place in observed]
                    visual.update((clue["id"], clue) for clue in evidence)
                    result["evidence"] = [display_clue(clue) for clue in evidence]
                else:
                    result = similar_verified(db, group, dino, verified_set)
                    for reference in result:
                        evidence = []
                        for field in ("trek", "subject"):
                            place = reference[field]
                            if place not in places:
                                continue
                            text = (f"Verified reference {reference['reference_group']} "
                                    f"({reference['score']:.3f} visual similarity): {places[place]['name']}")
                            clue = visual_clue(group, run_id, "similar_verified", text, place,
                                               key(reference.get("reference_trip") or reference["reference_group"],
                                                   reference["decision_id"]), field)
                            evidence.append(clue)
                            visual[clue["id"]] = clue
                        reference["evidence"] = [display_clue(clue) for clue in evidence]
                trace.append({"tool": name, "result": result})
            except (ValueError, TypeError, KeyError, URLError, TimeoutError) as exc:
                invalid += 1
                result = {"error": str(exc)}
                trace.append({"tool": str(name), "result": result})
            messages.append({"role": "tool", "tool_name": str(name), "content": dump(result)})
            if invalid >= 2:
                break
    return {**rules, "reason": "agent_budget_exhausted"}, trace, []
