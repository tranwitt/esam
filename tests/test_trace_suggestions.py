"""Suggested traces: ranked locally, decided by an SE, applied on every graph build.

A suggestion is never a link; a confirmed decision is a TRACES_TO link marked
origin: se_decision; a rejected pair is not suggested again."""

import argparse
import dataclasses
import json

import pytest

from crew import traces_admin
from esamkit import trace_decisions as td
from esamkit.baseline import Baseline, load_baseline
from esamkit.config import settings
from esamkit.trace_suggestions import suggest
from esamkit.traceability import extract, flow_links, load_traceability, without_parent

VOCAB = ["wheel", "lock", "brake", "pressure", "fault", "lamp", "driver", "j1939", "report", "memory"]


def embed(texts):
    """Bag of words over a small vocabulary: enough to rank like a real model."""
    return [[float(text.lower().count(w)) + 0.01 for w in VOCAB] for text in texts]


def req(text, level, subsystem="SUB-BRK-ECU", traces=None):
    return {"text": text, "level": level, "subsystem": subsystem, "traces_to": traces or []}


REQS = {
    "SYS-SSDD-SUSP-040": req("The ECU shall prevent wheel lock within 15 ms.", "system", "SYS-SUSP"),
    "SYS-SSDD-SUSP-042": req("The ECU shall report a brake fault to the driver over J1939.", "system", "SYS-SUSP"),
    "SW-SRS-BRK-011": req("The software shall release brake pressure on a wheel within 15 ms of wheel lock.", "software"),
    "SW-SRS-BRK-031": req("The software shall light the fault lamp for the driver.", "software"),
    "SW-SRS-BRK-030": req("The software shall report faults on J1939.", "software", traces=["SYS-SSDD-SUSP-042"]),   # already traced
}


def test_untraced_requirements_get_ranked_parents_with_reasons():
    found = {s["requirement"]: s for s in suggest(REQS, embed, k=2, min_score=0.0)}
    assert set(found) == {"SW-SRS-BRK-011", "SW-SRS-BRK-031"}                       # SW-SRS-BRK-030 has its parent; system ones need none
    first = found["SW-SRS-BRK-011"]["candidates"][0]
    assert first["parent"] == "SYS-SSDD-SUSP-040"
    assert first["reasons"][0].startswith("similar wording (")
    assert "both state 15 ms" in first["reasons"]
    assert any(r.startswith("shared terms: ") and "wheel" in r for r in first["reasons"])
    assert found["SW-SRS-BRK-031"]["candidates"][0]["parent"] == "SYS-SSDD-SUSP-042"
    assert all(c["parent"].startswith("SYS-SSDD-") for s in found.values() for c in s["candidates"])


def test_rejected_pairs_and_low_scores_are_left_out():
    found = {s["requirement"]: s for s in suggest(REQS, embed, rejected={("SW-SRS-BRK-011", "SYS-SSDD-SUSP-040")}, k=3, min_score=0.0)}
    assert [c["parent"] for c in found["SW-SRS-BRK-011"]["candidates"]] == ["SYS-SSDD-SUSP-042"]
    assert suggest(REQS, embed, min_score=0.999) == []


def test_decisions_are_recorded_replaced_and_read(tmp_path):
    path = tmp_path / "decisions.yaml"
    td.record(path, "SW-SRS-BRK-011", "SYS-SSDD-SUSP-042", td.CONFIRMED, "ana", score=0.71234, today="2026-12-10")
    td.record(path, "SW-SRS-BRK-011", "SYS-SSDD-SUSP-042", td.REJECTED, "bo", "wrong system", today="2026-12-11")   # replaces it
    td.record(path, "SW-SRS-BRK-011", "SYS-SSDD-SUSP-040", td.CONFIRMED, "bo", today="2026-12-11")
    decisions = td.load(path)
    assert [(d["requirement"], d["parent"], d["decision"]) for d in decisions] == [
        ("SW-SRS-BRK-011", "SYS-SSDD-SUSP-042", "rejected"), ("SW-SRS-BRK-011", "SYS-SSDD-SUSP-040", "confirmed")]
    assert td.pairs(decisions, td.CONFIRMED) == {("SW-SRS-BRK-011", "SYS-SSDD-SUSP-040")}
    assert decisions[0]["note"] == "wrong system" and path.read_text().startswith("# The SE's decisions")
    with pytest.raises(ValueError):
        td.record(path, "SW-SRS-BRK-011", "SW-SRS-BRK-011", td.CONFIRMED, "ana")
    assert td.load(tmp_path / "none.yaml") == []


def test_a_confirmed_trace_is_applied_when_the_documents_are_read(tmp_path):
    base = load_baseline(settings.baseline_yaml)
    plain = extract(base, settings.documents_dir)
    reqs = {v.eid: v.props for v in plain.vertices if v.label == "Requirement"}
    orphan = without_parent(reqs)[0]                         # the synthetic documents leave some untraced
    parent = next(i for i, p in reqs.items() if p["level"] == "system")
    path = tmp_path / "decisions.yaml"
    td.record(path, orphan, parent, td.CONFIRMED, "ana", today="2026-12-10")
    td.record(path, "SW-SRS-NOT-THERE", parent, td.CONFIRMED, "ana")   # a requirement no document has: ignored

    ex = extract(base, settings.documents_dir, decisions=td.load(path))
    applied = {v.eid: v.props for v in ex.vertices if v.label == "Requirement"}
    assert (orphan, parent) in flow_links(applied)
    assert orphan not in without_parent(applied)
    assert applied[orphan]["traces_confirmed_by_se"] == [parent]
    link = next(e for e in ex.edges if (e.from_eid, e.to_eid, e.type) == (orphan, parent, "TRACES_TO"))
    assert link.props == {"origin": "se_decision", "by": "ana", "at": "2026-12-10"}


