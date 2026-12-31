from base64 import b64encode
from collections import Counter
import csv
import hashlib
from io import StringIO
import json
import math
from statistics import median

from ..agents.labelling.worker import Ollama, original_row
from ..identity import key
from ..storage.catalog import active_groups, media_root, require_grouped
from ..storage.reports import active_paths, latest_model_suggestion, save_evaluation, stage_runs
from ..agents.evidence.rules import FIELDS, RULES_VERSION, infer_rules
from ..storage.evidence import get_clues, place_map
from .exporting import output_path
from ..agents.grouping.vision import image_bytes, load_photo

PIXEL_PROMPT = (
    "Identify the trek from the image alone. Use only the provided trek IDs. "
    "Return up to three distinct guesses in rank order with confidences between 0 and 1. "
    "Return an empty list if unknown or outside the list."
)
PIXEL_SCHEMA = {
    "type": "object", "properties": {"guesses": {"type": "array", "maxItems": 3,
        "items": {"type": "object", "properties": {"trek": {"type": "string"},
                  "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
                  "required": ["trek", "confidence"]}}},
    "required": ["guesses"],
}


def interval(success, n):
    if not n:
        return None
    p = success / n
    z = 1.95996398454
    denominator = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return [max(0, center - margin), min(1, center + margin)]


def fraction(count, total):
    return {"count": count, "total": total, "rate": count / total if total else None,
            "interval_95": interval(count, total)}


def evaluate_pairs(db, cases):
    paths = active_paths(db)
    counts = Counter()
    failures = []
    for case in cases:
        left, right = case["left"], case["right"]
        expected = case["same_photo"]
        if not isinstance(expected, bool):
            raise ValueError("same_photo must be boolean")
        if left not in paths or right not in paths:
            counts["missing"] += 1
            continue
        merged = paths[left] == paths[right]
        counts["predicted_merges"] += merged
        counts["true_pairs"] += expected
        counts["scored"] += 1
        if merged != expected:
            reason = "wrong_merge" if merged else "missed_copy"
            counts[reason] += 1
            failures.append({"left": left, "right": right, "error": reason})
    false_merges = fraction(counts["wrong_merge"], counts["predicted_merges"])
    return {"scored": counts["scored"], "missing": counts["missing"], "wrong_merges": false_merges,
            "missed_copies": fraction(counts["missed_copy"], counts["true_pairs"]), "errors": failures,
            "gate": counts["missing"] == 0 and false_merges["rate"] is not None and false_merges["rate"] <= .01}


def label_summary(verdicts):
    counts = Counter(verdicts)
    answered = counts["correct"] + counts["wrong"]
    scored = answered + counts["unknown"]
    return {
        "scored": scored, "missing": counts["missing"],
        "correct": counts["correct"], "wrong": counts["wrong"], "unknown": counts["unknown"],
        "precision": fraction(counts["correct"], answered),
        "coverage": fraction(answered, scored), "unknown_rate": fraction(counts["unknown"], scored),
    }


def label_verdict(output, truth):
    expected = {field: (None if value == "unknown" else value) for field, value in truth.items()}
    predicted = {field: output[field] for field in expected}
    if not any(predicted.values()):
        return "unknown"
    if any(predicted[field] and predicted[field] != expected[field] for field in expected):
        return "wrong"
    return "correct"


def evaluate_labels(db, cases):
    places = place_map(db)
    groups = {row["id"]: row for row in active_groups(db, None)}
    results = {method: [] for method in ("filename", "rules", "rules_agent")}
    errors = []
    versions = set()
    for case in cases:
        group = groups.get(case["group_id"])
        expected = case["labels"]
        if not isinstance(expected, dict) or not expected or not set(expected).issubset(FIELDS):
            raise ValueError("labels must name one or more supported label fields")
        if any(place not in places and place not in (None, "unknown") for place in expected.values()):
            raise ValueError("evaluation contains a label outside the configured place list")
        if not group or not group["evidence_version"]:
            for values in results.values():
                values.append("missing")
            continue
        clues = get_clues(db, group)
        predictions = {
            "filename": infer_rules(clues, places, filename_only=True),
            "rules": infer_rules(clues, places),
            "rules_agent": latest_model_suggestion(db, group),
        }
        agent = predictions["rules_agent"]
        if agent:
            versions.add((agent["model_version"], agent["prompt_version"]))
        for method, prediction in predictions.items():
            verdict = "missing" if prediction is None else label_verdict(prediction, expected)
            results[method].append(verdict)
            if verdict == "wrong":
                errors.append({"group_id": group["id"], "method": method, "expected": expected,
                               "predicted": {field: prediction[field] for field in expected}})
    baselines = {method: label_summary(values) for method, values in results.items()}
    rules = baselines["rules"]
    agent = baselines["rules_agent"]
    rule_precision = rules["precision"]["rate"]
    agent_precision = agent["precision"]["rate"]
    return {
        "baselines": baselines, "errors": errors, "agent_versions": sorted(versions),
        "rules_gate": not rules["missing"] and rule_precision is not None and rule_precision >= .95,
        "agent_gate": (len(versions) == 1 and not agent["missing"]
                       and agent_precision is not None and rule_precision is not None
                       and agent_precision >= max(.95, rule_precision)
                       and agent["coverage"]["rate"] > rules["coverage"]["rate"]),
    }


def pixel_scores(rows):
    counts = Counter()
    for row in rows:
        expected, guesses = row["expected"], row["guesses"]
        counts["scored"] += 1
        counts["unknown"] += not guesses
        counts["top_1"] += bool(guesses and guesses[0] == expected)
        counts["top_3"] += expected in guesses
        counts["wrong"] += bool(guesses and guesses[0] != expected)
        counts["correct_abstention"] += not guesses and expected is None
    total = counts["scored"]
    return {field: fraction(counts[field], total) for field in
            ("top_1", "top_3", "wrong", "unknown", "correct_abstention")}


def evaluate_pixels(db, cases, model, client=None):
    client = client or Ollama()
    groups = {row["id"]: row for row in active_groups(db, None)}
    treks = sorted(place for place, row in place_map(db).items() if row["type"] == "trek")
    if not treks:
        raise ValueError("load trek places with evidence before running the pixel benchmark")
    if model.endswith(("-cloud", ":cloud")) or model not in (installed := client.models()):
        raise ValueError(f"install the requested local vision model before running E3: {model}")
    report = []
    missing = 0
    root = media_root(db)
    prompt = PIXEL_PROMPT + "\nAllowed trek IDs: " + ", ".join(treks)
    for case in cases:
        group = groups.get(case["group_id"])
        if not group:
            missing += 1
            continue
        expected = case["trek"]
        if expected == "none":
            expected = None
        if expected is not None and expected not in treks:
            raise ValueError("pixel benchmark label is outside the allowed trek list")
        with load_photo(root, original_row(db, group)) as image:
            image.thumbnail((1024, 1024))
            encoded = b64encode(image_bytes(image)).decode()
        response = client.chat(model, [{"role": "user", "content": prompt, "images": [encoded]}],
                               format_schema=PIXEL_SCHEMA)
        guesses = json.loads(response["content"])["guesses"]
        if not isinstance(guesses, list) or len(guesses) > 3:
            raise ValueError("pixel model returned invalid guesses")
        guessed_ids = [guess["trek"] for guess in guesses]
        if len(set(guessed_ids)) != len(guessed_ids) or any(guess not in treks for guess in guessed_ids):
            raise ValueError("pixel model returned duplicate or unknown trek IDs")
        if any(not isinstance(guess["confidence"], (int, float)) or not 0 <= guess["confidence"] <= 1
               for guess in guesses):
            raise ValueError("pixel model returned invalid confidence")
        report.append({"group_id": group["id"], "expected": expected, "guesses": guessed_ids,
                       "exposure": case.get("exposure", "unknown"),
                       "confidence": [guess["confidence"] for guess in guesses]})
    return {
        "model_version": f"{model}@{installed[model]}", "prompt_version": key(prompt, PIXEL_SCHEMA),
        "missing": missing, "scores": pixel_scores(report),
        "by_exposure": {kind: pixel_scores([row for row in report if row["exposure"] == kind])
                        for kind in sorted({row["exposure"] for row in report})},
        "cases": report,
    }


def evaluate_captions(cases):
    errors = []
    for case in cases:
        claims = case["claims"]
        if not isinstance(claims, list) or not claims or any(
            not isinstance(claim.get("supported"), bool) for claim in claims
        ):
            raise ValueError("caption cases need owner-adjudicated claims")
        if any(not claim["supported"] for claim in claims):
            errors.append(case["id"])
    result = fraction(len(errors), len(cases))
    return {"unsupported_captions": result, "errors": errors,
            "gate": result["rate"] is not None and result["rate"] <= .02}


def evaluate_system(db, cases):
    measurements = []
    for case in cases:
        seconds, count = case["review_seconds"], case["reviewed_photos"]
        if not isinstance(seconds, (int, float)) or seconds < 0 or not isinstance(count, int) or count < 1:
            raise ValueError("system cases need elapsed review seconds and reviewed photo counts")
        if not isinstance(case["resumed_after_kill"], bool) or not isinstance(case["source_checksums_match"], bool):
            raise ValueError("system cases need recorded recovery and archive safety results")
        measurements.append(seconds * 100 / (60 * count))
    review_time = median(measurements) if measurements else None
    resumed = bool(cases) and all(case["resumed_after_kill"] for case in cases)
    unchanged = bool(cases) and all(case["source_checksums_match"] for case in cases)
    return {
        "median_review_minutes_per_100": review_time,
        "resumed_after_kill": resumed, "source_checksums_match": unchanged,
        "step_runs": stage_runs(db),
        "gate": review_time is not None and review_time < 15 and resumed and unchanged,
    }


def read_eval_set(raw, suffix, suite):
    if suffix != ".csv":
        return json.loads(raw)
    if suite not in ("e1", "e2", "e3"):
        raise ValueError("use a JSON manifest for E4 and E5")
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    metadata_fields = ("suite", "version", "owner_verified")
    cases = []
    metadata = None
    for row in reader:
        values = tuple(row.get(field) for field in metadata_fields)
        if metadata is None:
            metadata = values
        if values != metadata or not values[1] or values[2] not in ("true", "false"):
            raise ValueError("CSV rows must use the same suite, version and owner_verified values")
        if suite == "e1":
            if row.get("same_photo") not in ("true", "false"):
                raise ValueError("same_photo must be true or false")
            cases.append({"left": row["left"], "right": row["right"],
                          "same_photo": row["same_photo"] == "true"})
        elif suite == "e2":
            cases.append({"group_id": row["group_id"],
                          "labels": {field: row[field] for field in FIELDS if row.get(field)}})
        else:
            cases.append({"group_id": row["group_id"], "trek": row["trek"],
                          "exposure": row.get("exposure") or "unknown", "trip_id": row.get("trip_id") or None})
    if metadata is None:
        raise ValueError("evaluation CSV is empty")
    return {"suite": metadata[0], "version": metadata[1],
            "owner_verified": metadata[2] == "true", "cases": cases}


def evaluate(db, suite, dataset=None, limit=None, model="qwen3-vl:4b-instruct", output=None):
    report = {"suite": suite, "status": "not_measured", "set_version": None, "set_sha256": None,
              "model_version": "none", "prompt_version": RULES_VERSION,
              "reason": "owner-verified evaluation set required"}
    destination = output_path(db, output) if output else None
    if dataset:
        if suite in ("e1", "e2", "e3"):
            require_grouped(db)
        raw = dataset.read_bytes()
        manifest = read_eval_set(raw, dataset.suffix.lower(), suite)
        if (manifest.get("suite") != suite or not manifest.get("version")
                or manifest.get("owner_verified") is not True or not isinstance(manifest.get("cases"), list)
                or not manifest["cases"]):
            raise ValueError("expected a nonempty owner-verified manifest with suite, version and cases")
        cases = manifest["cases"]
        if suite == "e3":
            test_trips = {case.get("trip_id") for case in cases} - {None}
            if test_trips.intersection(manifest.get("reference_trip_ids", [])):
                raise ValueError("pixel test trips overlap reference trips")
        selected = cases[:limit]
        runners = {"e1": lambda: evaluate_pairs(db, selected),
                   "e2": lambda: evaluate_labels(db, selected),
                   "e3": lambda: evaluate_pixels(db, selected, model),
                   "e4": lambda: evaluate_captions(selected),
                   "e5": lambda: evaluate_system(db, selected)}
        report = {"suite": suite, "status": "measured", "set_version": manifest["version"],
                  "set_sha256": hashlib.sha256(raw).hexdigest(), "cases": len(selected),
                  "limited": len(selected) < len(cases), "model_version": "none",
                  "prompt_version": RULES_VERSION, **runners[suite]()}
        if report["limited"]:
            for field in ("gate", "rules_gate", "agent_gate"):
                if field in report:
                    report[field] = None

    save_evaluation(db, suite, report)
    if destination:
        with destination.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
    return report
