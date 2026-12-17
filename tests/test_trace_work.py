"""Suggested traces as a job: a `traces` task makes the suggestions, an SE confirms or rejects each one,
and any decision can be taken back (esamkit/trace_work.py). The command line, the task list and the
Cockpit share this module. No database, no agent: the graph and the embedding model are stand-ins."""

import dataclasses
import json

import pytest

from esamkit import task_output, tasks, trace_decisions as td, trace_work
from esamkit.baseline import load_baseline
from esamkit.config import PROJECT_ROOT, settings
from esamkit.traceability import load_traceability
from crew.traces_admin import run
from test_trace_suggestions import Graph, args, embed

PAGE = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    base = load_baseline(settings.baseline_yaml)
    graph = Graph(list(base.vertices))
    graph.edges = list(base.edges)
    load_traceability(graph, base, settings.documents_dir)
    monkeypatch.setattr(trace_work, "SUGGESTIONS", tmp_path / "suggestions.json")
    monkeypatch.setattr(trace_work, "PREVIEW", tmp_path / "autolink_preview.json")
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
    empty = trace_work.overview(s)
    assert {k: empty[k] for k in ("made_at", "suggestions", "open", "decisions", "undone", "batches", "preview", "linked_automatically")} == {
        "made_at": None, "suggestions": [], "open": 0, "decisions": [], "undone": 0, "batches": [], "preview": None, "linked_automatically": 0}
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


# ── Linking automatically ────────────────────────────────────────────────────

def clear(graph):
    """A stand-in embedder under which every untraced requirement has one candidate far ahead of the rest:
    its text is given the same vector as one system requirement of its own branch."""
    reqs = trace_work.requirements_in(graph)
    above = trace_work.branches(graph)
    system = sorted(i for i, p in reqs.items() if p["level"] == "system")
    axis = {u: n for n, u in enumerate(system)}

    def target(i):
        mine = reqs[i].get("subsystem")
        return next((u for u in system if reqs[u].get("subsystem") in above.get(mine, ())), system[0])
    by_text = {reqs[i]["text"]: (axis[i] if i in axis else axis[target(i)], i in axis) for i in reqs}

    def embed_(texts):
        out = []
        for t in texts:
            k, is_parent = by_text[t]
            v = [0.02] * len(system)
            v[k] = 1.0
            out.append(v)
        return out
    return embed_, target


def test_clear_cases_are_linked_as_one_batch_and_count_as_traces(bench):
    graph, s = bench
    embed_, target = clear(graph)
    untraced = [x["requirement"] for x in trace_work._ranked(trace_work.requirements_in(graph), s, embed_, None, set())]
    assert untraced
    res = trace_work.auto_link(graph, s, embed_, "loose", by="T. Witt")
    assert res["linked"] == len(untraced) and res["left"] == 0 and res["batch"].startswith("auto-") and not res["dry_run"]
    for x in res["links"]:
        made = link(graph, x["requirement"], x["parent"])
        assert x["parent"] == target(x["requirement"]) and len(made) == 1
        assert made[0].props["origin"] == "auto" and made[0].props["batch"] == res["batch"]       # a link, marked as automatic
    props = trace_work.requirements_in(graph)[untraced[0]]
    assert props["traces_linked_automatically"] and not props.get("traces_confirmed_by_se")
    from esamkit.traceability import without_parent
    assert not set(untraced) & set(without_parent(trace_work.requirements_in(graph)))             # they count: no longer untraced
    d = td.load(s.trace_decisions_yaml)[0]
    assert (d["decision"], d["origin"], d["batch"], d["rule"], d["by"]) == ("confirmed", "auto", res["batch"], "loose", "T. Witt")
    assert d["note"].startswith("linked automatically (loose): score ")
    assert trace_work.batches(s) == [{"batch": res["batch"], "kind": "auto", "decision": "confirmed", "at": d["at"], "by": "T. Witt", "level": "loose",
                                      "linked": len(untraced), "standing": len(untraced)}]
    assert "linked automatically (loose), batch " + res["batch"] in trace_work.describe(res)


