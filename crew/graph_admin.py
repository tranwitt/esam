"""
Reload or reset the graph. No agent, no model, CrewAI not needed.

    python -m crew.main graph status              # what is in the graph; is it in step with the baseline?
    python -m crew.main graph reload              # empty it, then load the baseline and the documents' traceability
    python -m crew.main graph reset --yes         # empty it and leave it empty
    (each takes --env <profile>)

The graph is derived: its structure comes from the baseline, its
requirements and test cases from the documents the baseline lists. So it can
always be rebuilt, and `reload` is the fix whenever the graph and the
baseline disagree.

`reload` reads and checks everything before it touches the database: the
baseline must load and pass the ontology check (--force loads it anyway) and
the documents must be readable. A typo cannot leave an empty graph behind.

`reset` leaves nothing for the Cockpit, `ask` or the pipelines to work with,
so it asks for --yes.

Neither touches the baseline, the documents or the search store.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from esamkit.baseline import Baseline, load_baseline  # noqa: E402
from esamkit.config import Settings, settings as default_settings  # noqa: E402
from esamkit.graphstores.base import GraphStore  # noqa: E402
from esamkit.ontology import check_baseline, load_ontology  # noqa: E402
from esamkit.traceability import extract, kept_links, load_traceability  # noqa: E402


class GraphAdminError(RuntimeError):
    """The graph was NOT changed; the message says why."""


def counts(graph: GraphStore) -> dict:
    """{"vertices": n, "edges": n, "by_label": {...}, "by_type": {...}}"""
    snap = graph.snapshot()
    return {"vertices": len(snap["vertices"]), "edges": len(snap["edges"]),
            "by_label": dict(Counter(v["label"] for v in snap["vertices"])),
            "by_type": dict(Counter(e["type"] for e in snap["edges"]))}


def expected(s: Settings = default_settings) -> tuple[Baseline, set[str], set[tuple[str, str, str]]]:
    """What a reload would put in the graph: (baseline, vertex ids, edges as (from, type, to))."""
    base = load_baseline(s.baseline_yaml)
    from esamkit.trace_decisions import load as load_decisions
    ex = extract(base, s.documents_dir, decisions=load_decisions(s.trace_decisions_yaml))
    ids = {v.eid for v in base.vertices} | {v.eid for v in ex.vertices}
    requirements = {v.eid for v in ex.vertices if v.label == "Requirement"}
    documents = {v.eid for v in base.vertices if v.label == "DesignArtifact"}
    derived = kept_links(list(ex.edges), ids, requirements, documents)  # the loader's own rule for what is kept
    edges = {(e.from_eid, e.type, e.to_eid) for e in list(base.edges) + derived if e.to_eid in ids}
    return base, ids, edges


def ontology_errors(s: Settings = default_settings) -> list[str]:
    onto = load_ontology(s.ontology_yaml)
    data = yaml.safe_load(s.baseline_yaml.read_text())
    return [str(f) for f in onto.check_self() + check_baseline(onto, data, s.documents_dir) if f.level == "error"]


def status(graph: GraphStore, s: Settings = default_settings) -> dict:
    """The graph's contents and how they differ from the baseline and documents."""
    now = counts(graph)
    snap = graph.snapshot()
    have_ids = {v["eid"] for v in snap["vertices"]}
    have_edges = {(e["from_eid"], e["type"], e["to_eid"]) for e in snap["edges"]}
    out = {"graph": now, "baseline": str(s.baseline_yaml), "problem": None}
    try:
        _, ids, edges = expected(s)
    except Exception as e:  # the baseline does not load: report it
        out.update(in_step=False, problem=f"the baseline can't be read: {e}")
        return out
    out.update(missing=sorted(ids - have_ids), extra=sorted(have_ids - ids),
               missing_links=len(edges - have_edges), extra_links=len(have_edges - edges))
    out["in_step"] = not (out["missing"] or out["extra"] or out["missing_links"] or out["extra_links"])
    return out


def reset(graph: GraphStore) -> dict:
    """Empty the graph. Returns what was removed."""
    before = counts(graph)
    graph.reset()
    return {"removed": before, "graph": counts(graph)}


def reload(graph: GraphStore, s: Settings = default_settings, force: bool = False) -> dict:
    """Empty the graph and load it again from the baseline and its documents.
    Everything is checked first; on a problem GraphAdminError is raised and the
    graph is as it was."""
    try:
        base, _, _ = expected(s)                               # the baseline loads; every document is readable
    except Exception as e:
        raise GraphAdminError(f"the baseline or its documents can't be read ({e}); the graph was not changed") from e
    errors = ontology_errors(s)
    if errors and not force:
        raise GraphAdminError("the baseline fails the ontology check; the graph was not changed "
                              "(fix the baseline, or reload with --force):\n  " + "\n  ".join(errors))
    before = counts(graph)
    graph.reset()
    graph.load(base)
    trace = load_traceability(graph, base, s.documents_dir, decisions_path=s.trace_decisions_yaml)
    return {"before": before, "graph": counts(graph), "traceability": trace,
            "ontology_errors": errors, "in_step": status(graph, s)["in_step"]}


# ── Command line ─────────────────────────────────────────────────────────────

