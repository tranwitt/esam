"""
Suggested traces as a piece of work: make the suggestions, decide them, take a decision back.

The command line (crew/traces_admin.py), the task list (a `traces` task, run by a worker) and the
Cockpit (its Suggested traces panel) all go through here, so a decision made in one shows in the
others. No agent and no chat model: suggestions come from the local embedding model
(esamkit/trace_suggestions.py) and the SE's decisions are a file (esamkit/trace_decisions.py).

    make_suggestions   for every requirement with no parent, its likeliest parents -> work/traces/suggestions.json
    decide             confirm or reject one (requirement, parent) pair; the graph is rebuilt for that document
    undo               take a decision back: a confirmed link leaves the graph, a rejected pair may be suggested again
    overview           the saved suggestions with what was decided on each, and every decision, for the Cockpit
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from . import trace_decisions as td
from .baseline import load_baseline
from .config import PROJECT_ROOT, Settings
from .graphstores.base import GraphStore
from .traceability import classification_rules, level_above, load_traceability

SUGGESTIONS = PROJECT_ROOT / "work" / "traces" / "suggestions.json"


def requirements_in(graph: GraphStore) -> dict[str, dict]:
    """Every requirement in the graph: {id: props}."""
    return {v["eid"]: dict(v["props"]) for v in graph.snapshot()["vertices"] if v["label"] == "Requirement"}


def saved(path: Path | None = None) -> list[dict]:
    try:
        got = json.loads((path or SUGGESTIONS).read_text())
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def make_suggestions(graph: GraphStore, s: Settings, embed, k: int = 3, min_score: float = 0.3, only: str | None = None,
                     requirements: dict | None = None, path: Path | None = None) -> list[dict]:
    """Rank the candidates and save them. `only`: the requirements of one document. Returns the suggestions."""
    path = path or SUGGESTIONS
    from .trace_suggestions import suggest
    reqs = requirements if requirements is not None else requirements_in(graph)
    found = suggest(reqs, embed, rejected=td.pairs(td.load(s.trace_decisions_yaml), td.REJECTED), k=k, min_score=min_score)
    if only:
        found = [x for x in found if reqs[x["requirement"]].get("source_artifact") == only]
    for x in found:
        x["document"] = reqs[x["requirement"]].get("source_artifact", "")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found, indent=1))
    return found


def run_task(payload: dict, graph: GraphStore, s: Settings, embed, path: Path | None = None) -> dict:
    """What a worker does for a `traces` task: make the suggestions, and say in one line what an SE does next.
    Returns the task's outcome ({"ok", "run_id", "outcome", "result"}). No agent, no chat model, no run folder."""
    reqs = requirements_in(graph)
    only = payload.get("only") or None
    if not reqs:
        return {"ok": False, "run_id": "", "outcome": "the graph holds no requirements: python -m crew.main graph reload", "result": {}}
    found = make_suggestions(graph, s, embed, k=int(payload.get("k") or 3), min_score=float(payload.get("min_score") or 0.3),
                             only=only, requirements=reqs, path=path)
    n, where = sum(len(x["candidates"]) for x in found), f" in {only}" if only else ""
    line = (f"{len(found)} requirement(s){where} with no parent have suggestions ({n} candidates): confirm or reject them in the "
            "Cockpit (Tasks, Suggested traces) or with crew.main traces" if found
            else f"no suggestions{where}: every requirement that needs a parent has one, or no candidate is close enough")
    return {"ok": True, "run_id": "", "outcome": line, "result": {"requirements": len(found), "candidates": n, "only": only or ""}}


def _rebuild(graph: GraphStore, s: Settings, document: str) -> dict:
    return load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only={document},
                             decisions_path=s.trace_decisions_yaml)


def decide(graph: GraphStore, s: Settings, child: str, parent: str, decision: str, by: str, note: str = "",
           requirements: dict | None = None, path: Path | None = None) -> dict:
    """Confirm or reject a trace from `child` to `parent`. Raises ValueError with the reason when it cannot
    stand (not requirements, not a level apart). Returns the decision with what the rebuild found."""
    if decision not in (td.CONFIRMED, td.REJECTED):
        raise ValueError(f"decision must be {td.CONFIRMED} or {td.REJECTED}")
    if not (by or "").strip():
        raise ValueError("say who decides")
    reqs = requirements if requirements is not None else requirements_in(graph)
    for rid in (child, parent):
        if rid not in reqs:
            raise ValueError(f"{rid} is not a requirement in the graph")
    if level_above(reqs[child].get("level"), classification_rules()) != reqs[parent].get("level"):
        raise ValueError(f"{parent} ({reqs[parent].get('level')}) is not a level above {child} ({reqs[child].get('level')}): "
                         "a trace runs from a requirement to one a level above it")
    score = next((c["score"] for x in saved(path) if x["requirement"] == child for c in x["candidates"] if c["parent"] == parent), None)
    entry = td.record(s.trace_decisions_yaml, child, parent, decision, by.strip(), note.strip(), score)
    document = reqs[child].get("source_artifact")
    res = _rebuild(graph, s, document)
    return {**entry, "document": document, "traces": res["traces"], "confirmed_by_se": res.get("traces_confirmed_by_se", 0)}


def undo(graph: GraphStore, s: Settings, child: str, parent: str, by: str = "", requirements: dict | None = None) -> dict:
    """Take back the decision on a pair. A confirmed trace leaves the graph; a rejected pair may be suggested
    again. Raises LookupError when no decision stands on the pair."""
    was = td.remove(s.trace_decisions_yaml, child, parent, (by or "").strip())
    if was is None:
        raise LookupError(f"no decision stands on {child} -> {parent}")
    reqs = requirements if requirements is not None else requirements_in(graph)
    document = (reqs.get(child) or {}).get("source_artifact")
    res = _rebuild(graph, s, document) if document else {"traces": None}
    return {"undone": was, "document": document, "traces": res["traces"],
            "effect": "the trace was removed from the graph" if was["decision"] == td.CONFIRMED
            else "the pair can be suggested again (make the suggestions again to see it)"}


def overview(s: Settings, path: Path | None = None) -> dict:
    """For the Cockpit: the saved suggestions, each candidate with the decision that stands on it, and every
    decision. A requirement is `open` while none of its candidates is confirmed and one is still undecided."""
    stand = td.latest(td.load(s.trace_decisions_yaml))
    suggestions = []
    for x in saved(path):
        cands = [{**c, "decision": (stand.get((x["requirement"], c["parent"])) or {}).get("decision")} for c in x.get("candidates") or []]
        confirmed = [p for (r, p), d in stand.items() if r == x["requirement"] and d["decision"] == td.CONFIRMED]
        suggestions.append({**x, "candidates": cands, "confirmed": confirmed,
                            "open": not confirmed and any(c["decision"] is None for c in cands)})
    try:
        made = datetime.fromtimestamp((path or SUGGESTIONS).stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError:
        made = None
    decisions = sorted(stand.values(), key=lambda d: (str(d.get("at", "")), d["requirement"], d["parent"]), reverse=True)
    return {"made_at": made, "suggestions": suggestions, "open": sum(x["open"] for x in suggestions),
            "decisions": [{k: d.get(k) for k in ("requirement", "parent", "decision", "by", "at", "note", "score")} for d in decisions],
            "undone": len(td.undone(s.trace_decisions_yaml))}