def test_a_whole_batch_can_be_undone_and_so_can_one_link(bench):
    graph, s = bench
    embed_, _ = clear(graph)
    before = {(e.from_eid, e.to_eid) for e in graph.edges if e.type == "TRACES_TO"}
    res = trace_work.auto_link(graph, s, embed_, "loose", by="T. Witt")
    assert res["linked"] >= 2
    one = res["links"][0]
    trace_work.undo(graph, s, one["requirement"], one["parent"], "ana")                        # a single link
    assert link(graph, one["requirement"], one["parent"]) == []
    assert trace_work.batches(s)[0]["standing"] == res["linked"] - 1 and trace_work.batches(s)[0]["linked"] == res["linked"]
    # an SE confirms one of them: it is the SE's now, and undoing the batch leaves it alone
    kept = res["links"][1]
    trace_work.decide(graph, s, kept["requirement"], kept["parent"], td.CONFIRMED, "ana", "checked")
    out = trace_work.undo_batch(graph, s, res["batch"], "ana")
    assert out["undone"] == res["linked"] - 2
    assert {(e.from_eid, e.to_eid) for e in graph.edges if e.type == "TRACES_TO"} == before | {(kept["requirement"], kept["parent"])}
    assert link(graph, kept["requirement"], kept["parent"])[0].props["origin"] == "se_decision"
    assert trace_work.batches(s)[0]["standing"] == 0
    with pytest.raises(LookupError, match="no link of batch"):
        trace_work.undo_batch(graph, s, res["batch"], "ana")
    # after the undo the requirements are untraced again and can be linked anew
    again = trace_work.auto_link(graph, s, embed_, "loose", by="T. Witt")
    assert again["linked"] == res["linked"] - 1


def test_what_is_not_clear_is_left_for_an_se(bench):
    graph, s = bench
    reqs = trace_work.requirements_in(graph)
    res = trace_work.auto_link(graph, s, embed, "standard", by="T. Witt")                      # a model that cannot tell them apart
    assert res["linked"] == 0 and res["batch"] is None and res["left"] == res["untraced"] > 0
    assert td.load(s.trace_decisions_yaml) == [] and not any(e.props.get("origin") == "auto" for e in graph.edges)
    assert all(x["why_not"] for x in res["left_examples"])
    assert "no requirement was clear enough to link automatically (standard)" in trace_work.describe(res)
    # each condition is one that can fail
    found = [{"requirement": "A", "candidates": [{"parent": "P", "score": 0.9, "reasons": ["similar wording (0.90)", "both state 15 ms"]},
                                                 {"parent": "Q", "score": 0.3, "reasons": []}]}]
    assert trace_work.pick(found, trace_work.RULES["strict"])[0][0]["parent"] == "P"
    for change, why in (({"score": 0.65}, "under 0.70"), ({"second": 0.8}, "ahead of the next"), ({"reasons": ["similar wording (0.90)", "shared terms: brake"]}, "share no number")):
        f = [{"requirement": "A", "candidates": [{**found[0]["candidates"][0], **{k: v for k, v in change.items() if k != "second"}},
                                                 {"parent": "Q", "score": change.get("second", 0.3), "reasons": []}]}]
        links, rest = trace_work.pick(f, trace_work.RULES["strict"])
        assert links == [] and why in rest[0]["why_not"][0]
    assert trace_work.pick([{"requirement": "A", "candidates": [{"parent": "P", "score": 0.55, "reasons": ["similar wording (0.55)"]}]}],
                           trace_work.RULES["loose"])[0]                                        # loose asks for no shared fact
    with pytest.raises(ValueError, match="one of strict, standard, loose"):
        trace_work.rule_of("reckless")
    assert reqs


