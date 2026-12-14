"""Suggested traces as a job: a `traces` task makes the suggestions, an SE confirms or rejects each one,
and any decision can be taken back (esamkit/trace_work.py). The command line, the task list and the
Cockpit share this module. No database, no agent: the graph and the embedding model are stand-ins."""

import dataclasses
import json

import pytest

from esamkit import tasks, trace_decisions as td, trace_work
from esamkit.baseline import load_baseline
from esamkit.config import PROJECT_ROOT, settings
from esamkit.traceability import load_traceability
from test_trace_suggestions import Graph, args, embed

PAGE = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    base = load_baseline(settings.baseline_yaml)
    graph = Graph(list(base.vertices))
    graph.edges = list(base.edges)
    load_traceability(graph, base, settings.documents_dir)
    monkeypatch.setattr(trace_work, "SUGGESTIONS", tmp_path / "suggestions.json")
    return graph, dataclasses.replace(settings, trace_decisions_yaml=tmp_path / "decisions.yaml")


def link(graph, child, parent):
    return [e for e in graph.edges if (e.from_eid, e.to_eid, e.type) == (child, parent, "TRACES_TO")]


def test_traces_is_a_kind_of_task_and_the_worker_makes_the_suggestions(bench):
    graph, s = bench
    assert "traces" in tasks.KINDS
    out = trace_work.run_task({"only": "", "k": 3, "min_score": 0.0}, graph, s, embed)
    saved = trace_work.saved()
    assert out["ok"] and out["run_id"] == "" and saved and out["result"] == {
        "requirements": len(saved), "candidates": sum(len(x["candidates"]) for x in saved), "only": ""}
    assert out["outcome"].startswith(f"{len(saved)} requirement(s) with no parent have suggestions") and "Cockpit" in out["outcome"]
    assert all(x["document"] for x in saved)                       # each says which document its requirement is in
    assert not any(e.props.get("origin") == "se_decision" for e in graph.edges if e.type == "TRACES_TO")   # nothing was linked
    # kept to one document
    one = saved[0]["document"]
    out = trace_work.run_task({"only": one, "min_score": 0.0}, graph, s, embed)
    assert {x["document"] for x in trace_work.saved()} == {one} and f" in {one} " in out["outcome"]
    # an empty graph is said, not an error
    assert trace_work.run_task({}, Graph([]), s, embed)["ok"] is False


def test_confirm_then_undo_puts_the_graph_back(bench):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    x = trace_work.saved()[0]
    child, parent = x["requirement"], x["candidates"][0]["parent"]
    before = len([e for e in graph.edges if e.type == "TRACES_TO"])

    got = trace_work.decide(graph, s, child, parent, td.CONFIRMED, "ana", "same timing")
    assert (got["decision"], got["by"], got["note"], got["document"]) == ("confirmed", "ana", "same timing", x["document"])
    assert len(link(graph, child, parent)) == 1 and link(graph, child, parent)[0].props["origin"] == "se_decision"

    res = trace_work.undo(graph, s, child, parent, "ben")
    assert res["undone"]["decision"] == "confirmed" and res["effect"] == "the trace was removed from the graph"
    assert link(graph, child, parent) == [] and len([e for e in graph.edges if e.type == "TRACES_TO"]) == before
    assert td.load(s.trace_decisions_yaml) == []                   # no decision stands
    kept = td.undone(s.trace_decisions_yaml)                       # and what was taken back is on record
    assert [(d["requirement"], d["parent"], d["decision"], d["by"], d["undone_by"]) for d in kept] == [(child, parent, "confirmed", "ana", "ben")]
    with pytest.raises(LookupError, match="no decision stands"):
        trace_work.undo(graph, s, child, parent, "ben")            # once only
    # the pair is free again: it can be confirmed anew, and the record of the undo survives that
    trace_work.decide(graph, s, child, parent, td.CONFIRMED, "ana")
    assert len(link(graph, child, parent)) == 1 and len(td.undone(s.trace_decisions_yaml)) == 1


def test_reject_then_undo_lets_the_pair_be_suggested_again(bench):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    x = trace_work.saved()[0]
    child, parent = x["requirement"], x["candidates"][0]["parent"]
    trace_work.decide(graph, s, child, parent, td.REJECTED, "ana", "other system")
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    assert parent not in [c["parent"] for y in trace_work.saved() if y["requirement"] == child for c in y["candidates"]]
    res = trace_work.undo(graph, s, child, parent, "ana")
    assert "can be suggested again" in res["effect"] and link(graph, child, parent) == []
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    assert parent in [c["parent"] for y in trace_work.saved() if y["requirement"] == child for c in y["candidates"]]


