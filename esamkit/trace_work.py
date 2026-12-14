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

For a baseline with more untraced requirements than an SE can decide one by one:

    auto_link          link the clear cases without asking, as one batch; the rest stay suggestions
    measure            how often the same rule picks the parent a document states, on this baseline
    undo_batch         take a whole automatic batch back

A wording score alone does not say a trace exists, so `auto_link` asks for more than a score (RULES): a
high score, a clear gap to the runner-up, and a fact both requirements share (a number with its unit, or
the subsystem). What passes is linked at once and counts as a trace; it is marked `origin: auto` so that it
can be told from an SE's decision, and it can be undone, one link or the whole batch.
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
PREVIEW = PROJECT_ROOT / "work" / "traces" / "autolink_preview.json"

# How sure a candidate has to be to be linked without asking. `score`: the wording score of the best
# candidate; `margin`: how far it is ahead of the second; `evidence`: both requirements must also state the
# same number with its unit, or sit in the same branch of the baseline: allocated to the same subsystem, or
# the requirement's subsystem is part of the system (or subsystem) the candidate is allocated to.
RULES = {"strict": {"score": 0.70, "margin": 0.15, "evidence": True},
         "standard": {"score": 0.60, "margin": 0.10, "evidence": True},
         "loose": {"score": 0.50, "margin": 0.05, "evidence": False}}
_EVIDENCE = ("both state ", "both allocated to ")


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


def run_autolink_task(payload: dict, graph: GraphStore, s: Settings, embed, by: str = "") -> dict:
    """What a worker does for an `autolink` task. `payload`: {"only", "level", "preview": bool}."""
    reqs = requirements_in(graph)
    if not reqs:
        return {"ok": False, "run_id": "", "outcome": "the graph holds no requirements: python -m crew.main graph reload", "result": {}}
    res = auto_link(graph, s, embed, payload.get("level") or "standard", payload.get("only") or None, by,
                    dry_run=bool(payload.get("preview")), requirements=reqs)
    if not res["dry_run"]:      # what is left is what an SE still decides: refresh the suggestions to match
        make_suggestions(graph, s, embed, only=payload.get("only") or None)
    return {"ok": True, "run_id": "", "outcome": describe(res),
            "result": {k: res[k] for k in ("batch", "level", "untraced", "linked", "left", "measured", "only", "dry_run")}}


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
            "decisions": [{k: d.get(k) for k in ("requirement", "parent", "decision", "by", "at", "note", "score", "origin", "batch")}
                          for d in decisions],
            "undone": len(td.undone(s.trace_decisions_yaml)), "batches": batches(s), "preview": preview(),
            "linked_automatically": sum(d.get("origin") == "auto" for d in stand.values()), "levels": RULES}


# ── Linking automatically ────────────────────────────────────────────────────

def rule_of(level: str | dict | None) -> tuple[str, dict]:
    """("standard", its rule). A dict is a rule of the caller's own."""
    if isinstance(level, dict):
        return "custom", {**RULES["standard"], **level}
    level = (level or "standard").lower()
    if level not in RULES:
        raise ValueError(f"the strictness is one of {', '.join(RULES)}, not {level!r}")
    return level, RULES[level]


def branches(graph: GraphStore | None) -> dict[str, set]:
    """For each system and subsystem of the baseline, the systems and subsystems it is part of (not the
    variant or the vehicle: everything is part of those, so they say nothing)."""
    if graph is None:
        return {}
    snap = graph.snapshot()
    kind = {v["eid"]: v["label"] for v in snap["vertices"]}
    up = {e["from_eid"]: e["to_eid"] for e in snap["edges"] if e["type"] == "PART_OF"}
    out = {}
    for node in kind:
        above, at = set(), up.get(node)
        while at and at not in above:
            if kind.get(at) in ("System", "Subsystem"):
                above.add(at)
            at = up.get(at)
        out[node] = above
    return out