def test_a_preview_links_nothing_and_measures_the_rule_on_this_baseline(bench):
    graph, s = bench
    embed_, _ = clear(graph)
    edges = len(graph.edges)
    res = trace_work.auto_link(graph, s, embed_, "loose", dry_run=True)
    assert res["dry_run"] and res["linked"] > 0 and res["batch"] is None
    assert len(graph.edges) == edges and td.load(s.trace_decisions_yaml) == []               # nothing was linked
    assert trace_work.preview()["linked"] == res["linked"] and trace_work.overview(s)["preview"]["level"] == "loose"
    assert trace_work.describe(res).startswith(f"PREVIEW (loose): {res['linked']} of {res['untraced']}") and "Nothing was linked." in trace_work.describe(res)
    # the measurement hides the parents the documents state and sees whether the rule finds them again
    m = res["measured"]
    assert m["tested"] >= 10 and m["linked"] <= m["tested"] and m["right"] <= m["linked"]
    assert m["precision"] == round(m["right"] / m["linked"], 3) and m["reach"] == round(m["linked"] / m["tested"], 3)
    assert f"the same rule links {m['linked']} and {m['right']} of those are the stated parent" in trace_work.describe(res)
    # links made by a decision are not counted as "stated by a document"
    trace_work.auto_link(graph, s, embed_, "loose", by="T. Witt")
    assert trace_work.measure(trace_work.requirements_in(graph), embed_, trace_work.RULES["loose"], trace_work.branches(graph))["tested"] == m["tested"]


def test_autolink_is_a_kind_of_task(bench):
    graph, s = bench
    embed_, _ = clear(graph)
    assert "autolink" in tasks.KINDS
    out = trace_work.run_autolink_task({"only": "", "level": "loose", "preview": True}, graph, s, embed_, by="T. Witt")
    assert out["ok"] and out["outcome"].startswith("PREVIEW (loose)") and out["result"]["dry_run"] and out["result"]["batch"] is None
    out = trace_work.run_autolink_task({"only": "", "level": "loose", "preview": False}, graph, s, embed_, by="T. Witt")
    assert out["ok"] and out["result"]["batch"] and out["result"]["linked"] > 0 and "To take the batch back" in out["outcome"]
    assert trace_work.saved() == []                                    # the suggestions were refreshed: nothing is left to decide
    trace_work.undo_batch(graph, s, out["result"]["batch"], "T. Witt")
    with pytest.raises(ValueError, match="say who starts"):
        trace_work.auto_link(graph, s, embed_, "loose", by=" ")     # a batch is always under a name


def test_the_command_line_links_and_undoes_a_batch(bench, capsys, monkeypatch):
    from crew import traces_admin
    graph, s = bench
    embed_, _ = clear(graph)
    a = args("autolink")
    a.level, a.dry_run = "loose", True
    assert traces_admin.run(a, graph, s, embed=embed_) == 0
    out = capsys.readouterr().out
    assert "Rule (loose): score at least 0.50, at least 0.05 ahead of the next candidate." in out and "PREVIEW" in out
    a.dry_run = False
    assert traces_admin.run(a, graph, s, embed=embed_) == 0
    batch = trace_work.batches(s)[0]["batch"]
    assert f"batch {batch}" in capsys.readouterr().out
    assert traces_admin.run(args("decisions"), graph, s) == 0 and f"[{batch}]" in capsys.readouterr().out
    assert traces_admin.run(args("undo-batch", batch), graph, s) == 0 and "Undone: batch" in capsys.readouterr().out
    assert traces_admin.run(args("undo-batch", batch), graph, s) == 1


def test_the_branch_of_the_baseline_counts_as_a_shared_fact(bench):
    graph, s = bench
    above, reqs = trace_work.branches(graph), trace_work.requirements_in(graph)
    assert above["SUB-BRK-ECU"] == {"SYS-SUSP"} and "VAR-001" not in above["SUB-BRK-ECU"]      # the variant holds everything: it says nothing
    brake = next(i for i, p in reqs.items() if p["level"] == "software" and p["subsystem"] == "SUB-BRK-ECU")
    cluster = next(i for i, p in reqs.items() if p["level"] == "software" and p["subsystem"] != "SUB-BRK-ECU"
                   and "SYS-SUSP" not in above.get(p["subsystem"], ()))
    parent = next(i for i, p in reqs.items() if p["level"] == "system" and p["subsystem"] == "SYS-SUSP")
    found = [{"requirement": r, "candidates": [{"parent": parent, "score": 0.9, "reasons": ["similar wording (0.90)"]}]} for r in (brake, cluster)]
    links, rest = trace_work.pick(found, trace_work.RULES["standard"], reqs, above)
    assert [x["requirement"] for x in links] == [brake] and links[0]["evidence"] == [f"SUB-BRK-ECU is part of SYS-SUSP, which {parent} is allocated to"]
    assert [x["requirement"] for x in rest] == [cluster] and "no branch of the baseline" in rest[0]["why_not"][0]   # another system's requirement: not linked unasked


