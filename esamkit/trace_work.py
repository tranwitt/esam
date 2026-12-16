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
    undo_batch         take a whole batch back
    decide_many        an SE confirms (or rejects) the best suggestion of many requirements at once, as a batch

The Cockpit never holds all of it: `overview` is a view (one document, a least score, a page), and the
files are read once per change, so a baseline of tens of thousands of requirements stays usable.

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


_SAVED: dict[str, tuple] = {}


def saved(path: Path | None = None) -> list[dict]:
    """The saved suggestions, best first. Read once per change of the file (it is tens of MB on a large baseline);
    shared between callers, so copy before changing anything in it."""
    path = path or SUGGESTIONS
    try:
        st = path.stat()
        held = _SAVED.get(str(path))
        if held and held[0] == (st.st_mtime_ns, st.st_size):
            return held[1]
        got = json.loads(path.read_text())
        got = got if isinstance(got, list) else []
        _SAVED[str(path)] = ((st.st_mtime_ns, st.st_size), got)
        return got
    except (OSError, ValueError):
        return []


_EMBED_AT_A_TIME = 256


def remembering(embed, say=None):
    """`embed`, asked for each text once only. An automatic run ranks the same requirements three times
    (to link, to check the rule, to refresh the suggestions); the model is the slow part.
    With `say`, the texts go to the model a few hundred at a time and each step is reported."""
    known: dict[str, object] = {}

    def once(texts):
        new = list(dict.fromkeys(t for t in texts if t not in known))
        step = _EMBED_AT_A_TIME if say else max(1, len(new))
        for at in range(0, len(new), step):
            part = new[at:at + step]
            known.update(zip(part, embed(part)))
            if say and len(new) > step:
                say(f"  embedded {min(at + step, len(new))} of {len(new)}")
        return [known[t] for t in texts]
    return once


def _line(what: str, x: dict, c: dict | None = None) -> str:
    """One link on one line, for the output of a run: "  link  SW-SRS-BRK-020 -> SYS-SSDD-SUSP-044  0.82 ..."."""
    c = c or x
    more = len(x.get("candidates") or []) - 1
    tail = (f"  (+{c['margin']:.2f} ahead)" if "margin" in c else "") + ("  " + "; ".join(c["evidence"]) if c.get("evidence") else "") \
        + (f"  (and {more} more candidate{'s' if more != 1 else ''})" if more > 0 else "")
    return f"  {what:<8} {x['requirement']} -> {c['parent']}  {c['score']:.2f}{tail}"


def make_suggestions(graph: GraphStore, s: Settings, embed, k: int = 3, min_score: float = 0.3, only: str | None = None,
                     requirements: dict | None = None, path: Path | None = None, say=None) -> list[dict]:
    """Rank the candidates and save them. `only`: the requirements of one document. Returns the suggestions.
    `say(text)`: told each stage and each suggestion as it is found, to show the work while it runs."""
    path = path or SUGGESTIONS
    from .trace_suggestions import suggest
    reqs = requirements if requirements is not None else requirements_in(graph)
    shown = (lambda x: say(_line("suggest", x, x["candidates"][0]))
             if not only or reqs[x["requirement"]].get("source_artifact") == only else None) if say else None
    found = suggest(reqs, embed, rejected=td.pairs(td.load(s.trace_decisions_yaml), td.REJECTED), k=k, min_score=min_score,
                    say=say, on_found=shown)
    if only:
        found = [x for x in found if reqs[x["requirement"]].get("source_artifact") == only]
    for x in found:
        x["document"] = reqs[x["requirement"]].get("source_artifact", "")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found, indent=1))
    _SAVED.pop(str(path), None)
    return found


