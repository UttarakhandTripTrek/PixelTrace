"""Convert stage progress callbacks into dashboard counters."""


def counters(stages, discovered):
    scan = stages["scan"].get("report", {})
    grouping = stages["group"].get("report", {})
    totals = {
        "scan": scan.get("files_selected", discovered),
        "group": grouping.get("files", sum(scan["decoded_formats"].values()) if "decoded_formats" in scan else None),
        "evidence": grouping.get("ready_groups", grouping.get("groups")),
        "label": grouping.get("ready_groups", grouping.get("groups")),
        "describe": grouping.get("ready_groups"),
        "seo": grouping.get("ready_groups", grouping.get("files")),
    }
    for name, stage in stages.items():
        total = stage.get("total", totals[name])
        if stage["state"] == "completed":
            done, running = total, 0
        else:
            running = int(stage["state"] == "running" and bool(stage.get("item")))
            done = max(0, stage.get("done", 0) - running)
        waiting = max(0, total - done - running) if total is not None else None
        stage["counts"] = {"done": done, "running": running, "waiting": waiting}