def test_the_cockpit_offers_automatic_linking_and_batch_undo():
    assert '<option value="autolink">Link requirements automatically (clear cases)</option>' in PAGE
    assert '<option value="autolink-preview">Preview automatic linking (links nothing)</option>' in PAGE and 'id="tf-level"' in PAGE
    assert 'post("api/traces/decide-many"' in PAGE and "traceGone.add(x.requirement)" in PAGE and 'id: "trace-all"' in PAGE
    assert 'post("api/traces/undo-batch", { batch: x.batch, by })' in PAGE and "`Undo batch (${b.standing})`" in PAGE
    assert '"linked automatically"' in PAGE and "Preview of automatic linking" in PAGE
    app = (PROJECT_ROOT / "cockpit" / "app.py").read_text()
    assert '@app.post("/api/traces/undo-batch")' in app and 'elif kind == "autolink":' in app
    assert '"autolink": lambda t: _suggest_traces(t, auto=True)' in (PROJECT_ROOT / "crew" / "main.py").read_text()


# ── A large baseline: a view of the suggestions, and many decided at once ──

def test_the_overview_is_a_view_with_counts(bench):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    found = trace_work.saved()
    doc = found[0]["document"]
    in_doc = [x for x in found if x["document"] == doc]
    o = trace_work.overview(s, document=doc, limit=1)
    assert (o["total"], o["open"], o["matching"], o["decided"]) == (len(found), len(found), len(in_doc), 0)
    assert [x["requirement"] for x in o["suggestions"]] == [in_doc[0]["requirement"]]            # one page of it, best first
    assert {d["document"]: d["open"] for d in o["documents"]}[doc] == len(in_doc) and o["view"]["document"] == doc
    top = found[0]["candidates"][0]["score"]
    assert trace_work.overview(s, min_score=top)["matching"] == sum(x["candidates"][0]["score"] >= top for x in found)
    # a rejected best candidate: the next one is what counts for the score
    x = found[0]
    trace_work.decide(graph, s, x["requirement"], x["candidates"][0]["parent"], td.REJECTED, "ana")
    assert trace_work.overview(s, min_score=top)["matching"] == sum(y["candidates"][0]["score"] >= top for y in found[1:])
    o = trace_work.overview(s, decisions=0)
    assert o["decisions"] == [] and o["decisions_total"] == 1 and o["open"] == len(found)


def test_many_are_confirmed_at_once_as_a_batch_that_can_be_taken_back(bench):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    found = trace_work.saved()
    doc = found[0]["document"]
    in_doc = [x for x in found if x["document"] == doc]
    with pytest.raises(ValueError, match="say who decides"):
        trace_work.decide_many(graph, s, td.CONFIRMED, " ", document=doc)
    with pytest.raises(ValueError, match="no suggestion matches"):
        trace_work.decide_many(graph, s, td.CONFIRMED, "ana", min_score=2.0)
    res = trace_work.decide_many(graph, s, td.CONFIRMED, "ana", document=doc)
    assert res["decided"] == len(in_doc) and res["batch"].startswith("bulk-") and res["documents"] == [doc]
    made = td.load(s.trace_decisions_yaml)
    assert {(d["requirement"], d["parent"]) for d in made} == {(x["requirement"], x["candidates"][0]["parent"]) for x in in_doc}
    assert all((d["decision"], d["by"], d["batch"], d["origin"]) == ("confirmed", "ana", res["batch"], "bulk") for d in made)
    assert all(link(graph, d["requirement"], d["parent"])[0].props["origin"] == "se_decision" for d in made)   # an SE's, not automatic
    assert trace_work.overview(s)["open"] == len(found) - len(in_doc)
    assert trace_work.batches(s)[0] | {"at": ""} == {"batch": res["batch"], "kind": "bulk", "decision": "confirmed", "at": "", "by": "ana",
                                                     "level": "", "linked": len(in_doc), "standing": len(in_doc)}
    back = trace_work.undo_batch(graph, s, res["batch"], "ben")
    assert back["undone"] == len(in_doc) and not td.load(s.trace_decisions_yaml) and not any(link(graph, d["requirement"], d["parent"]) for d in made)
    assert trace_work.overview(s)["open"] == len(found)


