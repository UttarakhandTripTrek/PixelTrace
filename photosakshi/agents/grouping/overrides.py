"""Apply reviewer choices after automated grouping."""

from collections import defaultdict


def apply_overrides(groups, files, choices):
    valid = {
        row["path"]: row for row in choices
        if row["path"] in files and row["keeper"] in files
        and row["sha256"] == files[row["path"]]["sha256"]
        and row["keeper_sha256"] == files[row["keeper"]]["sha256"]
    }
    # A saved membership requires a current keeper in the same saved group.
    keepers = {path for path, choice in valid.items() if choice["keeper"] == path}
    valid = {path: choice for path, choice in valid.items() if choice["keeper"] in keepers}
    if not valid:
        return groups

    resolved = defaultdict(list)
    for original, members in groups.items():
        unassigned = [member for member in members if member[0] not in valid]
        targets = {valid[path]["keeper"] for path, *_ in members
                   if path in valid and valid[path]["kind"] != "separate"}
        if unassigned:
            keeper = next(iter(targets)) if len(targets) == 1 else unassigned[0][0]
            for path, relation, method, score in unassigned:
                if path == keeper:
                    record = (path, "original", "canonical", 1.0)
                elif keeper == original and relation != "original":
                    record = (path, relation, method, score)
                else:
                    record = (path, "duplicate", "reviewed_group", score)
                resolved[keeper].append(record)
        for path, relation, method, score in members:
            if path in valid:
                keeper = valid[path]["keeper"]
                if keeper == original:
                    resolved[keeper].append((path, relation, method, score))
                else:
                    relation = "original" if path == keeper else "duplicate"
                    resolved[keeper].append((path, relation, "manual_review", 1.0))
    return resolved


def preserve_separations(groups, separated):
    """Keep saved pairs apart even when a third photo supplied a grouping link."""
    if not separated:
        return groups
    result = {}
    for original, members in groups.items():
        retained = []
        retained_paths = set()
        for member in sorted(members, key=lambda item: item[0] != original):
            path = member[0]
            if retained_paths.intersection(separated.get(path, ())):
                result[path] = [(path, "original", "canonical", 1.0)]
            else:
                retained.append(member)
                retained_paths.add(path)
        result[original] = retained
    return result
