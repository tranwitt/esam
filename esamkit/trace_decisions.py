"""
The SE's decisions on suggested traces and suggested test links.

A document states a trace on a requirement's `Traces to:` line. When it does
not, ESAM can suggest one (esamkit/trace_suggestions.py), and an SE confirms
or rejects the suggestion. The decision is kept here, in a file beside the
documents, not in the graph: the graph is rebuilt from the documents, and
every rebuild applies the confirmed decisions again (traceability.extract).

    decisions:
      - requirement: SW-SRS-BRK-010          # the lower requirement (software)
        parent: SYS-SSDD-SUSP-040            # the one it sits under (system)
        decision: confirmed                  # or rejected
        by: anickita
        at: "2026-12-10"
        note: ""
        score: 0.83                          # the suggestion's similarity, for the record

A confirmed trace is a TRACES_TO link like one a document states, marked
`origin: se_decision` with who and when. A rejected one is never suggested
again. A later decision on the same pair replaces the earlier one.

Test links (esamkit/test_suggestions.py) are kept in the same file, marked
`link: verifies`:

      - link: verifies
        test_case: TC-BRK-021                # the test case
        requirement: SW-SRS-BRK-031          # the requirement it verifies
        decision: confirmed
        by: anickita
        at: "2026-12-10"

A confirmed one is a VERIFIES link like one an STD's `Verifies:` line states,
marked `origin: se_decision`. An entry with no `link` is a trace.

A trace can also be linked automatically (esamkit/trace_work.auto_link), for a baseline with more
requirements than an SE can decide one by one. Such a decision is `confirmed` like an SE's, so the link
counts at once, but it says where it came from: `origin: auto`, the `batch` it was made in, its score and
the rule it passed. Its link in the graph is marked `origin: auto`, not `se_decision`. A whole batch can be
taken back at once (`remove_batch`).

A trace decision can be taken back (`remove`): the pair is as if never decided, so
a confirmed link leaves the graph at the next rebuild and a rejected pair can
be suggested again. What was taken back, by whom and when, is kept under
`undone:` in the same file, for the record.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path

import yaml

CONFIRMED, REJECTED = "confirmed", "rejected"
VERIFIES = "verifies"
_HEADER = ("# The SE's decisions on suggested traces and test links (python -m crew.main traces / tests ...).\n"
           "# Written by ESAM; applied every time the graph is built. See esamkit/trace_decisions.py.\n")


# The file is read on every decision and every look at the Cockpit, and a large baseline has tens of
# thousands of decisions: read it with the C parser when PyYAML has one, and once per change of the file.
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_Dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)
_READ: dict[str, tuple] = {}


def _read(path: Path | str | None) -> dict:
    """The file's content. Shared between callers: copy before changing anything in it."""
    if path is None:
        return {}
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return {}
    stamp = (st.st_mtime_ns, st.st_size)
    held = _READ.get(str(path))
    if held and held[0] == stamp:
        return held[1]
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader) or {}
    data = data if isinstance(data, dict) else {}
    _READ[str(path)] = (stamp, data)
    return data


def load(path: Path | str | None) -> list[dict]:
    """Every decision in the file, oldest first. No file: none."""
    data = _read(path)
    out = []
    for d in data.get("decisions") or []:
        if not (isinstance(d, dict) and d.get("requirement") and d.get("decision") in (CONFIRMED, REJECTED)):
            continue
        if d.get("link") == VERIFIES and d.get("test_case"):
            out.append({**d, "test_case": str(d["test_case"]), "requirement": str(d["requirement"])})
        elif not d.get("link") and d.get("parent"):
            out.append({**d, "requirement": str(d["requirement"]), "parent": str(d["parent"])})
    return out


def _is_test_link(d: dict) -> bool:
    return d.get("link") == VERIFIES


def latest(decisions: list[dict]) -> dict[tuple[str, str], dict]:
    """The trace decision that stands for each (requirement, parent) pair: the last one written."""
    return {(d["requirement"], d["parent"]): d for d in decisions if not _is_test_link(d)}


def pairs(decisions: list[dict], decision: str) -> set[tuple[str, str]]:
    return {pair for pair, d in latest(decisions).items() if d["decision"] == decision}


def latest_verifies(decisions: list[dict]) -> dict[tuple[str, str], dict]:
    """The test-link decision that stands for each (test case, requirement) pair."""
    return {(d["test_case"], d["requirement"]): d for d in decisions if _is_test_link(d)}


def verifies_pairs(decisions: list[dict], decision: str) -> set[tuple[str, str]]:
    return {pair for pair, d in latest_verifies(decisions).items() if d["decision"] == decision}


def record(path: Path | str, requirement: str, parent: str, decision: str, by: str,
           note: str = "", score: float | None = None, today: str | None = None, extra: dict | None = None) -> dict:
    """Write a decision, replacing any earlier one on the same pair. Returns it."""
    return record_many(path, [{"requirement": requirement, "parent": parent, "decision": decision, "by": by, "note": note,
                               "score": score, **(extra or {})}], today)[0]


def record_many(path: Path | str, entries: list[dict], today: str | None = None) -> list[dict]:
    """Write several trace decisions in one go (an automatic batch may hold thousands). Each replaces any
    earlier decision on its pair. Returns them as written."""
    written = [_entry(today=today, **e) for e in entries]
    pairs_ = {(e["requirement"], e["parent"]) for e in written}
    kept = [d for d in load(path) if _is_test_link(d) or (d["requirement"], d["parent"]) not in pairs_]
    _write(path, kept + written, undone(path))
    return written