def test_none_of_these_rejects_every_candidate_of_one_requirement(bench):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    x = trace_work.saved()[0]
    pairs = [[x["requirement"], c["parent"]] for c in x["candidates"]]
    res = trace_work.decide_many(graph, s, td.REJECTED, "ana", "none fits", pairs=pairs)
    assert res["batch"] is None and res["decided"] == len(pairs)
    assert all((d["decision"], d["note"], d.get("batch")) == ("rejected", "none fits", None) for d in td.load(s.trace_decisions_yaml))
    o = trace_work.overview(s)
    assert x["requirement"] not in [y["requirement"] for y in o["suggestions"] if y["open"]] and o["decided"] == 1 and not trace_work.batches(s)
    with pytest.raises(ValueError, match="not a requirement in the graph"):
        trace_work.decide_many(graph, s, td.REJECTED, "ana", pairs=[["SW-SRS-NO-010", pairs[0][1]]])


def test_the_command_line_confirms_many(bench, capsys, monkeypatch):
    from crew import traces_admin
    graph, s = bench
    monkeypatch.setattr(traces_admin, "SUGGESTIONS", trace_work.SUGGESTIONS)
    assert run(args("suggest", min_score=0.0), graph, s, embed) == 0
    doc = trace_work.saved()[0]["document"]
    n = sum(x["document"] == doc for x in trace_work.saved())
    assert run(args("confirm-all", only=doc, min_score=0.0, by="ana"), graph, s, embed) == 0
    out = capsys.readouterr().out
    assert f"the best suggestion of {n} requirement(s) ({doc}, score 0.00 or more), batch bulk-" in out and "traces undo-batch bulk-" in out
    assert len(td.load(s.trace_decisions_yaml)) == n
    assert run(args("confirm-all", only=doc, min_score=0.0, by="ana"), graph, s, embed) == 1      # nothing left there


def test_ranking_in_blocks_gives_what_ranking_one_by_one_gave(monkeypatch):
    import numpy as np
    from esamkit import trace_suggestions as ts
    rng = np.random.default_rng(3)
    reqs = {f"SYS-SSDD-A-{n:03d}": {"level": "system", "text": f"parent {n}"} for n in range(10, 50)}
    reqs |= {f"SW-SRS-A-{n:03d}": {"level": "software", "text": f"child {n}", "traces_to": []} for n in range(10, 40)}
    vec = {p["text"]: rng.standard_normal(16) for p in reqs.values()}
    fake = lambda texts: [vec[t] for t in texts]  # noqa: E731
    rejected = {("SW-SRS-A-010", "SYS-SSDD-A-011"), ("SW-SRS-A-010", "SYS-SSDD-A-020")}
    monkeypatch.setattr(ts, "_BLOCK", 7)                       # several blocks
    got = ts.suggest(reqs, fake, rejected=rejected, k=3, min_score=-1.0)
    unit = lambda v: v / np.linalg.norm(v)  # noqa: E731
    for x in got:
        want = sorted(((float(unit(vec[x["text"]]) @ unit(vec[p["text"]])), i) for i, p in reqs.items()
                       if p["level"] == "system" and (x["requirement"], i) not in rejected), key=lambda t: (-t[0], t[1]))[:3]
        assert [c["parent"] for c in x["candidates"]] == [i for _, i in want]
    assert len(got) == 30 and got == sorted(got, key=lambda x: (-x["candidates"][0]["score"], x["requirement"]))


