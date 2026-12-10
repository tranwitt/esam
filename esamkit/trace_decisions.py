"""
The SE's decisions on suggested traces.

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
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path

import yaml

CONFIRMED, REJECTED = "confirmed", "rejected"
_HEADER = ("# The SE's decisions on suggested traces (python -m crew.main traces ...).\n"
           "# Written by ESAM; applied every time the graph is built. See esamkit/trace_decisions.py.\n")


def load(path: Path | str | None) -> list[dict]:
    """Every decision in the file, oldest first. No file: none."""
    if path is None or not Path(path).is_file():
        return []
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = []
    for d in data.get("decisions") or []:
        if isinstance(d, dict) and d.get("requirement") and d.get("parent") and d.get("decision") in (CONFIRMED, REJECTED):
            out.append({**d, "requirement": str(d["requirement"]), "parent": str(d["parent"])})
    return out


def latest(decisions: list[dict]) -> dict[tuple[str, str], dict]:
    """The decision that stands for each (requirement, parent) pair: the last one written."""
    return {(d["requirement"], d["parent"]): d for d in decisions}


def pairs(decisions: list[dict], decision: str) -> set[tuple[str, str]]:
    return {pair for pair, d in latest(decisions).items() if d["decision"] == decision}


def record(path: Path | str, requirement: str, parent: str, decision: str, by: str,
           note: str = "", score: float | None = None, today: str | None = None) -> dict:
    """Write a decision, replacing any earlier one on the same pair. Returns it."""
    if decision not in (CONFIRMED, REJECTED):
        raise ValueError(f"decision must be {CONFIRMED} or {REJECTED}")
    if requirement == parent:
        raise ValueError("a requirement cannot trace to itself")
    entry = {"requirement": requirement, "parent": parent, "decision": decision, "by": by,
             "at": today or _dt.date.today().isoformat(), "note": note}
    if score is not None:
        entry["score"] = round(float(score), 3)
    kept = [d for d in load(path) if (d["requirement"], d["parent"]) != (requirement, parent)] + [entry]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(_HEADER + yaml.safe_dump({"decisions": kept}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(path)
    return entry


def apply(vertices: list, edges: list, decisions: list[dict]) -> list[tuple[str, str]]:
    """Add the confirmed traces of requirements among `vertices` (traceability.Extracted).

    The parent is added to the requirement's `traces_to`, as if its document
    named it, and listed in `traces_confirmed_by_se`; a TRACES_TO link marked
    with its origin is added. Whether the parent exists and sits a level above
    is checked where every trace is (traceability.kept_links, the review).
    Returns the (requirement, parent) pairs applied."""
    from .baseline import Edge

    by_id = {v.eid: v for v in vertices if v.label == "Requirement"}
    applied = []
    for (child, parent), d in sorted(latest(decisions).items()):
        if d["decision"] != CONFIRMED or child not in by_id:
            continue
        props = by_id[child].props
        props["traces_to"] = list(dict.fromkeys([*(props.get("traces_to") or []), parent]))
        props["traces_confirmed_by_se"] = list(dict.fromkeys([*(props.get("traces_confirmed_by_se") or []), parent]))
        edges.append(Edge(child, parent, "TRACES_TO", {"origin": "se_decision", "by": d.get("by", ""),
                                                        "at": str(d.get("at", ""))}))
        applied.append((child, parent))
    return applied