def _line(c: dict) -> str:
    labels = ", ".join(f"{n} {k}" for k, n in sorted(c["by_label"].items())) or "empty"
    return f"{c['vertices']} nodes, {c['edges']} links ({labels})"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("action", choices=["status", "reload", "reset"])
    p.add_argument("--yes", action="store_true", help="reset: really empty the graph")
    p.add_argument("--force", action="store_true", help="reload: load a baseline that fails the ontology check")


def run(args, graph: GraphStore | None = None, s: Settings | None = None) -> int:
    """`args` has action, yes, force and env. Returns the exit code."""
    if s is None:
        from esamkit.environment import load_profile, settings_for
        s = settings_for(load_profile(getattr(args, "env", None)))
    if graph is None:
        from esamkit.factory import get_graph_store
        try:
            graph = get_graph_store(s)
        except Exception as e:
            print(f"Can't open the graph store: {e}")
            return 1

    if args.action == "status":
        st = status(graph, s)
        print(f"Graph   : {_line(st['graph'])}")
        print(f"Baseline: {st['baseline']}")
        if st["problem"]:
            print(f"NOT CHECKED: {st['problem']}")
            return 1
        if st["in_step"]:
            print("In step: the graph holds exactly what the baseline and its documents say.")
            return 0
        print("OUT OF STEP with the baseline:")
        for key, what in (("missing", "in the baseline, not in the graph"), ("extra", "in the graph, not in the baseline")):
            if st[key]:
                print(f"  {len(st[key])} {what}: {', '.join(st[key][:12])}{' …' if len(st[key]) > 12 else ''}")
        if st["missing_links"] or st["extra_links"]:
            print(f"  links: {st['missing_links']} missing, {st['extra_links']} extra")
        print("Fix: python -m crew.main graph reload")
        return 1

    if args.action == "reset":
        if not args.yes:
            print(f"The graph holds {_line(counts(graph))}.\n"
                  "reset empties it and leaves it empty: the Cockpit, questions and the pipelines have nothing to work "
                  "with until the next reload.\nTo do that, add --yes. To rebuild it from the baseline: graph reload")
            return 2
        res = reset(graph)
        print(f"Graph reset: removed {_line(res['removed'])}. It is now empty.\n"
              "Load it again with: python -m crew.main graph reload")
        return 0

    try:
        res = reload(graph, s, force=args.force)
    except GraphAdminError as e:
        print(f"NOT RELOADED: {e}")
        return 1
    return _report_reload(res)


def _report_reload(res: dict) -> int:
    print(f"Before : {_line(res['before'])}")
    print(f"After  : {_line(res['graph'])}")
    t = res["traceability"]
    print(f"Traceability (from the documents): {t['requirements']} requirements "
          f"({t['system_requirements']} system, {t['software_requirements']} software), {t['test_cases']} test cases, "
          f"{t['verifies']} verifies links, {t['traces']} software requirements that trace to system requirements (TRACES_TO links), "
          f"{t.get('sourced', 0)} links to source documents")
    for miss in t.get("sources_not_in_graph") or []:
        print(f"  not linked: {miss['requirement']} traces to {miss['cites']}, which is not a document in the baseline")
    for u in t["unresolved"]:
        print(f"  ! {u['test_case']} verifies {u['cites']}, which no SRS defines")
    if res["ontology_errors"]:
        print(f"Loaded with --force despite {len(res['ontology_errors'])} ontology error(s):")
        for e in res["ontology_errors"]:
            print(f"  {e}")
    print("Graph reloaded from the baseline." if res["in_step"] else "Reloaded, but the graph still differs from the baseline: run graph status.")
    return 0 if res["in_step"] else 1


def after_edit(args, s: Settings, graph: GraphStore | None = None, what: str = "baseline") -> int:
    """After a command changed the baseline or the ontology: reload the graph from them, so it is never left
    out of step. Not done with --no-reload-graph or ESAM_GRAPH_AUTO_RELOAD=0 (--reload-graph still asks for it).
    A graph store that can't be reached is said and is not an error of the edit; a reload that is refused is."""
    todo = "To bring it in step: python -m crew.main graph reload"
    if getattr(args, "no_reload_graph", False) or not (s.graph_auto_reload or getattr(args, "reload_graph", False)):
        why = "--no-reload-graph" if getattr(args, "no_reload_graph", False) else "ESAM_GRAPH_AUTO_RELOAD=0"
        print(f"The graph was not reloaded ({why}). {todo}")
        return 0
    try:
        if graph is None:
            from esamkit.factory import get_graph_store
            graph = get_graph_store(s)
        res = reload(graph, s)
    except GraphAdminError as e:
        print(f"\nGraph: NOT RELOADED after the change to the {what}: {e}\n{todo}")
        return 1
    except Exception as e:
        print(f"\nGraph: NOT RELOADED: the graph store can't be reached ({type(e).__name__}: {e}).\n"
              f"The {what} was changed; the graph still holds what it held before. When the store is up: "
              "python -m crew.main graph reload")
        return 0
    print(f"\nGraph (reloaded automatically after the change to the {what}):")
    return _report_reload(res)


def main() -> None:
    ap = argparse.ArgumentParser(description="Reload or reset the ESAM graph")
    add_arguments(ap)
    ap.add_argument("--env", default=None, help="environment profile (default: ESAM_ENV or local)")
    sys.exit(run(ap.parse_args()))


if __name__ == "__main__":
    main()