def test_the_model_is_asked_for_each_text_once_in_an_automatic_run(bench):
    graph, s = bench
    asked = []

    def counting(texts):
        asked.extend(texts)
        return embed(texts)
    trace_work.run_autolink_task({"level": "loose"}, graph, s, counting, by="ana")
    assert len(asked) == len(set(asked))


def test_the_decisions_file_is_read_once_per_change(tmp_path, monkeypatch):
    import yaml
    path = tmp_path / "d.yaml"
    td.record(path, "SW-SRS-A-010", "SYS-SSDD-A-010", td.CONFIRMED, "ana")
    reads = []
    real = yaml.load
    monkeypatch.setattr(td.yaml, "load", lambda *a, **k: reads.append(1) or real(*a, **k))
    first = td.load(path)
    assert td.load(path) == first and td.undone(path) == [] and len(reads) == 1
    first[0]["decision"] = "changed by the caller"              # a caller's copy: the next reader does not see it
    assert td.load(path)[0]["decision"] == td.CONFIRMED
    td.record(path, "SW-SRS-A-020", "SYS-SSDD-A-010", td.REJECTED, "ana")
    assert len(td.load(path)) == 2 and len(reads) == 2          # read again only because the file changed


# ── A confirmation is only kept when its link is in the graph ──

def test_a_confirmation_is_checked_against_the_graph(bench, monkeypatch):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    x = trace_work.saved()[0]
    child, parent = x["requirement"], x["candidates"][0]["parent"]
    got = trace_work.decide(graph, s, child, parent, td.CONFIRMED, "ana")
    assert got["linked"] is True and link(graph, child, parent)
    trace_work.undo(graph, s, child, parent, "ana")
    # the rebuild does not make the link: the confirmation is not kept, and the caller is told
    monkeypatch.setattr(trace_work, "_rebuild", lambda *a, **k: {"traces": 0})
    with pytest.raises(ValueError, match=f"not linked: the rebuild of {x['document']} did not make the link from {child} to {parent}. The confirmation was not kept"):
        trace_work.decide(graph, s, child, parent, td.CONFIRMED, "ana")
    assert td.load(s.trace_decisions_yaml) == [] and trace_work.overview(s)["open"] == len(trace_work.saved())
    assert len(td.undone(s.trace_decisions_yaml)) == 1               # only the undo above: a dropped confirmation leaves no record
    # a rejection makes no link and needs none
    assert trace_work.decide(graph, s, child, parent, td.REJECTED, "ana")["linked"] is False


def test_a_requirement_whose_document_cannot_be_rebuilt_is_not_confirmed(bench):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    x = trace_work.saved()[0]
    child, parent = x["requirement"], x["candidates"][0]["parent"]
    before = graph.snapshot()
    for document, why in (("SRS-GONE-001", "is not in the baseline"), (None, "does not say which document it is from")):
        graph.vertices[child].props["source_artifact"] = document
        with pytest.raises(ValueError, match=f"not linked: .*{why}.*Nothing was recorded"):
            trace_work.decide(graph, s, child, parent, td.CONFIRMED, "ana")
        assert td.load(s.trace_decisions_yaml) == [] and child in graph.vertices      # nothing recorded, nothing rebuilt away
    graph.vertices[child].props["source_artifact"] = x["document"]
    assert graph.snapshot() == before
    gone = dataclasses.replace(s, documents_dir=s.documents_dir / "nowhere")
    with pytest.raises(ValueError, match="not linked: the file of .* is not in nowhere/"):
        trace_work.decide(graph, gone, child, parent, td.CONFIRMED, "ana")
    assert child in graph.vertices