def link_and_refresh(graph: GraphStore, s: Settings, embed, level: str = "standard", only: str | None = None, by: str = "",
                     dry_run: bool = False, requirements: dict | None = None, path: Path | None = None, say=None) -> dict:
    """An automatic run, whole: link the clear cases (auto_link), then make the suggestions again so that what
    is saved is what an SE still has to decide. The command line and a worker's `autolink` task both do exactly
    this, so the two leave the same links and the same suggestions. A preview (`dry_run`) changes neither.
    Returns auto_link's result, with `suggestions`: how many requirements are left with a suggestion."""
    embed = remembering(embed, say)
    res = auto_link(graph, s, embed, level, only, by, dry_run=dry_run, requirements=requirements, say=say)
    if not res["dry_run"]:
        if say:
            say("Making the suggestions again for what is left to decide...")
        res["suggestions"] = len(make_suggestions(graph, s, embed, only=only, path=path, say=say))    # from the graph as it is now
    return res


def run_autolink_task(payload: dict, graph: GraphStore, s: Settings, embed, by: str = "", say=None) -> dict:
    """What a worker does for an `autolink` task. `payload`: {"only", "level", "preview": bool}.
    `say(text)`: told each stage and each link while it runs (the task's output in the Cockpit)."""
    reqs = requirements_in(graph)
    if not reqs:
        return {"ok": False, "run_id": "", "outcome": "the graph holds no requirements: python -m crew.main graph reload", "result": {}}
    res = link_and_refresh(graph, s, embed, payload.get("level") or "standard", payload.get("only") or None, by,
                           dry_run=bool(payload.get("preview")), requirements=reqs, say=say)
    if say:
        say(describe(res))
    return {"ok": True, "run_id": "", "outcome": describe(res),
            "result": {k: res[k] for k in ("batch", "level", "untraced", "linked", "left", "measured", "only", "dry_run")}}


def run_task(payload: dict, graph: GraphStore, s: Settings, embed, path: Path | None = None, say=None) -> dict:
    """What a worker does for a `traces` task: make the suggestions, and say in one line what an SE does next.
    Returns the task's outcome ({"ok", "run_id", "outcome", "result"}). No agent, no chat model, no run folder.
    `say(text)`: told each stage and each suggestion while it runs (the task's output in the Cockpit)."""
    reqs = requirements_in(graph)
    only = payload.get("only") or None
    if not reqs:
        return {"ok": False, "run_id": "", "outcome": "the graph holds no requirements: python -m crew.main graph reload", "result": {}}
    found = make_suggestions(graph, s, remembering(embed, say) if say else embed, k=int(payload.get("k") or 3),
                             min_score=float(payload.get("min_score") or 0.3), only=only, requirements=reqs, path=path, say=say)
    n, where = sum(len(x["candidates"]) for x in found), f" in {only}" if only else ""
    line = (f"{len(found)} requirement(s){where} with no parent have suggestions ({n} candidates): confirm or reject them in the "
            "Cockpit (Tasks, Suggested traces) or with crew.main traces" if found
            else f"no suggestions{where}: every requirement that needs a parent has one, or no candidate is close enough")
    if say:
        say(line)
    return {"ok": True, "run_id": "", "outcome": line, "result": {"requirements": len(found), "candidates": n, "only": only or ""}}


def _rebuild(graph: GraphStore, s: Settings, document: str) -> dict:
    return load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only={document},
                             decisions_path=s.trace_decisions_yaml)


# A confirmation is only worth its link. The link is made by rebuilding the requirement's document, so it
# is not made when the document cannot be rebuilt or no longer states the requirement. Each confirmation is
# therefore checked against the graph afterwards, and one whose link is not there does not stand.

def _cannot_rebuild(s: Settings, document: str | None, child: str) -> str:
    """Why the document of `child` cannot be rebuilt, or "" when it can."""
    if not document:
        return f"{child} does not say which document it is from, so its traces cannot be rebuilt (reload the graph: python -m crew.main graph reload)"
    entry = next((a for a in load_baseline(s.baseline_yaml).artifacts if a.get("id") == document), None)
    if entry is None:
        return f"{document}, the document of {child}, is not in the baseline"
    if not entry.get("file") or not (s.documents_dir / entry["file"]).exists():
        return f"the file of {document} ({entry.get('file') or 'none named'}) is not in {s.documents_dir.name}/"
    return ""


