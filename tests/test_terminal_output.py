"""What the crew commands show in the terminal (crew/console.py, crew/terminal_log.py),
and the small command conveniences: the approve note, the out-of-step warning,
the Cockpit's free port and the `esam` shortcut."""

import argparse
import json
import socket
import subprocess
from pathlib import Path

import pytest

from crew import console
from crew.terminal_log import TeeLogger, current

ROOT = Path(__file__).resolve().parents[1]


# ── The log and the screen ──────────────────────────────────────────────────

def test_the_log_can_take_output_the_screen_does_not_show(tmp_path, capsys):
    tee = TeeLogger(tmp_path / "t.log")
    try:
        assert current() is tee
        print("both")
        tee.screen = False
        print("log only")
        tee.say("a step line\n")
        tee.screen = True
    finally:
        tee.close()
    assert current() is None
    assert capsys.readouterr().out == "both\na step line\n"
    assert (tmp_path / "t.log").read_text() == "both\nlog only\na step line\n"


# ── A real crew, with a stand-in model ──────────────────────────────────────

@pytest.fixture
def crew_with_a_tool(monkeypatch):
    from crewai import Agent, Crew, Process, Task
    from crewai.tools import BaseTool

    from crew.llm import FailoverLLM
    from esamkit.environment import apply_telemetry
    from tests.test_crew_llm import A, Inner

    for name in ("CREWAI_DISABLE_TELEMETRY", "CREWAI_TRACING_ENABLED", "OTEL_SDK_DISABLED"):
        monkeypatch.setenv(name, "")
    apply_telemetry({"telemetry": {"crewai": "off"}})

    class Lookup(BaseTool):
        name: str = "check_coverage"
        description: str = "Which documents a subsystem has."

        def _run(self, subsystem_id: str) -> str:
            return f"{subsystem_id}: SRS present"

    class ReAct(Inner):
        def call(self, messages, **kw):
            self.calls += 1
            if self.calls % 2 == 0:
                return "Thought: I know it.\nFinal Answer: all good"
            return 'Thought: look\nAction: check_coverage\nAction Input: {"subsystem_id": "SUB-BRK-ECU"}'

        def supports_function_calling(self):
            return False

    llm = FailoverLLM.over([A], make=ReAct, log=lambda *_: None)
    agent = Agent(role="ESAM Triage Engineer", goal="g", backstory="b", llm=llm, verbose=True, max_iter=5,
                  tools=[Lookup()])
    tasks = [Task(name=n, description="Do it. " + "Long instructions. " * 40, expected_output="x", agent=agent)
             for n in ("a1_ontology_check", "a2_document_review")]
    return Crew(agents=[agent], tasks=tasks, process=Process.sequential, verbose=True)