def test_of_many_confirmed_only_the_linked_are_kept(bench, monkeypatch):
    graph, s = bench
    trace_work.run_task({"min_score": 0.0}, graph, s, embed)
    found = trace_work.saved()
    lost = found[0]
    real = trace_work._in_graph
    monkeypatch.setattr(trace_work, "_in_graph", lambda g: ({p for p in real(g)[0] if p[0] != lost["requirement"]}, real(g)[1]))
    res = trace_work.decide_many(graph, s, td.CONFIRMED, "ana")
    assert (res["decided"], res["linked"], res["not_linked"]) == (len(found) - 1, len(found) - 1, 1)
    assert res["not_linked_examples"][0]["requirement"] == lost["requirement"] and "did not make the link" in res["not_linked_examples"][0]["why"]
    kept = {d["requirement"] for d in td.load(s.trace_decisions_yaml)}
    assert lost["requirement"] not in kept and len(kept) == len(found) - 1
    o = trace_work.overview(s)
    assert o["open"] == 1 and [y["requirement"] for y in o["suggestions"] if y["open"]] == [lost["requirement"]]   # still to decide
    # the automatic run says so too
    trace_work.undo_batch(graph, s, res["batch"], "ana")
    out = trace_work.run_autolink_task({"level": "loose"}, graph, s, embed, by="ana")
    assert out["result"]["linked"] == len(found) - 1 and "1 more passed the rule but could not be linked and were left undecided" in out["outcome"]
    assert lost["requirement"] not in {d["requirement"] for d in td.load(s.trace_decisions_yaml)}


def test_the_autolink_command_does_what_the_cockpits_task_does(bench, capsys, monkeypatch):
    from crew import traces_admin

    def left_by(how) -> tuple:
        graph, s = bench
        for f in (trace_work.SUGGESTIONS, trace_work.PREVIEW, s.trace_decisions_yaml):
            f.unlink(missing_ok=True)
        load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, decisions_path=s.trace_decisions_yaml)
        trace_work.run_task({"min_score": 0.0}, graph, s, embed)
        how(graph, s)
        made = [{k: d.get(k) for k in ("requirement", "parent", "decision", "by", "origin", "rule", "score", "note")} for d in td.load(s.trace_decisions_yaml)]
        links = sorted((e.from_eid, e.to_eid, e.props.get("origin")) for e in graph.edges if e.type == "TRACES_TO")
        return made, links, trace_work.saved(), trace_work.overview(s)["open"]

    monkeypatch.setattr(traces_admin, "SUGGESTIONS", trace_work.SUGGESTIONS)
    a = args("autolink", by="ana")
    a.level, a.dry_run = "loose", False
    by_command = left_by(lambda graph, s: run(a, graph, s, embed))
    out = capsys.readouterr().out
    by_task = left_by(lambda graph, s: trace_work.run_autolink_task({"level": "loose", "only": ""}, graph, s, embed, by="ana"))
    assert by_command == by_task and by_command[0] and by_command[2] == []          # same links, same decisions, same suggestions left
    assert "The suggestions were made again: 0 requirement(s) still have one to decide" in out
    # a preview changes nothing, from either
    a.dry_run = True
    before = left_by(lambda graph, s: None)
    assert left_by(lambda graph, s: run(a, graph, s, embed)) == before
    assert "The suggestions were made again" not in capsys.readouterr().out


# ── The commands show their work while they run ──

def test_the_commands_show_each_link_as_it_is_suggested_and_made(bench, capsys, monkeypatch):
    from crew import traces_admin
    graph, s = bench
    monkeypatch.setattr(traces_admin, "SUGGESTIONS", trace_work.SUGGESTIONS)
    assert run(args("suggest", min_score=0.0), graph, s, embed) == 0
    out = capsys.readouterr().out
    found = trace_work.saved()
    assert out.startswith("Reading the wording of ") and "with the embedding model" in out
    for x in found:                                              # each one, before the final list
        line = f"  suggest  {x['requirement']} -> {x['candidates'][0]['parent']}  {x['candidates'][0]['score']:.2f}"
        assert line in out and out.index(line) < out.index("requirement(s) with no parent. Candidates, best first")
    a = args("autolink", by="ana")
    a.level, a.dry_run = "loose", False
    assert run(a, graph, s, embed) == 0
    out = capsys.readouterr().out
    made = td.load(s.trace_decisions_yaml)
    order = ["Rule (loose)", "Reading the wording", "Choosing among", f"  link     {made[0]['requirement']} -> {made[0]['parent']}",
             f"{len(made)} pass the rule", "Recording", "Making the links: rebuilding the traces of", f"Checked in the graph: {len(made)} of {len(made)} link(s) made.",
             "Making the suggestions again", "linked automatically (loose)"]
    assert [out.index(x) for x in order] == sorted(out.index(x) for x in order)
    assert all(f"  link     {d['requirement']} -> {d['parent']}  {d['score']:.2f}  (+" in out for d in made)
    # a preview says so on each line; --quiet shows the result only
    trace_work.undo_batch(graph, s, made[0]["batch"], "ana")
    a.dry_run = True
    run(a, graph, s, embed)
    out = capsys.readouterr().out
    assert f"  would link {made[0]['requirement']} -> {made[0]['parent']}" in out and "Recording" not in out and "Making the links" not in out
    a.dry_run, a.quiet = False, True
    run(a, graph, s, embed)
    out = capsys.readouterr().out
    assert "Reading the wording" not in out and "  link  " not in out and "linked automatically (loose)" in out
    assert f"  {made[0]['requirement']} -> {made[0]['parent']}" in out            # the short list of the result