def test_a_decision_that_cannot_stand_is_refused_with_the_reason(bench):
    graph, s = bench
    reqs = trace_work.requirements_in(graph)
    software = sorted(i for i, p in reqs.items() if p["level"] == "software")
    system = sorted(i for i, p in reqs.items() if p["level"] == "system")
    with pytest.raises(ValueError, match="not a level above"):
        trace_work.decide(graph, s, software[0], software[1], td.CONFIRMED, "ana")
    with pytest.raises(ValueError, match="is not a requirement in the graph"):
        trace_work.decide(graph, s, "SW-SRS-NOPE-010", system[0], td.CONFIRMED, "ana")
    with pytest.raises(ValueError, match="say who decides"):
        trace_work.decide(graph, s, software[0], system[0], td.CONFIRMED, "  ")
    with pytest.raises(ValueError, match="decision must be"):
        trace_work.decide(graph, s, software[0], system[0], "maybe", "ana")
    assert td.load(s.trace_decisions_yaml) == []


def test_the_overview_the_cockpit_draws(bench):
    graph, s = bench
    assert trace_work.overview(s) == {"made_at": None, "suggestions": [], "open": 0, "decisions": [], "undone": 0}
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    saved = trace_work.saved()
    first, second = saved[0], saved[1]
    trace_work.decide(graph, s, first["requirement"], first["candidates"][0]["parent"], td.CONFIRMED, "ana", "same timing")
    trace_work.decide(graph, s, second["requirement"], second["candidates"][0]["parent"], td.REJECTED, "ana")
    o = trace_work.overview(s)
    by = {x["requirement"]: x for x in o["suggestions"]}
    one, two = by[first["requirement"]], by[second["requirement"]]
    assert one["candidates"][0]["decision"] == "confirmed" and one["confirmed"] == [first["candidates"][0]["parent"]] and not one["open"]
    assert two["candidates"][0]["decision"] == "rejected" and two["open"] == (len(two["candidates"]) > 1)
    assert o["open"] == sum(x["open"] for x in o["suggestions"]) and o["made_at"]
    assert [(d["decision"], d["by"]) for d in o["decisions"]] and {d["decision"] for d in o["decisions"]} == {"confirmed", "rejected"}
    assert next(d for d in o["decisions"] if d["decision"] == "confirmed")["note"] == "same timing"
    json.dumps(o)                                                  # it is sent as it is


def test_the_command_line_can_undo_too(bench, capsys, monkeypatch):
    from crew import traces_admin
    graph, s = bench
    monkeypatch.setattr(traces_admin, "SUGGESTIONS", trace_work.SUGGESTIONS)
    traces_admin.run(args("suggest", min_score=0.0), graph, s, embed=embed)
    x = trace_work.saved()[0]
    child, parent = x["requirement"], x["candidates"][0]["parent"]
    assert traces_admin.run(args("confirm", child, parent), graph, s) == 0 and len(link(graph, child, parent)) == 1
    assert f"To take it back: python -m crew.main traces undo {child} {parent}" in capsys.readouterr().out
    assert traces_admin.run(args("undo", child, parent), graph, s) == 0 and link(graph, child, parent) == []
    assert "Undone:" in capsys.readouterr().out
    assert traces_admin.run(args("undo", child, parent), graph, s) == 1 and "Nothing to undo" in capsys.readouterr().out


def test_the_cockpit_offers_the_job_and_the_decisions():
    assert '<option value="traces">Suggest traces for requirements with no parent</option>' in PAGE
    assert 'traces: "Suggest traces"' in PAGE and "function renderTraces()" in PAGE and 'id="traces"' in PAGE
    assert 'post("api/traces/decide"' in PAGE and 'post("api/traces/undo"' in PAGE
    assert 'button("Confirm", ".primary", c, "confirmed"), button("Reject", ".danger", c, "rejected")' in PAGE and 'button("Undo", "", c, "undo")' in PAGE
    app = (PROJECT_ROOT / "cockpit" / "app.py").read_text()
    assert '@app.post("/api/traces/decide")' in app and '@app.post("/api/traces/undo")' in app and 'elif kind == "traces":' in app
    main = (PROJECT_ROOT / "crew" / "main.py").read_text()
    assert '"traces": _suggest_traces' in main


def test_a_decision_made_elsewhere_refreshes_the_tab(bench):
    from cockpit import version
    graph, s = bench
    before = version._traces(s)
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    made = version._traces(s)
    x = trace_work.saved()[0]
    trace_work.decide(graph, s, x["requirement"], x["candidates"][0]["parent"], td.CONFIRMED, "ana")
    assert len({before, made, version._traces(s)}) == 3            # each step changes what the page watches
    assert '"traces": _traces(s)' in (PROJECT_ROOT / "cockpit" / "version.py").read_text()