def test_a_crew_shows_one_line_per_step_and_logs_its_panels(crew_with_a_tool, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ESAM_VERBOSE", raising=False)
    tee = TeeLogger(tmp_path / "terminal.log")
    try:
        with console.crew_progress():
            crew_with_a_tool.kickoff()
    finally:
        tee.close()
    screen = capsys.readouterr().out
    lines = [x for x in screen.splitlines() if x.strip()]
    assert lines == ["▶ ESAM Triage Engineer: classify the document", "  · check_coverage (subsystem_id=SUB-BRK-ECU)",
                     "  ✓ done in 0 s", "▶ ESAM Triage Engineer: review the content",
                     "  · check_coverage (subsystem_id=SUB-BRK-ECU)", "  ✓ done in 0 s"]
    log = (tmp_path / "terminal.log").read_text()
    assert "Long instructions." in log and "Final Answer" in log            # CrewAI's panels, kept
    assert "Update Available" not in log and "Tracing is disabled" not in log


def test_verbose_shows_crewais_panels_on_the_screen(crew_with_a_tool, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ESAM_VERBOSE", "1")
    tee = TeeLogger(tmp_path / "terminal.log")
    try:
        with console.crew_progress():
            crew_with_a_tool.kickoff()
    finally:
        tee.close()
    screen = capsys.readouterr().out
    assert "Long instructions." in screen and "▶" not in screen


def test_tool_arguments_are_shown_short():
    assert console._args('{"subsystem_id": "SUB-BRK-ECU"}') == " (subsystem_id=SUB-BRK-ECU)"
    assert console._args({"a": 1, "b": "", "c": 2, "d": 3, "e": 4}) == " (a=1, c=2, d=3, …)"
    assert console._args(None) == "" and console._args("x" * 100).endswith("…)")


# ── approve: against the recommendation ─────────────────────────────────────

@pytest.fixture
def refused_run(tmp_path, monkeypatch):
    from crew import main
    folder = tmp_path / "runs" / "20261217_100000_review_SRS-BRK-002"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps({
        "run_id": folder.name, "state": "awaiting_approval", "environment": "local", "entry": {"id": "SRS-BRK-002"},
        "recommendation": "DO NOT INGEST",
        "decision": {"blocks": ["a requirement id is used twice: SW-SRS-BRK-050"], "se_decides": []}}))
    monkeypatch.setattr(main, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(main, "prepare", lambda *a: pytest.fail("must stop before the crew"))
    return main, folder


def approve_args(run, **kw):
    return argparse.Namespace(run=run, by="ana", note=kw.get("note", ""), env=None,
                              against_recommendation=kw.get("against", False), apply_baseline=None)


def test_approve_says_what_stops_it(refused_run):
    main, folder = refused_run
    with pytest.raises(SystemExit) as e:
        main.cmd_approve(approve_args(folder.name))
    msg = str(e.value.code)
    assert "ESAM recommends 'DO NOT INGEST'" in msg and "a requirement id is used twice" in msg
    assert f"approve {folder.name} --against-recommendation --note" in msg


def test_against_the_recommendation_needs_a_note(refused_run, monkeypatch):
    main, folder = refused_run
    monkeypatch.setattr(main.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit) as e:
        main.cmd_approve(approve_args(folder.name, against=True))
    assert "needs a note" in str(e.value.code)
    asked = []
    monkeypatch.setattr(main, "_ask_note", lambda: asked.append(1) or "checked by hand")
    with pytest.raises(BaseException) as e:             # the note was taken; it goes on to the crew
        main.cmd_approve(approve_args(folder.name, against=True))
    assert asked and "must stop before the crew" in str(e.value)


# ── Out of step, ports, the shortcut ────────────────────────────────────────

def test_out_of_step_names_the_documents_and_the_fix(monkeypatch):
    from crew import main

    monkeypatch.setattr(main.ingest_admin, "_stored_counts", lambda s: {"SRS-BRK-001": 4})

    class Graph:
        def existing_ids(self, label):
            assert label == "DesignArtifact"
            return {"SRS-BRK-001", "SSDD-SUSP-001"}

    monkeypatch.setattr("esamkit.factory.get_graph_store", lambda s: Graph())
    lines = main.out_of_step({"name": "local"})
    assert len(lines) == 2
    assert lines[0].startswith("the search store has nothing for 6 document(s)") and lines[0].endswith("ingest reload")
    assert lines[1].startswith("the graph lacks 5 document(s)") and lines[1].endswith("graph reload")


def test_the_cockpit_takes_the_next_free_port():
    from crew.main import free_port

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert free_port("127.0.0.1", port, 1) is None
        assert free_port("127.0.0.1", port, 5) not in (None, port)


def test_the_esam_shortcut_runs_the_commands_from_any_folder(tmp_path):
    out = subprocess.run([str(ROOT / "bin" / "esam"), "--help"], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and out.stdout.startswith("usage: esam") and "cockpit" in out.stdout


def test_every_crew_command_is_logged():
    """Each command that runs agents captures its output (crew/terminal_log.logged); a helper put between a
    decorator and its command once took the approve command's log, and its panels went to the screen."""
    from crew import main

    for name in ("cmd_env", "review_one", "cmd_approve", "cmd_undo", "cmd_author", "cmd_ask"):
        assert hasattr(getattr(main, name), "__wrapped__"), f"{name} is not logged"
    assert not hasattr(main._ask_note, "__wrapped__")


def test_an_approve_is_logged_in_its_run_folder(refused_run, monkeypatch):
    main, folder = refused_run
    monkeypatch.setattr(main.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit):
        main.cmd_approve(approve_args(folder.name, against=True))
    assert (folder / "terminal.log").exists() and "needs a note" in (folder / "error.log").read_text()


# ── What approve shows when it ends ─────────────────────────────────────────

REPORT = "## Ingestion\n- chunks stored: expected 6, found 6\n**Ingestion: SUCCEEDED**"


def test_approve_shows_esams_lines_not_the_agents_report(tmp_path, monkeypatch):
    from crew.main import approve_screen
    monkeypatch.delenv("ESAM_VERBOSE", raising=False)
    state = {"run_id": "r1", "state": "verified", "verification": {"health": {"blocking": []}}}
    lines = ["Ingestion:           SUCCEEDED  in (5 of 5 checks)", "Health verification: PASSED     ..."]
    out = approve_screen(state, lines, REPORT, tmp_path, "Analysis: 0 gap(s) to write.")
    assert "## Ingestion" not in out and lines[0] in out and "Run r1: verified." in out and out.endswith("to write.")
    monkeypatch.setenv("ESAM_VERBOSE", "1")
    assert "## Ingestion" in approve_screen(state, lines, REPORT, tmp_path)


def test_approve_shows_the_report_when_a_step_did_not_run_and_the_blocking_findings(tmp_path, monkeypatch):
    from crew.main import approve_screen
    monkeypatch.delenv("ESAM_VERBOSE", raising=False)
    refused = {"run_id": "r1", "state": "ingest_refused"}
    out = approve_screen(refused, ["Ingestion:           REFUSED    nothing was ingested (see the report)"], REPORT, tmp_path)
    assert "## Ingestion" in out
    blocked = {"run_id": "r1", "state": "ingested_health_blocked",
               "verification": {"health": {"blocking": [f"finding {i}" for i in range(10)]}}}
    out = approve_screen(blocked, ["Health verification: BLOCKED    ..."], REPORT, tmp_path)
    assert "  blocking: finding 0" in out and "  blocking: finding 7" in out and "finding 8" not in out
    assert "… and 2 more in the report" in out and "## Ingestion" not in out