def test_a_link_that_is_not_made_is_shown_as_such(bench, capsys, monkeypatch):
    from crew import traces_admin
    graph, s = bench
    monkeypatch.setattr(traces_admin, "SUGGESTIONS", trace_work.SUGGESTIONS)
    run(args("suggest", min_score=0.0), graph, s, embed)
    lost = trace_work.saved()[0]
    real = trace_work._in_graph
    monkeypatch.setattr(trace_work, "_in_graph", lambda g: ({p for p in real(g)[0] if p[0] != lost["requirement"]}, real(g)[1]))
    capsys.readouterr()
    assert run(args("confirm-all", min_score=0.0, by="ana"), graph, s, embed) == 0
    out = capsys.readouterr().out
    n = len(trace_work.saved())
    assert f"  confirm  {lost['requirement']} -> {lost['candidates'][0]['parent']}" in out
    assert f"  NOT made {lost['requirement']} -> {lost['candidates'][0]['parent']}: the rebuild of" in out
    assert f"Checked in the graph: {n - 1} of {n} link(s) made, 1 not made and left undecided." in out


def test_the_model_is_fed_in_steps_that_are_reported():
    said, sizes = [], []

    def model(texts):
        sizes.append(len(texts))
        return [[float(len(t))] for t in texts]
    once = trace_work.remembering(model, said.append)
    texts = [f"t{n}" for n in range(600)]
    assert once(texts + texts[:5]) == [[float(len(t))] for t in texts + texts[:5]]
    assert sizes == [256, 256, 88] and said == ["  embedded 256 of 600", "  embedded 512 of 600", "  embedded 600 of 600"]
    assert once(texts[:3]) and sizes == [256, 256, 88]           # known: not asked again


# ── What a task says while it runs is kept for the Cockpit (esamkit/task_output.py) ──

def test_an_autolink_task_says_each_link_and_ends_with_its_outcome(bench, tmp_path):
    graph, s = bench
    say = task_output.writer(3, folder=tmp_path)
    out = trace_work.run_autolink_task({"level": "loose"}, graph, s, embed, by="ana", say=say)
    lines = task_output.read(3, folder=tmp_path)["lines"]
    made = td.load(s.trace_decisions_yaml)
    assert made and all(any(x.startswith(f"  link     {d['requirement']} -> {d['parent']}") for x in lines) for d in made)
    assert lines[0].startswith("Reading the wording of ") and lines[-1] == out["outcome"]
    assert f"Checked in the graph: {len(made)} of {len(made)} link(s) made." in lines


def test_a_traces_task_says_each_suggestion(bench, tmp_path):
    graph, s = bench
    out = trace_work.run_task({"min_score": 0.0}, graph, s, embed, say=task_output.writer(4, folder=tmp_path))
    lines = task_output.read(4, folder=tmp_path)["lines"]
    assert all(any(x.startswith(f"  suggest  {y['requirement']} -> {y['candidates'][0]['parent']}") for x in lines) for y in trace_work.saved())
    assert lines[-1] == out["outcome"]
    assert trace_work.run_task({"min_score": 0.0}, graph, s, embed)["ok"]            # without `say` it runs as before
