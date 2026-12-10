"""The graph is reloaded after every change the `baseline` and `ontology` commands write, so it is never
left out of step with the files. The stores are stand-ins; no database."""

import shutil
from dataclasses import replace

import pytest

from crew import baseline_admin, graph_admin, ontology_admin
from esamkit.config import settings
from test_graph_admin import FakeGraph
from test_ontology_edit import cli


@pytest.fixture
def s(tmp_path):
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    shutil.copy2(settings.ontology_yaml, tmp_path / "ontology.yaml")
    return replace(settings, baseline_yaml=tmp_path / "baseline.yaml", ontology_yaml=tmp_path / "ontology.yaml",
                   graph_auto_reload=True)


def in_step(graph, s):
    return graph_admin.status(graph, s)["in_step"]


def test_every_baseline_change_reloads_the_graph(s, capsys):
    graph = FakeGraph()
    base = lambda *argv: baseline_admin.run(cli(baseline_admin, *argv), s=s, graph=graph)     # noqa: E731
    assert base("add", "system", "Fire Control") == 0
    out = capsys.readouterr().out
    assert "Graph (reloaded automatically after the change to the baseline):" in out and "Graph reloaded from the baseline." in out
    assert "SYS-FC" in graph.v and in_step(graph, s)
    assert base("set", "SYS-FC", "--name", "Fire Control System") == 0
    assert graph.v["SYS-FC"]["props"]["name"] == "Fire Control System" and in_step(graph, s)
    assert base("remove", "SYS-FC") == 0 and "SYS-FC" not in graph.v and in_step(graph, s)
    assert base("undo") == 0 and "SYS-FC" in graph.v and in_step(graph, s)               # undo is a change too
    capsys.readouterr()

    before = dict(graph.v)
    assert base("add", "system", "Body Network", "--dry-run") == 0                          # nothing written: nothing reloaded
    assert base("add", "system", "Body Network", "--wbs", "6") == 1                         # refused: nothing reloaded
    assert graph.v == before and "Graph" not in capsys.readouterr().out
    assert base("show") == 0 and base("history") == 0 and "reloaded" not in capsys.readouterr().out


def test_every_ontology_change_reloads_the_graph(s, capsys):
    graph = FakeGraph()
    onto = lambda *argv: ontology_admin.run(cli(ontology_admin, *argv), s=s, graph=graph)     # noqa: E731
    assert not graph.v
    assert onto("add", "value", "os_class", "hypervisor", "Separation kernel") == 0
    out = capsys.readouterr().out
    assert "Graph (reloaded automatically after the change to the ontology):" in out and graph.v and in_step(graph, s)
    graph.reset()
    assert onto("undo") == 0 and graph.v and in_step(graph, s)
    graph.reset()
    capsys.readouterr()
    assert onto("add", "value", "os_class", "hypervisor", "Separation kernel", "--dry-run") == 0
    assert onto("undo", "--dry-run") in (0, 1) and onto("show", "rules") == 0 and onto("check") == 0
    assert not graph.v and "reloaded" not in capsys.readouterr().out


def test_it_can_be_left_out(s, capsys):
    graph = FakeGraph()
    assert baseline_admin.run(cli(baseline_admin, "add", "system", "Fire Control", "--no-reload-graph"), s=s, graph=graph) == 0
    assert not graph.v and "The graph was not reloaded (--no-reload-graph). To bring it in step: python -m crew.main graph reload" \
        in capsys.readouterr().out
    off = replace(s, graph_auto_reload=False)
    assert ontology_admin.run(cli(ontology_admin, "add", "value", "os_class", "hypervisor", "x"), s=off, graph=graph) == 0
    assert not graph.v and "(ESAM_GRAPH_AUTO_RELOAD=0)" in capsys.readouterr().out
    assert baseline_admin.run(cli(baseline_admin, "add", "system", "Body Network", "--reload-graph"), s=off, graph=graph) == 0
    assert "SYS-BN" in graph.v                                                              # asked for, so done


def test_a_store_that_cannot_be_reached_does_not_fail_the_edit(s, capsys, monkeypatch):
    import esamkit.factory as factory
    monkeypatch.setattr(factory, "get_graph_store", lambda s_: (_ for _ in ()).throw(ConnectionError("connection refused")))
    assert baseline_admin.run(cli(baseline_admin, "add", "system", "Fire Control"), s=s) == 0
    out = capsys.readouterr().out
    assert "SYS-FC" in s.baseline_yaml.read_text() and "Written to" in out
    assert "Graph: NOT RELOADED: the graph store can't be reached (ConnectionError: connection refused)" in out
    assert "python -m crew.main graph reload" in out


def test_a_refused_reload_is_said_and_is_an_error(s, capsys):
    graph = FakeGraph()
    text = s.baseline_yaml.read_text()
    assert baseline_admin.run(cli(baseline_admin, "add", "system", "Fire Control", "--no-reload-graph"), s=s) == 0
    s.baseline_yaml.write_text(s.baseline_yaml.read_text().replace("safety_critical: true", "safety_critical: perhaps", 1))
    capsys.readouterr()
    rc = graph_admin.after_edit(cli(baseline_admin, "undo"), s, graph)
    out = capsys.readouterr().out
    assert rc == 1 and "Graph: NOT RELOADED after the change to the baseline:" in out and not graph.v
    s.baseline_yaml.write_text(text)


def test_the_tests_never_reload_the_real_graph():
    assert settings.graph_auto_reload is False          # tests/conftest.py: copies are edited, the real graph is not touched