def _in_graph(graph: GraphStore) -> tuple[set, set]:
    """(the TRACES_TO links, the requirements) the graph holds now."""
    snap = graph.snapshot()
    return ({(e["from_eid"], e["to_eid"]) for e in snap["edges"] if e["type"] == "TRACES_TO"},
            {v["eid"] for v in snap["vertices"] if v["label"] == "Requirement"})


def _why_not_linked(child: str, parent: str, document: str, there: set) -> str:
    if child not in there:
        return (f"{child} is not in the graph after {document} was rebuilt: the document as ingested no longer states it. "
                "Ingest the document again, then make the suggestions again")
    if parent not in there:
        return f"{parent} is not in the graph (its document was removed or changed). Make the suggestions again"
    return f"the rebuild of {document} did not make the link from {child} to {parent}"


def _not_linked(graph: GraphStore, s: Settings, pairs: list, reqs: dict) -> list[dict]:
    """Of the confirmed `pairs`, those whose link is not in the graph, each with why. Their decisions are dropped."""
    links, there = _in_graph(graph)
    missing = [{"requirement": c, "parent": p, "why": _why_not_linked(c, p, (reqs.get(c) or {}).get("source_artifact") or "its document", there)}
               for c, p in pairs if (c, p) not in links]
    if missing:
        td.discard(s.trace_decisions_yaml, [(m["requirement"], m["parent"]) for m in missing])
    return missing


def _say_made(say, asked: int, failed: list[dict]) -> None:
    for m in failed:
        say(f"  NOT made {m['requirement']} -> {m['parent']}: {m['why']}")
    say(f"Checked in the graph: {asked - len(failed)} of {asked} link(s) made" + (f", {len(failed)} not made and left undecided." if failed else "."))


def decide(graph: GraphStore, s: Settings, child: str, parent: str, decision: str, by: str, note: str = "",
           requirements: dict | None = None, path: Path | None = None) -> dict:
    """Confirm or reject a trace from `child` to `parent`. Raises ValueError with the reason when it cannot
    stand (not requirements, not a level apart) or when a confirmed link could not be made in the graph: the
    confirmation is then dropped, so a decision on file always has its link. Returns the decision with what
    the rebuild found; `linked` is True for a confirmation (the link was seen in the graph)."""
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
    document = reqs[child].get("source_artifact")
    if decision == td.CONFIRMED and (why := _cannot_rebuild(s, document, child)):
        raise ValueError(f"not linked: {why}. Nothing was recorded")
    score = next((c["score"] for c in (_by_requirement(path).get(child) or {}).get("candidates", []) if c["parent"] == parent), None)
    entry = td.record(s.trace_decisions_yaml, child, parent, decision, by.strip(), note.strip(), score)
    res = _rebuild(graph, s, document) if document else {"traces": None}
    if decision == td.CONFIRMED and (missing := _not_linked(graph, s, [(child, parent)], reqs)):
        raise ValueError(f"not linked: {missing[0]['why']}. The confirmation was not kept")
    return {**entry, "document": document, "traces": res["traces"], "confirmed_by_se": res.get("traces_confirmed_by_se", 0),
            "linked": decision == td.CONFIRMED}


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


def _by_requirement(path: Path | None = None) -> dict[str, dict]:
    found = saved(path)
    held = _SAVED.get("index:" + str(path or SUGGESTIONS))
    if not held or held[0] is not found:
        held = (found, {x["requirement"]: x for x in found})
        _SAVED["index:" + str(path or SUGGESTIONS)] = held
    return held[1]


def _undecided(s: Settings, path: Path | None = None) -> tuple[dict, list[tuple[dict, dict]], list[dict]]:
    """(the decision that stands on each pair, the open suggestions each with its best candidate still to
    decide, the suggestions that are decided). A requirement is open while none of its candidates is confirmed
    and one is still undecided."""
    stand = td.latest(td.load(s.trace_decisions_yaml))
    has_parent = {r for (r, _), d in stand.items() if d["decision"] == td.CONFIRMED}
    still, done = [], []
    for x in saved(path):
        best = None if x["requirement"] in has_parent else next(
            (c for c in x.get("candidates") or [] if (x["requirement"], c["parent"]) not in stand), None)
        (still.append((x, best)) if best else done.append(x))
    return stand, still, done


