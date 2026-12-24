"""Plan per-entry regression work from an ordered, reviewed evidence ledger."""
import argparse
from collections import Counter
from copy import deepcopy
from graphlib import TopologicalSorter
import hashlib
import json
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def labels(values):
    return (isinstance(values, list) and values and all(map(text, values))
            and len(values) == len(set(values)))


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def case_targets(case):
    """An explicit empty list denotes an open market query, never a fake series ID."""
    if "targets" in case:
        require("series" not in case and "target_trims" not in case, "ambiguous series scope")
        targets = case["targets"]
        require(isinstance(targets, list), "invalid targets")
    else:
        targets = [case]
    seen = set()
    for target in targets:
        require(isinstance(target, dict), "invalid series target")
        series = target.get("series")
        require(text(series) or (type(series) is int and series > 0), "missing series")
        require(str(series) not in seen, "duplicate series target")
        seen.add(str(series))
        if "target_trims" in target:
            require(labels(target["target_trims"]), "invalid target trims")
    return targets


def case_scope(case, vehicles=None):
    """Bind exact models and the effective user constraints, excluding volatile check dates."""
    fields = ("brand", "model", "year_model", "power", "region")

    def target_scope(target):
        series = str(target["series"])
        result = {"series": series, "trims": sorted(target.get("target_trims", []))}
        vehicle = (vehicles or {}).get(series, {})
        if "trims" in vehicle:
            require(all(t in vehicle["trims"] for t in result["trims"]), f"unknown trim for series {series}")
        result["vehicle"] = {k: vehicle[k] for k in fields if k in vehicle}
        # A question may concern only one of several powertrains in the series.
        result.update({k: target[k] for k in fields if k in target})
        return result

    targets = [target_scope(t) for t in case_targets(case)]
    if "targets" in case:
        scope = {"targets": sorted(targets, key=lambda t: t["series"])}
        scope.update({k: case[k] for k in fields if k in case})
    else:
        scope = targets[0]
    if "context" in case:
        require(isinstance(case["context"], dict), "context must be an object")
        scope["context"] = case["context"]
    return deepcopy(scope)


def ordered_cases(cases):
    """Parents precede children in the plan even if the source list is reordered."""
    by_id = {}
    graph = {}
    for case in cases:
        key = case["id"]
        require(text(key) and key not in by_id, "invalid or duplicate case")
        by_id[key] = case
        graph[key] = []
        if "parent_case" in case:
            require(text(case["parent_case"]), "missing parent case")
            graph[key].append(case["parent_case"])
    for key, parents in graph.items():
        require(all(p in by_id for p in parents), f"unknown parent case for {key}")
    for key in TopologicalSorter(graph).static_order():
        yield by_id[key]


