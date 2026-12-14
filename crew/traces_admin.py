"""
Suggested traces: list them, confirm or reject them. No agent, no chat model.

    python -m crew.main traces suggest                       # untraced requirements and their likeliest parents
    python -m crew.main traces suggest --k 5 --min-score 0.6 --only SRS-BRK-001
    python -m crew.main traces confirm SW-SRS-BRK-010 SYS-SSDD-SUSP-040 [--note "..."]
    python -m crew.main traces reject  SW-SRS-BRK-010 SYS-SSDD-SUSP-043 [--note "..."]
    python -m crew.main traces decisions                     # every decision so far
    (each takes --env <profile> and --by <who>)

`suggest` reads the requirements from the graph and ranks candidates with the
local embedding model (esamkit/trace_suggestions.py). It writes nothing but
work/traces/suggestions.json, for the record and for the Cockpit.

`confirm` and `reject` write the SE's decision to the decisions file
(settings.trace_decisions_yaml, data/traceability/decisions.yaml by default;
esamkit/trace_decisions.py), then rebuild the traceability of the
requirement's document so the graph shows it. A confirmed trace is a TRACES_TO
link marked "origin: se_decision"; a rejected one is never suggested again.
"""

import argparse
import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from esamkit import trace_decisions as td  # noqa: E402
from esamkit.baseline import load_baseline  # noqa: E402
from esamkit.config import Settings  # noqa: E402
from esamkit.graphstores.base import GraphStore  # noqa: E402
from esamkit.traceability import classification_rules, level_above, load_traceability  # noqa: E402

SUGGESTIONS = ROOT / "work" / "traces" / "suggestions.json"


def requirements_in(graph: GraphStore) -> dict[str, dict]:
    """Every requirement in the graph: {id: props}."""
    return {v["eid"]: dict(v["props"]) for v in graph.snapshot()["vertices"] if v["label"] == "Requirement"}


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("action", choices=["suggest", "confirm", "reject", "decisions"])
    p.add_argument("pair", nargs="*", metavar="ID", help="confirm/reject: the requirement, then the parent")
    p.add_argument("--k", type=int, default=3, help="suggest: candidates per requirement (default 3)")
    p.add_argument("--min-score", type=float, default=0.3, help="suggest: lowest wording score shown (default 0.3)")
    p.add_argument("--only", default=None, help="suggest: only requirements of this document (SRS-BRK-001)")
    p.add_argument("--by", default=getpass.getuser(), help="confirm/reject: who decides (default: your login)")
    p.add_argument("--note", default="")


def run(args, graph: GraphStore | None = None, s: Settings | None = None, embed=None) -> int:
    if s is None:
        from esamkit.environment import load_profile, settings_for
        s = settings_for(load_profile(getattr(args, "env", None)))
    if args.action == "decisions":
        return _decisions(s)
    if graph is None:
        from esamkit.factory import get_graph_store
        try:
            graph = get_graph_store(s)
        except Exception as e:
            print(f"Can't open the graph store: {e}")
            return 1
    reqs = requirements_in(graph)
    if not reqs:
        print("The graph holds no requirements. Load it first: python -m crew.main graph reload")
        return 1
    if args.action == "suggest":
        if embed is None:
            from esamkit.factory import get_embedder
            embed = get_embedder(s).embed_documents
        return _suggest(args, reqs, s, embed)
    return _decide(args, reqs, graph, s)


def _suggest(args, reqs: dict, s: Settings, embed) -> int:
    from esamkit.trace_suggestions import suggest

    rejected = td.pairs(td.load(s.trace_decisions_yaml), td.REJECTED)
    found = suggest(reqs, embed, rejected=rejected, k=args.k, min_score=args.min_score)
    if args.only:
        found = [x for x in found if reqs[x["requirement"]].get("source_artifact") == args.only]
    SUGGESTIONS.parent.mkdir(parents=True, exist_ok=True)
    SUGGESTIONS.write_text(json.dumps(found, indent=1))
    if not found:
        print("No suggestions: every requirement that needs a parent has one, or no candidate scores "
              f"{args.min_score} or more.")
        return 0
    print(f"{len(found)} requirement(s) with no parent. Candidates, best first. The score ranks the candidates of one\n"
          "requirement; it does not say a trace exists (if none fits, the parent may not be written yet):\n")
    for x in found:
        print(f"{x['requirement']}  ({x['level']}, {x['subsystem']})\n    {x['text'][:160]}")
        for c in x["candidates"]:
            print(f"  -> {c['parent']}  {c['score']:.2f}  {c['text'][:110]}")
            print(f"       {'; '.join(c['reasons'][1:]) or 'no shared numbers or terms'}")
        print()
    print("These are suggestions only: none is a trace until an SE confirms it.\n"
          f"  python -m crew.main traces confirm {found[0]['requirement']} {found[0]['candidates'][0]['parent']}\n"
          f"  python -m crew.main traces reject  {found[0]['requirement']} {found[0]['candidates'][0]['parent']} --note \"why\"\n"
          f"Saved: {SUGGESTIONS}")
    return 0


def _decide(args, reqs: dict, graph: GraphStore, s: Settings) -> int:
    if len(args.pair) != 2:
        print(f"{args.action} takes two ids: the requirement, then the parent")
        return 2
    child, parent = args.pair
    for rid in (child, parent):
        if rid not in reqs:
            print(f"{rid} is not a requirement in the graph")
            return 1
    rules = classification_rules()
    if level_above(reqs[child].get("level"), rules) != reqs[parent].get("level"):
        print(f"{parent} ({reqs[parent].get('level')}) is not a level above {child} ({reqs[child].get('level')}): "
              "a trace runs from a requirement to one a level above it")
        return 1
    score = next((c["score"] for x in _saved() if x["requirement"] == child
                  for c in x["candidates"] if c["parent"] == parent), None)
    decision = td.CONFIRMED if args.action == "confirm" else td.REJECTED
    entry = td.record(s.trace_decisions_yaml, child, parent, decision, args.by, args.note, score)
    document = reqs[child].get("source_artifact")
    res = load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only={document},
                            decisions_path=s.trace_decisions_yaml)
    print(f"{decision.capitalize()}: {child} -> {parent} (by {entry['by']}, {entry['at']}). Saved in {s.trace_decisions_yaml}.")
    print(f"Traceability of {document} rebuilt: {res['traces']} trace(s), "
          f"{res.get('traces_confirmed_by_se', 0)} of them confirmed by an SE.")
    return 0


def _decisions(s: Settings) -> int:
    decisions = list(td.latest(td.load(s.trace_decisions_yaml)).values())
    if not decisions:
        print(f"No decisions yet ({s.trace_decisions_yaml}).")
        return 0
    for d in decisions:
        print(f"{d['decision']:<9} {d['requirement']} -> {d['parent']}  by {d.get('by', '?')} on {d.get('at', '?')}"
              + (f"  ({d['note']})" if d.get("note") else ""))
    return 0


def _saved() -> list[dict]:
    try:
        return json.loads(SUGGESTIONS.read_text())
    except (OSError, ValueError):
        return []