def _matching(still: list, document: str = "", min_score: float = 0.0) -> list[tuple[dict, dict]]:
    return [(x, best) for x, best in still if (not document or x.get("document") == document) and best["score"] >= min_score]


def overview(s: Settings, path: Path | None = None, document: str = "", min_score: float = 0.0, limit: int = 50,
             decided: int = 20, decisions: int = 200) -> dict:
    """For the Cockpit: the suggestions still to decide, each candidate with the decision that stands on it,
    and the decisions made. A large baseline has more than a page can hold, so this is a view: the first
    `limit` open suggestions of `document` whose best undecided candidate scores `min_score` or more (best
    first), `decided` of the decided ones, the latest `decisions`; the counts say how many there are in all."""
    stand, still, done = _undecided(s, path)
    matching = _matching(still, document, min_score)
    confirmed: dict[str, list] = {}
    for (r, p), d in stand.items():
        if d["decision"] == td.CONFIRMED:
            confirmed.setdefault(r, []).append(p)

    def shown(x: dict, is_open: bool) -> dict:
        return {**x, "open": is_open, "confirmed": confirmed.get(x["requirement"], []),
                "candidates": [{**c, "decision": (stand.get((x["requirement"], c["parent"])) or {}).get("decision")}
                               for c in x.get("candidates") or []]}
    per_document: dict[str, int] = {}
    for x, _ in still:
        per_document[x.get("document", "")] = per_document.get(x.get("document", ""), 0) + 1
    try:
        made = datetime.fromtimestamp((path or SUGGESTIONS).stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError:
        made = None
    latest = sorted(stand.values(), key=lambda d: (str(d.get("at", "")), d["requirement"], d["parent"]), reverse=True)
    return {"made_at": made,
            "suggestions": [shown(x, True) for x, _ in matching[:max(0, limit)]] + [shown(x, False) for x in done[:max(0, decided)]],
            "total": len(still) + len(done), "open": len(still), "matching": len(matching), "decided": len(done),
            "view": {"document": document, "min_score": min_score, "limit": limit},
            "documents": [{"document": d, "open": n} for d, n in sorted(per_document.items())],
            "decisions": [{k: d.get(k) for k in ("requirement", "parent", "decision", "by", "at", "note", "score", "origin", "batch")}
                          for d in latest[:max(0, decisions)]],
            "decisions_total": len(latest),
            "undone": len(td.undone(s.trace_decisions_yaml)), "batches": batches(s), "preview": preview(),
            "linked_automatically": sum(d.get("origin") == "auto" for d in stand.values()), "levels": RULES}


def decide_many(graph: GraphStore, s: Settings, decision: str, by: str, note: str = "", document: str = "",
                min_score: float = 0.0, pairs: list | None = None, requirements: dict | None = None,
                path: Path | None = None, now: datetime | None = None, say=None) -> dict:
    """Decide many suggested traces at once, for a baseline with more than an SE can decide one by one.
    Without `pairs`: the best undecided candidate of every open suggestion of `document` scoring `min_score`
    or more (what the Cockpit shows under that filter). They are recorded as one batch, which can be taken
    back whole (undo_batch), and the graph is rebuilt once for each document concerned.
    With `pairs` ([[requirement, parent], ...]): just those, e.g. every candidate of one requirement ("none of
    these"); no batch. Raises ValueError when a pair cannot stand or nothing matches."""
    if decision not in (td.CONFIRMED, td.REJECTED):
        raise ValueError(f"decision must be {td.CONFIRMED} or {td.REJECTED}")
    if not (by or "").strip():
        raise ValueError("say who decides")
    reqs = requirements if requirements is not None else requirements_in(graph)
    rules = classification_rules()
    index = _by_requirement(path)
    chosen = [(str(c), str(p)) for c, p in pairs] if pairs is not None \
        else [(x["requirement"], best["parent"]) for x, best in _matching(_undecided(s, path)[1], document, min_score)]
    if not chosen:
        raise ValueError("no suggestion matches: nothing was decided")
    for child, parent in chosen:
        for rid in (child, parent):
            if rid not in reqs:
                raise ValueError(f"{rid} is not a requirement in the graph (make the suggestions again): nothing was decided")
        if level_above(reqs[child].get("level"), rules) != reqs[parent].get("level"):
            raise ValueError(f"{parent} is not a level above {child}: nothing was decided")
    if decision == td.CONFIRMED and len({c for c, _ in chosen}) != len(chosen) and pairs is None:
        raise ValueError("a requirement appears twice: nothing was decided")
    skipped = []                                  # confirmations whose document cannot be rebuilt: left undecided
    if decision == td.CONFIRMED:
        why = {d: _cannot_rebuild(s, d, "a requirement") for d in {reqs[c].get("source_artifact") for c, _ in chosen}}
        skipped = [{"requirement": c, "parent": p, "why": why[reqs[c].get("source_artifact")]} for c, p in chosen
                   if why[reqs[c].get("source_artifact")]]
        chosen = [(c, p) for c, p in chosen if not why[reqs[c].get("source_artifact")]]
        if not chosen:
            raise ValueError(f"not linked: {skipped[0]['why']}. Nothing was recorded")
    now = now or datetime.now(timezone.utc)
    batch = None if pairs is not None else "bulk-" + now.strftime("%Y%m%d-%H%M%S")
    where = f"{document or 'every document'}, score {min_score:.2f} or more"
    score = lambda c, p: next((x["score"] for x in (index.get(c) or {}).get("candidates", []) if x["parent"] == p), None)  # noqa: E731
    say = say or (lambda text: None)
    for c, p in chosen:
        say(_line("confirm" if decision == td.CONFIRMED else "reject", {"requirement": c, "parent": p, "score": score(c, p) or 0.0}))
    say(f"Recording {len(chosen)} decision(s)" + (f" as batch {batch}" if batch else "") + "...")
    td.record_many(s.trace_decisions_yaml, [
        {"requirement": c, "parent": p, "decision": decision, "by": by.strip(), "score": score(c, p),
         "note": note.strip() or (f"{decision} with {len(chosen) - 1} others ({where})" if batch else ""),
         **({"batch": batch, "origin": "bulk"} if batch else {})} for c, p in chosen], today=now.date().isoformat())
    documents = sorted({reqs[c].get("source_artifact") for c, _ in chosen} - {None, ""})
    if decision == td.CONFIRMED and documents:
        say(f"Making the links: rebuilding the traces of {len(documents)} document(s) in the graph ({', '.join(documents[:8])}"
            + (", ..." if len(documents) > 8 else "") + ")...")
    res = load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only=set(documents),
                            decisions_path=s.trace_decisions_yaml) if decision == td.CONFIRMED and documents else {"traces": None}
    if decision == td.CONFIRMED:
        failed = _not_linked(graph, s, chosen, reqs)                   # each link is seen in the graph, or does not stand
        _say_made(say, len(chosen), failed)
        if len(failed) == len(chosen):
            raise ValueError(f"not linked: {failed[0]['why']}. No confirmation was kept")
        skipped += failed
    gone = {(x["requirement"], x["parent"]) for x in skipped}
    done = len([x for x in chosen if x not in gone])
    return {"batch": batch, "decision": decision, "decided": done, "linked": done if decision == td.CONFIRMED else 0,
            "not_linked": len(skipped), "not_linked_examples": skipped[:20],
            "documents": documents, "traces": res["traces"], "by": by.strip(), "at": now.isoformat(timespec="seconds")}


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


