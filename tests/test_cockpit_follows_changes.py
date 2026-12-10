"""The Cockpit page draws again by itself when what it shows has changed (an ingest, an undo, a graph
reload, a baseline or ontology edit, a task). It asks /api/version (cockpit/version.py) every few
seconds; these tests cover the fingerprints and that the page is wired to them. No database."""

import json
import shutil
from dataclasses import replace

import pytest

from cockpit import version
from esamkit import runs
from esamkit.baseline import load_baseline
from esamkit.config import PROJECT_ROOT, settings
from esamkit.graphstores.base import GraphStore
from test_graph_admin import FakeGraph



class Graph(FakeGraph):
    fingerprint = GraphStore.fingerprint          # what every store has unless it answers more cheaply


PAGE = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    shutil.copytree(settings.documents_dir, tmp_path / "documents")
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    shutil.copy2(settings.ontology_yaml, tmp_path / "ontology.yaml")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(runs, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(version, "_chunks", lambda dsn, collection: "7 chunks")
    monkeypatch.setattr(version, "_tasks", lambda dsn: "no tasks")
    s = replace(settings, baseline_yaml=tmp_path / "baseline.yaml", ontology_yaml=tmp_path / "ontology.yaml",
                documents_dir=tmp_path / "documents")
    graph = Graph()
    graph.load(load_baseline(s.baseline_yaml))
    return s, graph, tmp_path


def test_nothing_changed_means_the_same_answer(bench):
    s, graph, _ = bench
    first = version.version_of(graph, "dsn", s)
    assert first == version.version_of(graph, "dsn", s)
    assert set(first) == {"data", "work", "parts"} and len(first["data"]) == 16
    json.dumps(first)                                            # it is sent as it is


def test_each_kind_of_change_is_noticed(bench, monkeypatch):
    s, graph, tmp = bench
    seen = [version.version_of(graph, "dsn", s)]

    def changed(part, data=True):
        now = version.version_of(graph, "dsn", s)
        assert now["parts"][part] != seen[-1]["parts"][part], part
        assert (now["data"] != seen[-1]["data"]) == data and (now["work"] != seen[-1]["work"]) == (not data)
        seen.append(now)

    graph.reset()                                                # a graph reload, part-way: the graph is empty
    changed("graph")
    graph.load(load_baseline(s.baseline_yaml))                   # and loaded again
    changed("graph")
    s.baseline_yaml.write_text(s.baseline_yaml.read_text() + "\n# an edit\n")
    changed("baseline")
    s.ontology_yaml.write_text(s.ontology_yaml.read_text() + "\n# an edit\n")
    changed("ontology")
    (s.documents_dir / "STD-BRK-001.md").write_text("# STD-BRK-001\n")       # an ingest copies the document in
    changed("documents")
    (s.documents_dir / "STD-BRK-001.md").unlink()                # an undo takes it out
    changed("documents")
    monkeypatch.setattr(version, "_chunks", lambda dsn, collection: "9 chunks")
    changed("chunks")
    # the task list and the runs are the Tasks tab's: they do not redraw the graph
    monkeypatch.setattr(version, "_tasks", lambda dsn: "one task queued")
    changed("tasks", data=False)
    run = tmp / "runs" / "20261209-150000_intake_ab12"
    run.mkdir()
    changed("runs", data=False)
    (run / "state.json").write_text('{"state": "awaiting_approval"}')
    changed("runs", data=False)
    (run / "manifest.json").write_text("{}")
    changed("runs", data=False)


def test_a_database_that_is_down_is_an_answer_too(bench, monkeypatch):
    s, graph, _ = bench
    up = version.version_of(graph, "dsn", s)
    monkeypatch.setattr(graph, "fingerprint", lambda: (_ for _ in ()).throw(ConnectionError("refused")))
    monkeypatch.setattr(version, "_tasks", lambda dsn: (_ for _ in ()).throw(ConnectionError("refused")))
    down = version.version_of(graph, "dsn", s)
    assert down["parts"]["graph"] == "ConnectionError" and down["parts"]["tasks"] == "ConnectionError"
    assert down["data"] != up["data"] and down["work"] != up["work"]         # so the page notices both ways


def test_the_graph_fingerprint_follows_its_content():
    graph = Graph()
    empty = graph.fingerprint()
    graph.load(load_baseline(settings.baseline_yaml))
    loaded = graph.fingerprint()
    assert empty != loaded and graph.fingerprint() == loaded
    from esamkit.graphstores.postgres_cte import PostgresCTEGraphStore
    assert "fingerprint" in PostgresCTEGraphStore.__dict__      # the database answers it with two small queries


def test_the_page_follows_along():
    assert 'fetch("api/version", { cache: "no-store" })' in PAGE and "await loadLive(true);" in PAGE
    assert "if (!SNAPSHOT && !document.hidden)" in PAGE          # a snapshot and a hidden tab do not ask
    assert "const back = again && M ? place() : null;" in PAGE   # the SE's place is kept across a redraw
    assert "due && settled && !typing()" in PAGE                 # not mid-reload, not while a note is being typed
    assert "Live · updates by itself" in PAGE and "no reload is needed" in PAGE
    app = (PROJECT_ROOT / "cockpit" / "app.py").read_text()
    assert '@app.get("/api/version")' in app and "default_ontology.cache_clear()" in app
    assert "Restart the Cockpit" not in PAGE                     # an ontology edit shows without a restart


def test_a_click_on_a_stack_opens_it():
    # A stack ("+ 4,988 more") used to only select its document: nothing changed in the drawing.
    assert "function openStack(doc)" in PAGE and "function closeStack(doc)" in PAGE
    assert PAGE.count("openStack(v.props.of)") == 3              # the tree row, the layered drawing and the network
    assert "select(v.props.of)" not in PAGE
    assert "const open = new Set(entries.slice(0, opened.get(p) || 0));" in PAGE
    assert "if (!hidden.length) { children.set(p, kids); continue; }" in PAGE
    assert '"Fold them into a stack"' in PAGE and "${STEP} entries" not in PAGE


def test_a_written_note_does_not_hold_the_page_back():
    # Approving against the recommendation needs a note. A note with text in it used to count as "typing",
    # which stopped the Tasks tab and the whole page from drawing again, so nothing updated after the approval.
    typing = PAGE[PAGE.index("const typing = () => {"):PAGE.index("function render(data, again)")]
    assert "#awaiting" not in typing and 'closest("#finder")' in typing
    assert "TASKS = await r.json(); renderTasks();" in PAGE                      # the Tasks tab is always drawn again
    assert "const drafts = new Map();" in PAGE and "drafts.delete(r.run_id); note.value = \"\"; against.checked = false;" in PAGE
    assert "await refreshTasks();\n      if (watching) watch();" in PAGE          # and the page looks for the change at once
    assert "decisionCard(r, approving(r))" in PAGE and "Approved: waiting for a worker to ingest and verify it" in PAGE
