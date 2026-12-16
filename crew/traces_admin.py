"""
Suggested traces and suggested test links: list them, confirm or reject them.
No agent, no chat model.

    python -m crew.main traces suggest                       # untraced requirements and their likeliest parents
    python -m crew.main traces suggest --k 5 --min-score 0.6 --only SRS-BRK-001
    python -m crew.main traces confirm SW-SRS-BRK-010 SYS-SSDD-SUSP-040 [--note "..."]
    python -m crew.main traces reject  SW-SRS-BRK-010 SYS-SSDD-SUSP-043 [--note "..."]
    python -m crew.main traces undo    SW-SRS-BRK-010 SYS-SSDD-SUSP-040   # take a decision back
    python -m crew.main traces autolink [--level strict|standard|loose] [--only SRS-BRK-001] [--dry-run]
                                                             # link the clear cases without asking, as one batch
    python -m crew.main traces confirm-all --only SRS-BRK-001 --min-score 0.7
                                                             # an SE confirms the best suggestion of every requirement
                                                             # that scores that or more, as one batch (reject-all likewise)
    python -m crew.main traces undo-batch auto-20261214-123000   # take a whole batch back
    python -m crew.main traces decisions                     # every decision so far
    python -m crew.main tasks add traces [SRS-BRK-001]       # the same suggestions as a task for a worker;
                                                             # decide them in the Cockpit (Tasks tab)
    (each takes --env <profile> and --by <who>; suggest, autolink and confirm-all show each link while they
     work, --quiet shows the result only)

`suggest` reads the requirements from the graph and ranks candidates with the
local embedding model (esamkit/trace_suggestions.py). It writes nothing but
work/traces/suggestions.json, for the record and for the Cockpit.

Test links, the same way (esamkit/suggested_test_links.py):

    python -m crew.main tests suggest                        # test cases linked to nothing; untested requirements a test seems to check
    python -m crew.main tests confirm TC-BRK-021 SW-SRS-BRK-031 [--note "..."]
    python -m crew.main tests reject  TC-BRK-021 SW-SRS-BRK-031 [--note "..."]
    python -m crew.main tests decisions

`confirm` and `reject` write the SE's decision to the decisions file
(settings.trace_decisions_yaml, data/traceability/decisions.yaml by default;
esamkit/trace_decisions.py), then rebuild the traceability of the
requirement's document (for a test link, the test case's STD) so the graph
shows it. A confirmed trace is a TRACES_TO link, a confirmed test link a
VERIFIES link, each marked "origin: se_decision"; a rejected one is never
suggested again.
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

from esamkit import trace_work  # noqa: E402
from esamkit.trace_work import SUGGESTIONS, requirements_in  # noqa: E402,F401

TEST_SUGGESTIONS = ROOT / "work" / "traces" / "test_links.json"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("action", choices=["suggest", "confirm", "reject", "undo", "autolink", "confirm-all", "reject-all", "undo-batch", "decisions"])
    p.add_argument("pair", nargs="*", metavar="ID", help="confirm/reject/undo: the requirement, then the parent")
    p.add_argument("--k", type=int, default=3, help="suggest: candidates per requirement (default 3)")
    p.add_argument("--min-score", type=float, default=0.3, help="suggest: lowest wording score shown (default 0.3)")
    p.add_argument("--only", default=None, help="suggest: only requirements of this document (SRS-BRK-001)")
    p.add_argument("--by", default=getpass.getuser(), help="confirm/reject: who decides (default: your login)")
    p.add_argument("--note", default="")
    p.add_argument("--level", choices=["strict", "standard", "loose"], default="standard",
                   help="autolink: how sure a candidate has to be (default standard)")
    p.add_argument("--dry-run", action="store_true", help="autolink: say what would be linked; link nothing")
    p.add_argument("--quiet", action="store_true",
                   help="suggest/autolink/confirm-all: do not show each link while the command works, only the result")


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
    if args.action in ("suggest", "autolink"):
        if embed is None:
            from esamkit.factory import get_embedder
            embed = get_embedder(s).embed_documents
        return _suggest(args, reqs, s, embed) if args.action == "suggest" else _autolink(args, reqs, graph, s, embed)
    if args.action in ("confirm-all", "reject-all"):
        try:
            res = trace_work.decide_many(graph, s, td.CONFIRMED if args.action == "confirm-all" else td.REJECTED, args.by, args.note,
                                         document=args.only or "", min_score=args.min_score, requirements=reqs, path=SUGGESTIONS,
                                         say=_say(args))
        except ValueError as e:
            print(str(e))
            return 1
        print(f"{res['decision'].capitalize()}: the best suggestion of {res['decided']} requirement(s) "
              f"({args.only or 'every document'}, score {args.min_score:.2f} or more), batch {res['batch']}, by {res['by']}.\n"
              f"To take the batch back: python -m crew.main traces undo-batch {res['batch']}")
        if res.get("not_linked"):
            print(f"{res['not_linked']} could not be linked and stay to decide: {res['not_linked_examples'][0]['why']}.")
        return 0
    if args.action == "undo-batch":
        if len(args.pair) != 1:
            print("undo-batch takes the batch's name (python -m crew.main traces decisions lists them)")
            return 2
        try:
            res = trace_work.undo_batch(graph, s, args.pair[0], args.by, requirements=reqs)
        except LookupError as e:
            print(f"Nothing to undo: {e}")
            return 1
        print(f"Undone: batch {res['batch']}, {res['undone']} link(s) taken out of the graph "
              f"({', '.join(res['documents']) or 'no document'} rebuilt).")
        return 0
    return _decide(args, reqs, graph, s)


def _say(args):
    """Where a run shows its work as it goes: the terminal, at once (None with --quiet)."""
    return None if getattr(args, "quiet", False) else (lambda text: print(text, flush=True))


def _suggest(args, reqs: dict, s: Settings, embed) -> int:
    say = _say(args)
    found = trace_work.make_suggestions(None, s, trace_work.remembering(embed, say), k=args.k, min_score=args.min_score, only=args.only,
                                        requirements=reqs, path=SUGGESTIONS, say=say)
    if say:
        print()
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
    if args.action == "undo":
        try:
            res = trace_work.undo(graph, s, child, parent, args.by, requirements=reqs)
        except LookupError as e:
            print(f"Nothing to undo: {e}")
            return 1
        was = res["undone"]
        print(f"Undone: {child} -> {parent} was {was['decision']} by {was.get('by', '?')} on {was.get('at', '?')}; {res['effect']}.")
        return 0
    try:
        entry = trace_work.decide(graph, s, child, parent, td.CONFIRMED if args.action == "confirm" else td.REJECTED,
                                  args.by, args.note, requirements=reqs, path=SUGGESTIONS)
    except ValueError as e:
        print(str(e))
        return 1
    print(f"{entry['decision'].capitalize()}: {child} -> {parent} (by {entry['by']}, {entry['at']}). Saved in {s.trace_decisions_yaml}.")
    print(f"Traceability of {entry['document']} rebuilt: {entry['traces']} trace(s), "
          f"{entry['confirmed_by_se']} of them confirmed by an SE.\n"
          f"To take it back: python -m crew.main traces undo {child} {parent}")
    return 0


def _autolink(args, reqs: dict, graph: GraphStore, s: Settings, embed) -> int:
    # The same run a worker does for the Cockpit's "Link requirements automatically" task.
    say = _say(args)
    name, rule = trace_work.rule_of(args.level)
    print(f"Rule ({name}): score at least {rule['score']:.2f}, at least {rule['margin']:.2f} ahead of the next candidate"
          + (", and a shared number or branch of the baseline." if rule["evidence"] else "."), flush=True)
    res = trace_work.link_and_refresh(graph, s, embed, args.level, args.only, args.by, dry_run=getattr(args, "dry_run", False),
                                      requirements=reqs, path=SUGGESTIONS, say=say)
    if say:
        print()
    print(trace_work.describe(res))
    if not say:                                    # with --quiet the links were not shown as they were made
        for x in res["links"][:12]:
            print(f"  {x['requirement']} -> {x['parent']}  {x['score']:.2f} (+{x['margin']:.2f})  {'; '.join(x['evidence'])}")
        if len(res["links"]) > 12:
            print(f"  ... and {len(res['links']) - 12} more")
    if "suggestions" in res:
        print(f"The suggestions were made again: {res['suggestions']} requirement(s){' of ' + args.only if args.only else ''} "
              "still have one to decide (python -m crew.main traces suggest, or the Cockpit's Tasks tab).")
    return 0


def _decisions(s: Settings) -> int:
    loaded = td.load(s.trace_decisions_yaml)
    traces, tests = list(td.latest(loaded).values()), list(td.latest_verifies(loaded).values())
    if not (traces or tests):
        print(f"No decisions yet ({s.trace_decisions_yaml}).")
        return 0
    note = lambda d: (f"  [{d['batch']}]" if d.get("batch") else "") + (f"  ({d['note']})" if d.get("note") else "")  # noqa: E731
    for d in traces:
        how = "auto" if d.get("origin") == "auto" else d["decision"]       # linked automatically, not decided by an SE
        print(f"trace  {how:<9} {d['requirement']} -> {d['parent']}  by {d.get('by', '?')} on {d.get('at', '?')}{note(d)}")
    for d in tests:
        print(f"test   {d['decision']:<9} {d['test_case']} verifies {d['requirement']}  by {d.get('by', '?')} on {d.get('at', '?')}{note(d)}")
    return 0


def _saved(tests: bool = False):
    """The last suggestions written: traces (a list) or test links (a dict)."""
    try:
        return json.loads((TEST_SUGGESTIONS if tests else SUGGESTIONS).read_text())
    except (OSError, ValueError):
        return {} if tests else []


# ── Test links ──────────────────────────────────────────────────────────────

def add_test_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("action", choices=["suggest", "confirm", "reject", "decisions"])
    p.add_argument("pair", nargs="*", metavar="ID", help="confirm/reject: the test case, then the requirement")
    p.add_argument("--k", type=int, default=3, help="suggest: candidates per item (default 3)")
    p.add_argument("--only", default=None, help="suggest: only what involves this document (STD-BRK-001, SRS-BRK-001)")
    p.add_argument("--by", default=getpass.getuser(), help="confirm/reject: who decides (default: your login)")
    p.add_argument("--note", default="")


def run_tests(args, graph: GraphStore | None = None, s: Settings | None = None, embed=None) -> int:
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
    snap = graph.snapshot()
    labels = {v["eid"]: v for v in snap["vertices"]}
    if not any(v["label"] == "TestCase" for v in labels.values()):
        print("The graph holds no test cases: ingest an STD first (python -m crew.main review <STD file>, then approve).")
        return 1
    if args.action == "suggest":
        if embed is None:
            from esamkit.factory import get_embedder
            embed = get_embedder(s).embed_documents
        return _suggest_tests(args, snap, s, embed)
    return _decide_test(args, labels, graph, s)


def _suggest_tests(args, snap: dict, s: Settings, embed) -> int:
    from esamkit.suggested_test_links import suggest_test_links

    rejected = td.verifies_pairs(td.load(s.trace_decisions_yaml), td.REJECTED)
    found = suggest_test_links(snap, embed, rejected=rejected, k=args.k)
    if args.only:
        doc = {v["eid"]: v["props"].get("source_artifact") for v in snap["vertices"]}
        found = {"unlinked_tests": [x for x in found["unlinked_tests"] if x["document"] == args.only
                                    or any(c["document"] == args.only for c in x["candidates"])],
                 "untested": [x for x in found["untested"] if doc.get(x["requirement"]) == args.only
                              or any(c["document"] == args.only for c in x["candidates"])]}
    TEST_SUGGESTIONS.parent.mkdir(parents=True, exist_ok=True)
    TEST_SUGGESTIONS.write_text(json.dumps(found, indent=1))
    if not (found["unlinked_tests"] or found["untested"]):
        print("No suggestions: every test case verifies a requirement, and no untested requirement looks checked by a test.")
        return 0
    first = None
    if found["unlinked_tests"]:
        print(f"{len(found['unlinked_tests'])} test case(s) linked to no requirement. Likeliest requirements, best first:\n")
    for x in found["unlinked_tests"]:
        said = f'Verifies line: "{x["verifies_as_written"]}"' if x["verifies_as_written"] else "no Verifies line"
        print(f"{x['test_case']}  ({x['document']}, {said})\n    {x['name'][:150]}")
        for c in x["candidates"]:
            first = first or (x["test_case"], c["requirement"])
            print(f"  -> {c['requirement']}  {c['score']:.2f}{'  EXACT' if c['exact'] else ''}  {c['text'][:100]}")
            print(f"       {'; '.join(r for r in c['reasons'] if not r.startswith('similar wording'))}")
        if not x["candidates"]:
            print("  (no candidate: the requirement it verifies may not be written yet)")
        print()
    if found["untested"]:
        print(f"{len(found['untested'])} untested requirement(s) that a test case seems to check without citing them:\n")
    for x in found["untested"]:
        print(f"{x['requirement']}  ({x['level']}, {x['subsystem']})\n    {x['text'][:150]}")
        for c in x["candidates"]:
            first = first or (c["test_case"], x["requirement"])
            print(f"  <- {c['test_case']}  {c['score']:.2f}{'  EXACT' if c['exact'] else ''}  {c['text'][:100]}")
            print(f"       {'; '.join(r for r in c['reasons'] if not r.startswith('similar wording'))}")
        print()
    print("These are suggestions only: none is a link until an SE confirms it. Check the test's steps and pass criteria\n"
          "against the requirement before confirming.")
    if first:
        print(f"  python -m crew.main tests confirm {first[0]} {first[1]}\n"
              f"  python -m crew.main tests reject  {first[0]} {first[1]} --note \"why\"")
    print(f"Saved: {TEST_SUGGESTIONS}")
    return 0


def _decide_test(args, V: dict, graph: GraphStore, s: Settings) -> int:
    if len(args.pair) != 2:
        print(f"{args.action} takes two ids: the test case, then the requirement")
        return 2
    test, requirement = args.pair
    if V.get(test, {}).get("label") != "TestCase":
        print(f"{test} is not a test case in the graph" + (" (it is a requirement: the test case comes first)"
                                                            if V.get(test, {}).get("label") == "Requirement" else ""))
        return 1
    if V.get(requirement, {}).get("label") != "Requirement":
        print(f"{requirement} is not a requirement in the graph")
        return 1
    saved = _saved(tests=True)
    score = next((c["score"] for x in saved.get("unlinked_tests", []) if x["test_case"] == test
                  for c in x["candidates"] if c["requirement"] == requirement), None)
    if score is None:
        score = next((c["score"] for x in saved.get("untested", []) if x["requirement"] == requirement
                      for c in x["candidates"] if c["test_case"] == test), None)
    decision = td.CONFIRMED if args.action == "confirm" else td.REJECTED
    entry = td.record_verifies(s.trace_decisions_yaml, test, requirement, decision, args.by, args.note, score)
    document = V[test]["props"].get("source_artifact")
    res = load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only={document},
                            decisions_path=s.trace_decisions_yaml)
    print(f"{decision.capitalize()}: {test} verifies {requirement} (by {entry['by']}, {entry['at']}). "
          f"Saved in {s.trace_decisions_yaml}.")
    print(f"Traceability of {document} rebuilt: {res['verifies']} test link(s), "
          f"{res.get('verifies_confirmed_by_se', 0)} of them confirmed by an SE.")
    return 0