# ── The command line, over a stand-in graph store ────────────────────────────

class Graph:
    """Just what traces_admin and load_traceability use."""

    def __init__(self, vertices):
        self.vertices, self.edges = {v.eid: v for v in vertices}, []

    def snapshot(self):
        return {"vertices": [{"eid": i, "label": v.label, "props": v.props} for i, v in self.vertices.items()],
                "edges": [{"type": e.type, "from_eid": e.from_eid, "to_eid": e.to_eid, "props": e.props} for e in self.edges]}

    def remove_derived(self, source):
        gone = {i for i, v in self.vertices.items() if v.props.get("source_artifact") == source}
        self.vertices = {i: v for i, v in self.vertices.items() if i not in gone}
        self.edges = [e for e in self.edges if e.from_eid not in gone and e.to_eid not in gone]
        return len(gone)

    def existing_ids(self, label):
        return {i for i, v in self.vertices.items() if v.label == label}

    def load(self, b: Baseline):
        self.vertices.update({v.eid: v for v in b.vertices})
        self.edges += b.edges


@pytest.fixture
def setup(tmp_path, monkeypatch):
    base = load_baseline(settings.baseline_yaml)
    graph = Graph(list(base.vertices))
    graph.edges = list(base.edges)
    load_traceability(graph, base, settings.documents_dir)
    s = dataclasses.replace(settings, trace_decisions_yaml=tmp_path / "decisions.yaml")
    monkeypatch.setattr(traces_admin, "SUGGESTIONS", tmp_path / "suggestions.json")
    return graph, s


def args(action, *pair, **kw):
    return argparse.Namespace(action=action, pair=list(pair), k=kw.get("k", 3), min_score=kw.get("min_score", 0.0),
                              only=kw.get("only"), by="ana", note=kw.get("note", ""), env=None)


def test_suggest_confirm_reject_from_the_command_line(setup, capsys):
    graph, s = setup
    assert traces_admin.run(args("suggest"), graph, s, embed=embed) == 0
    saved = json.loads(traces_admin.SUGGESTIONS.read_text())
    out = capsys.readouterr().out
    assert saved and "none is a trace until an SE confirms it" in out
    child, parent = saved[0]["requirement"], saved[0]["candidates"][0]["parent"]
    assert not any((e.from_eid, e.to_eid, e.type) == (child, parent, "TRACES_TO") for e in graph.edges)  # a suggestion only

    assert traces_admin.run(args("confirm", child, parent), graph, s) == 0
    link = [e for e in graph.edges if (e.from_eid, e.to_eid, e.type) == (child, parent, "TRACES_TO")]
    assert len(link) == 1 and link[0].props["origin"] == "se_decision"
    assert "Confirmed:" in capsys.readouterr().out
    assert td.load(s.trace_decisions_yaml)[0]["score"] == saved[0]["candidates"][0]["score"]

    assert traces_admin.run(args("reject", child, parent, note="other system"), graph, s) == 0
    assert not any((e.from_eid, e.to_eid, e.type) == (child, parent, "TRACES_TO") for e in graph.edges)
    traces_admin.run(args("suggest"), graph, s, embed=embed)
    again = {x["requirement"]: [c["parent"] for c in x["candidates"]] for x in json.loads(traces_admin.SUGGESTIONS.read_text())}
    assert parent not in again.get(child, [])                     # never suggested again


def test_a_trace_must_go_one_level_up(setup, capsys):
    graph, s = setup
    reqs = traces_admin.requirements_in(graph)
    software = sorted(i for i, p in reqs.items() if p["level"] == "software")
    assert traces_admin.run(args("confirm", software[0], software[1]), graph, s) == 1
    assert "is not a level above" in capsys.readouterr().out
    assert traces_admin.run(args("confirm", software[0], "SYS-NOPE"), graph, s) == 1
    assert td.load(s.trace_decisions_yaml) == []


# ── Postgres: a reload keeps the decisions ───────────────────────────────────

def test_graph_reload_applies_confirmed_traces(pg_dsn, baseline, tmp_path):
    from esamkit.graphstores.postgres_cte import PostgresCTEGraphStore

    g = PostgresCTEGraphStore(pg_dsn)
    g.reset()
    g.load(baseline)
    before = load_traceability(g, baseline, settings.documents_dir)
    reqs = {v["eid"]: v["props"] for v in g.snapshot()["vertices"] if v["label"] == "Requirement"}
    orphan = without_parent(reqs)[0]
    parent = next(i for i, p in reqs.items() if p["level"] == "system")
    path = tmp_path / "decisions.yaml"
    td.record(path, orphan, parent, td.CONFIRMED, "ana")
    g.reset()
    g.load(baseline)
    after = load_traceability(g, baseline, settings.documents_dir, decisions_path=path)
    assert after["traces"] == before["traces"] + 1 and after["traces_confirmed_by_se"] == 1
    edge = next(e for e in g.snapshot()["edges"] if (e["from_eid"], e["to_eid"], e["type"]) == (orphan, parent, "TRACES_TO"))
    assert edge["props"]["origin"] == "se_decision"
    assert orphan not in without_parent({v["eid"]: v["props"] for v in g.snapshot()["vertices"] if v["label"] == "Requirement"})