def _ranked(reqs: dict, s: Settings, embed, only: str | None, rejected: set, say=None) -> list[dict]:
    from .trace_suggestions import suggest
    found = suggest(reqs, embed, rejected=rejected, k=2, min_score=0.0, say=say)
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
              dry_run: bool = False, requirements: dict | None = None, now: datetime | None = None, say=None) -> dict:
    """Link the clear cases: for every requirement with no parent, its best candidate when it passes the rule.
    `dry_run`: say what would be linked and write nothing but the preview file. Otherwise the links are
    recorded as one batch (confirmed, origin auto) and the graph is rebuilt for the documents concerned.
    Returns {"batch", "level", "rule", "untraced", "linked", "left", "links", "measured", "documents"}.
    `say(text)`: told each stage and each link, as it is chosen and when it is made, to show the work while it runs."""
    name, rule = rule_of(level)
    say = say or (lambda text: None)
    reqs = requirements if requirements is not None else requirements_in(graph)
    found = _ranked(reqs, s, embed, only, td.pairs(td.load(s.trace_decisions_yaml), td.REJECTED), say)
    above = branches(graph)
    say(f"Choosing among {len(found)} requirement(s) with no parent" + (f" in {only}" if only else "") + f" (rule: {name})...")
    links, rest = pick(found, rule, reqs, above)
    for x in links:
        say(_line("would link" if dry_run else "link", x))
    say(f"{len(links)} pass the rule; {len(rest)} are left for an SE to decide.")
    say("Checking the rule against the parents the documents state...")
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
    say(f"Recording {len(links)} link(s) as batch {batch}...")
    td.record_many(s.trace_decisions_yaml, [
        {"requirement": x["requirement"], "parent": x["parent"], "decision": td.CONFIRMED, "by": by.strip(), "score": x["score"],
         "note": f"linked automatically ({name}): score {x['score']:.2f}, {x['margin']:.2f} ahead of the next"
                 + (f"; {'; '.join(x['evidence'])}" if x["evidence"] else ""),
         "origin": "auto", "batch": batch, "rule": name} for x in links], today=now.date().isoformat())
    say(f"Making the links: rebuilding the traces of {len(out['documents'])} document(s) in the graph ({', '.join(out['documents'][:8])}"
        + (", ..." if len(out["documents"]) > 8 else "") + ")...")
    res = load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only=set(out["documents"]),
                            decisions_path=s.trace_decisions_yaml)
    out["traces"] = res["traces"]
    missing = _not_linked(graph, s, [(x["requirement"], x["parent"]) for x in links], reqs)      # each link is seen in the graph, or does not stand
    _say_made(say, len(links), missing)
    out["not_linked"], out["not_linked_examples"] = len(missing), missing[:20]
    out["linked"] -= len(missing)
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
    """The batches, newest first: an automatic run (`kind` "auto") or an SE's decision on many at once
    ("bulk"). When, by whom, how many pairs it decided and how many of those decisions still stand."""
    out: dict[str, dict] = {}
    for d, stands in [(d, True) for d in td.load(s.trace_decisions_yaml)] + [(d, False) for d in td.undone(s.trace_decisions_yaml)]:
        if d.get("batch") and d.get("origin") in ("auto", "bulk"):
            b = out.setdefault(d["batch"], {"batch": d["batch"], "kind": d["origin"], "decision": d.get("decision", td.CONFIRMED),
                                            "at": str(d.get("at", "")), "by": d.get("by", ""),
                                            "level": d.get("rule", ""), "linked": 0, "standing": 0})
            b["linked"] += 1
            b["standing"] += stands
    return sorted(out.values(), key=lambda b: b["batch"].split("-", 1)[1], reverse=True)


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
    if res.get("not_linked"):
        checked += (f" {res['not_linked']} more passed the rule but could not be linked and were left undecided "
                    f"({res['not_linked_examples'][0]['why']}).")
    if not res["linked"]:
        return f"no requirement{where} was clear enough to link automatically ({res['level']}): {res['left']} left to decide.{checked}"
    return (f"{res['linked']} of {res['untraced']} requirement(s){where} with no parent linked automatically ({res['level']}), "
            f"batch {res['batch']}; {res['left']} left to decide.{checked} To take the batch back: Undo batch in the Cockpit, "
            f"or crew.main traces undo-batch {res['batch']}")