def plan(data):
    entries, inputs = data["entries"], data["inputs"]
    require(isinstance(entries, dict) and entries and all(map(text, entries)), "invalid entries")
    require(isinstance(inputs, dict), "invalid inputs")
    require(isinstance(data["cases"], list) and data["cases"], "empty cases")
    cells = {}
    for case in ordered_cases(data["cases"]):
        key, deps = case["id"], case["depends"]
        require(text(case["question"]) and labels(case["checks"]) and labels(deps), key)
        priority = case.get("priority", 100)
        require(type(priority) is int and priority >= 0, "invalid priority")
        facts = {name: inputs[name] for name in deps}
        require(all(v is None or text(v) for v in facts.values()), "bad dependency")
        absent = [name for name, value in facts.items() if value is None]
        scoped = data.get("require_case_scope") or "targets" in case or "context" in case
        scope = case_scope(case, data.get("vehicles")) if scoped else None
        for entry, revision in entries.items():
            require(text(revision), "missing entry revision")
            payload = [key, case["question"], case["checks"], entry, revision, facts]
            cell = dict(case=key, entry=entry, priority=priority, missing=absent,
                        question=case["question"], status="untested")
            if scope is not None:
                cell["scope"] = scope
                payload.append(scope)
            if "parent_case" in case:
                parent = cells[case["parent_case"], entry]
                cell["parent_case"] = parent["case"]
                cell["replay"] = [*parent.get("replay", []), parent["case"]]
                cell["missing"] = list(dict.fromkeys(parent["missing"] + absent))
                payload.append(parent["fingerprint"])
            cell["fingerprint"] = digest(payload)
            cells[key, entry] = cell

    # Keep the last outcome and the first attempt on that same build and input.
    # Check chronological links here, then check the latest dialogue below.
    seen, attempts = {}, {}
    for run in data.get("runs", []):
        cell = cells[run["case"], run["entry"]]
        require(text(run["id"]) and run["id"] not in seen, "reused observation id")
        require(text(run["build"]) and text(run["evidence"]), "missing build or evidence")
        status = run["outcome"]
        require(status in ("passed", "failed", "partial", "blocked"), "bad outcome")
        require(text(run["fingerprint"]), "missing fingerprint")
        if cell["fingerprint"] != run["fingerprint"] or (
                "scope" in cell and cell["scope"] != run.get("tested_scope")):
            status = "retest"
        if "parent_case" in cell:
            parent = seen.get(run.get("parent_run"))
            if parent != (cell["parent_case"], run["entry"], run["build"]):
                status = "retest"
        if status == "passed":
            seen[run["id"]] = (run["case"], run["entry"], run["build"])
        else:
            seen[run["id"]] = None
        group = (run["case"], run["entry"], run["build"], run["fingerprint"], digest(run.get("tested_scope")))
        outcomes = attempts.setdefault(group, [])
        outcomes.append(run["outcome"])
        cell["attempts"] = len(outcomes)
        cell["first_outcome"] = outcomes[0]
        cell["same_build_conflict"] = "passed" in outcomes and bool({"failed", "partial"}.intersection(outcomes))
        cell.update(status=status, last=run)

    order = ["failed", "partial", "blocked", "retest", "untested", "passed"]
    prior = Counter()
    # Cells were inserted in topological order. Replaying only the first turn
    # must not leave passing descendants attached to a previous conversation.
    for cell in cells.values():
        if "last" in cell and "parent_case" in cell:
            parent = cells[cell["parent_case"], cell["entry"]]
            if (parent["status"] != "passed"
                    or cell["last"].get("parent_run") != parent["last"]["id"]):
                cell["status"] = "retest"
        # A later pass is evidence, not resolution of contradictory answers on
        # the same build and inputs. A new build or fingerprint starts its own group.
        if cell["status"] == "passed" and cell.get("same_build_conflict"):
            cell["status"] = "retest"
        if cell["missing"]:
            cell["status"] = "blocked"
        if cell["status"] in ("blocked", "retest") and "last" in cell:
            cell["prior_outcome"] = cell["last"]["outcome"]
            prior[cell["prior_outcome"]] += 1

    def priority_key(cell):
        # A stale failure is still urgent. It is not evidence for the new build.
        urgent = cell.get("prior_outcome")
        level = urgent if urgent in ("failed", "partial") else cell["status"]
        return order.index(level), cell["priority"]

    rows = sorted(cells.values(), key=priority_key)
    counts = Counter(row["status"] for row in rows)
    return {"scope": "reviewed ledger only", "total": len(rows), "counts": dict(counts),
            "prior_outcomes": dict(prior),
            "same_build_conflicts": sum(bool(c.get("same_build_conflict")) for c in rows),
            "scored": sum(counts[s] for s in ("passed", "partial", "failed")),
            "queue": [r for r in rows if r["status"] != "passed"],
            "passed": [r for r in rows if r["status"] == "passed"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--require-pass", action="store_true")
    args = parser.parse_args()
    try:
        result = plan(json.loads(args.ledger.read_text(encoding="utf-8-sig")))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.require_pass and result["queue"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