def _entry(requirement: str, parent: str, decision: str, by: str, note: str = "", score: float | None = None,
           today: str | None = None, **extra) -> dict:
    if decision not in (CONFIRMED, REJECTED):
        raise ValueError(f"decision must be {CONFIRMED} or {REJECTED}")
    if requirement == parent:
        raise ValueError("a requirement cannot trace to itself")
    entry = {"requirement": requirement, "parent": parent, "decision": decision, "by": by,
             "at": today or _dt.date.today().isoformat(), "note": note}
    if score is not None:
        entry["score"] = round(float(score), 3)
    return {**entry, **{k: v for k, v in extra.items() if v not in (None, "")}}


def record_verifies(path: Path | str, test_case: str, requirement: str, decision: str, by: str,
                    note: str = "", score: float | None = None, today: str | None = None) -> dict:
    """Write a decision on a suggested test link, replacing any earlier one on the same pair. Returns it."""
    if decision not in (CONFIRMED, REJECTED):
        raise ValueError(f"decision must be {CONFIRMED} or {REJECTED}")
    entry = {"link": VERIFIES, "test_case": test_case, "requirement": requirement, "decision": decision, "by": by,
             "at": today or _dt.date.today().isoformat(), "note": note}
    if score is not None:
        entry["score"] = round(float(score), 3)
    kept = [d for d in load(path) if not _is_test_link(d) or (d["test_case"], d["requirement"]) != (test_case, requirement)]
    _write(path, kept + [entry], undone(path))
    return entry


def undone(path: Path | str | None) -> list[dict]:
    """The decisions that were taken back, oldest first."""
    return [dict(d) for d in _read(path).get("undone") or [] if isinstance(d, dict)]


def remove(path: Path | str, requirement: str, parent: str, by: str = "", today: str | None = None) -> dict | None:
    """Take back the decision on a trace. Returns the decision that stood, or None if there was none."""
    was = latest(load(path)).get((requirement, parent))
    if was is None:
        return None
    kept = [d for d in load(path) if _is_test_link(d) or (d["requirement"], d["parent"]) != (requirement, parent)]
    _write(path, kept, undone(path) + [{**was, "undone_by": by, "undone_at": today or _dt.date.today().isoformat()}])
    return was


def discard(path: Path | str, pairs) -> int:
    """Drop the decisions on these (requirement, parent) pairs without a record: for a confirmation whose link
    could not be made, so that it never stood. Returns how many were dropped."""
    gone = {(str(c), str(p)) for c, p in pairs}
    held = load(path)
    kept = [d for d in held if _is_test_link(d) or (d["requirement"], d["parent"]) not in gone]
    if len(kept) != len(held):
        _write(path, kept, undone(path))
    return len(held) - len(kept)


def remove_batch(path: Path | str, batch: str, by: str = "", today: str | None = None) -> list[dict]:
    """Take back every decision that still stands from a batch (an automatic run, or an SE's decision on many
    at once). A pair decided again since is no longer the batch's and is left alone. Returns the decisions taken back."""
    was = [d for d in load(path) if d.get("batch") == batch]
    if not was:
        return []
    kept = [d for d in load(path) if d.get("batch") != batch]
    stamp = {"undone_by": by, "undone_at": today or _dt.date.today().isoformat()}
    _write(path, kept, undone(path) + [{**d, **stamp} for d in was])
    return was


def _write(path: Path | str, decisions: list[dict], taken_back: list[dict] | tuple = ()) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"decisions": decisions, **({"undone": list(taken_back)} if taken_back else {})}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(_HEADER + yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(path)
    _READ.pop(str(path), None)


def apply(vertices: list, edges: list, decisions: list[dict]) -> list[tuple[str, str]]:
    """Add the confirmed traces of requirements, and the confirmed test links of
    test cases, among `vertices` (traceability.Extracted).

    The parent is added to the requirement's `traces_to`, as if its document
    named it, and listed in `traces_confirmed_by_se`; a TRACES_TO link marked
    with its origin is added. Whether the parent exists and sits a level above
    is checked where every trace is (traceability.kept_links, the review).
    Returns the (requirement, parent) and (test case, requirement) pairs applied."""
    from .baseline import Edge

    by_id = {v.eid: v for v in vertices if v.label == "Requirement"}
    applied = []
    for (child, parent), d in sorted(latest(decisions).items()):
        if d["decision"] != CONFIRMED or child not in by_id:
            continue
        props = by_id[child].props
        props["traces_to"] = list(dict.fromkeys([*(props.get("traces_to") or []), parent]))
        auto = d.get("origin") == "auto"                          # linked automatically, not decided by an SE
        key = "traces_linked_automatically" if auto else "traces_confirmed_by_se"
        props[key] = list(dict.fromkeys([*(props.get(key) or []), parent]))
        edges.append(Edge(child, parent, "TRACES_TO", {"origin": "auto" if auto else "se_decision", "by": d.get("by", ""),
                                                        "at": str(d.get("at", "")),
                                                        **({"batch": d.get("batch", ""), "score": d.get("score")} if auto else {})}))
        applied.append((child, parent))
    tests = {v.eid: v for v in vertices if v.label == "TestCase"}
    for (test, requirement), d in sorted(latest_verifies(decisions).items()):
        if d["decision"] != CONFIRMED or test not in tests:
            continue
        props = tests[test].props
        props["verifies"] = list(dict.fromkeys([*(props.get("verifies") or []), requirement]))
        props["verifies_confirmed_by_se"] = list(dict.fromkeys([*(props.get("verifies_confirmed_by_se") or []), requirement]))
        edges.append(Edge(test, requirement, "VERIFIES", {"origin": "se_decision", "by": d.get("by", ""),
                                                         "at": str(d.get("at", ""))}))
        applied.append((test, requirement))
    return applied