def pick(found: list[dict], rule: dict, reqs: dict | None = None, above: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Of the suggestions (each with its two best candidates), the ones clear enough to link, and the rest.
    A link: {"requirement", "parent", "score", "margin", "evidence": [...]}; the rest say why not.
    `reqs` and `above` (branches) let the place in the baseline count as evidence."""
    links, rest = [], []
    for x in found:
        best = x["candidates"][0]
        second = x["candidates"][1]["score"] if len(x["candidates"]) > 1 else 0.0
        margin = round(best["score"] - second, 3)
        evidence = [r for r in best.get("reasons", [])[1:] if r.startswith(_EVIDENCE)]
        mine, theirs = ((reqs or {}).get(i, {}).get("subsystem") for i in (x["requirement"], best["parent"]))
        if mine and theirs and theirs in (above or {}).get(mine, ()):
            evidence.append(f"{mine} is part of {theirs}, which {best['parent']} is allocated to")
        why = ([f"its best candidate scores {best['score']:.2f}, under {rule['score']:.2f}"] if best["score"] < rule["score"] else []) \
            + ([f"the best candidate is only {margin:.2f} ahead of the next, under {rule['margin']:.2f}"] if margin < rule["margin"] else []) \
            + (["the two share no number with its unit and no branch of the baseline"] if rule["evidence"] and not evidence else [])
        row = {"requirement": x["requirement"], "parent": best["parent"], "score": best["score"], "margin": margin,
               "evidence": evidence, "document": x.get("document", "")}
        (rest if why else links).append({**row, "why_not": why} if why else row)
    return links, rest


def _ranked(reqs: dict, s: Settings, embed, only: str | None, rejected: set) -> list[dict]:
    from .trace_suggestions import suggest
    found = suggest(reqs, embed, rejected=rejected, k=2, min_score=0.0)
    for x in found:
        x["document"] = reqs[x["requirement"]].get("source_artifact", "")
    return [x for x in found if not only or x["document"] == only]


def measure(reqs: dict, embed, rule: dict, above: dict | None = None) -> dict:
    """How right the rule is on this baseline. Every requirement whose parent a document states has that
    statement hidden, the rule picks for it, and the pick is compared with what the document says.
    `precision`: of the links it would make, how many are a stated parent. `reach`: of those requirements,
    how many it would link at all. With fewer than 20 such requirements the figure says little."""
    from .traceability import flow_links
    made = {(r, p) for r, props in reqs.items()
            for p in (props.get("traces_confirmed_by_se") or []) + (props.get("traces_linked_automatically") or [])}
    stated: dict[str, set] = {}
    for lower, upper in flow_links(reqs):
        if (lower, upper) not in made:
            stated.setdefault(lower, set()).add(upper)
    if not stated:
        return {"tested": 0, "linked": 0, "right": 0, "precision": None, "reach": None}
    hidden = {i: {**p, "traces_to": []} for i, p in reqs.items()}
    from .trace_suggestions import suggest
    found = [x for x in suggest(hidden, embed, k=2, min_score=0.0) if x["requirement"] in stated]
    links, _ = pick(found, rule, reqs, above)
    right = sum(link["parent"] in stated[link["requirement"]] for link in links)
    return {"tested": len(stated), "linked": len(links), "right": right,
            "precision": round(right / len(links), 3) if links else None, "reach": round(len(links) / len(stated), 3)}


def auto_link(graph: GraphStore, s: Settings, embed, level: str | dict = "standard", only: str | None = None, by: str = "",
              dry_run: bool = False, requirements: dict | None = None, now: datetime | None = None) -> dict:
    """Link the clear cases: for every requirement with no parent, its best candidate when it passes the rule.
    `dry_run`: say what would be linked and write nothing but the preview file. Otherwise the links are
    recorded as one batch (confirmed, origin auto) and the graph is rebuilt for the documents concerned.
    Returns {"batch", "level", "rule", "untraced", "linked", "left", "links", "measured", "documents"}."""
    name, rule = rule_of(level)
    reqs = requirements if requirements is not None else requirements_in(graph)
    found = _ranked(reqs, s, embed, only, td.pairs(td.load(s.trace_decisions_yaml), td.REJECTED))
    above = branches(graph)
    links, rest = pick(found, rule, reqs, above)
    now = now or datetime.now(timezone.utc)
    out = {"batch": None, "level": name, "rule": rule, "only": only or "", "untraced": len(found), "linked": len(links),
           "left": len(rest), "links": links, "left_examples": rest[:20], "measured": measure(reqs, embed, rule, above),
           "documents": sorted({x["document"] for x in links if x["document"]}), "dry_run": dry_run,
           "at": now.isoformat(timespec="seconds"), "by": by}
    if dry_run:
        PREVIEW.parent.mkdir(parents=True, exist_ok=True)
        PREVIEW.write_text(json.dumps({**out, "links": links[:200]}, indent=1))
        return out
    if not links:
        return out
    if not (by or "").strip():
        raise ValueError("say who starts the automatic linking: the batch is recorded under that name")
    out["batch"] = batch = "auto-" + now.strftime("%Y%m%d-%H%M%S")
    td.record_many(s.trace_decisions_yaml, [
        {"requirement": x["requirement"], "parent": x["parent"], "decision": td.CONFIRMED, "by": by.strip(), "score": x["score"],
         "note": f"linked automatically ({name}): score {x['score']:.2f}, {x['margin']:.2f} ahead of the next"
                 + (f"; {'; '.join(x['evidence'])}" if x["evidence"] else ""),
         "origin": "auto", "batch": batch, "rule": name} for x in links], today=now.date().isoformat())
    res = load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only=set(out["documents"]),
                            decisions_path=s.trace_decisions_yaml)
    out["traces"] = res["traces"]
    return out


def undo_batch(graph: GraphStore, s: Settings, batch: str, by: str = "", requirements: dict | None = None) -> dict:
    """Take a whole automatic batch back: its links leave the graph. A pair an SE has decided since stays as
    the SE decided. Raises LookupError when nothing of the batch stands."""
    was = td.remove_batch(s.trace_decisions_yaml, batch, (by or "").strip())
    if not was:
        raise LookupError(f"no link of batch {batch} stands (it was undone already, or there is no such batch)")
    reqs = requirements if requirements is not None else requirements_in(graph)
    documents = {(reqs.get(d["requirement"]) or {}).get("source_artifact") for d in was} - {None, ""}
    res = load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only=documents,
                            decisions_path=s.trace_decisions_yaml) if documents else {"traces": None}
    return {"batch": batch, "undone": len(was), "documents": sorted(documents), "traces": res["traces"]}


def batches(s: Settings) -> list[dict]:
    """The automatic batches, newest first: when, by whom, at which strictness, how many links it made and
    how many of them still stand."""
    out: dict[str, dict] = {}
    for d, stands in [(d, True) for d in td.load(s.trace_decisions_yaml)] + [(d, False) for d in td.undone(s.trace_decisions_yaml)]:
        if d.get("origin") == "auto" and d.get("batch"):
            b = out.setdefault(d["batch"], {"batch": d["batch"], "at": str(d.get("at", "")), "by": d.get("by", ""),
                                            "level": d.get("rule", ""), "linked": 0, "standing": 0})
            b["linked"] += 1
            b["standing"] += stands
    return sorted(out.values(), key=lambda b: b["batch"], reverse=True)


def preview() -> dict | None:
    try:
        return json.loads(PREVIEW.read_text())
    except (OSError, ValueError):
        return None


def describe(res: dict) -> str:
    """One line for the task list and the terminal: what an automatic run did, or would do."""
    m = res["measured"]
    checked = (f" On the {m['tested']} requirement(s) whose parent a document states, the same rule links {m['linked']} and "
               f"{m['right']} of those are the stated parent ({m['precision']:.0%})." if m["tested"] and m["linked"]
               else f" The rule could not be checked on this baseline: {'no' if not m['tested'] else 'none of the'} "
                    f"{'requirement has a stated parent' if not m['tested'] else str(m['tested']) + ' with a stated parent passes it'}.")
    where = f" in {res['only']}" if res["only"] else ""
    if res["dry_run"]:
        return (f"PREVIEW ({res['level']}): {res['linked']} of {res['untraced']} requirement(s){where} with no parent would be "
                f"linked, {res['left']} left to decide.{checked} Nothing was linked.")
    if not res["linked"]:
        return f"no requirement{where} was clear enough to link automatically ({res['level']}): {res['left']} left to decide.{checked}"
    return (f"{res['linked']} of {res['untraced']} requirement(s){where} with no parent linked automatically ({res['level']}), "
            f"batch {res['batch']}; {res['left']} left to decide.{checked} To take the batch back: Undo batch in the Cockpit, "
            f"or crew.main traces undo-batch {res['batch']}")
