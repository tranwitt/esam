"""
What a crew command shows in the terminal.

CrewAI's own output (`verbose=True`) is a panel for every task, agent, tool
call and answer, and each task's full instructions are printed three times:
one review came to about 1,500 lines. That detail is worth keeping, but not
on the screen. So while a crew works, its panels go to the run's terminal.log
only (crew/terminal_log.py) and the screen gets one line per step:

    ▶ Triage Engineer: classify the document
      · ontology_check
      · check_coverage (subsystem_id=SUB-BRK-ECU)
      ✓ done in 14 s
    ▶ Research and Authoring Engineer: review the content
      · review_document
      ! model call failed (retrying): Connection reset by peer
      ✓ done in 41 s

ESAM's own lines (the usage, the decision, where the run is saved) print as
before. CrewAI's update notice and "Tracing is disabled" box are not shown at
all. To see the panels on the screen as well:

    python -m crew.main review FILE --verbose      (or ESAM_VERBOSE=1)

terminal.log and terminal.html hold everything either way.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time

_ON = False                 # are we inside a compact crew run (handlers print)?
_LOCK = threading.Lock()
_STARTED: dict[str, float] = {}
_REGISTERED = False

# What each task does, in a few words, for its ▶ line. A task not listed shows its name.
LABELS = {
    "check_environment": "check the environment",
    "a1_ontology_check": "classify the document",
    "a2_document_review": "review the content",
    "a2_approval_request": "write the approval request",
    "a3_ingest": "ingest the document",
    "a4_verify": "verify the ingest",
    "ask_triage": "work out what is asked",
    "ask_research": "find the answer",
    "ask_review": "check the answer",
    "b1_gather_basis": "gather the brief's sources",
    "b2_draft_srs": "draft the SRS",
    "b3_verify_srs": "verify the draft",
    "b4_evidence_pack": "assemble the evidence pack",
}


def verbose() -> bool:
    """Show CrewAI's panels on the screen too (ESAM_VERBOSE=1 or --verbose)."""
    return os.environ.get("ESAM_VERBOSE", "").strip().lower() in ("1", "true", "yes", "on")


def quiet_crewai() -> None:
    """Never show CrewAI's update notice or its 'Tracing is disabled' box (both are in the log of a
    verbose run anyway: they say nothing about ESAM's work)."""
    os.environ.setdefault("CREWAI_DISABLE_VERSION_CHECK", "true")
    try:
        from crewai.events.listeners.tracing.utils import set_suppress_tracing_messages
        set_suppress_tracing_messages(True)
    except Exception:                                   # noqa: BLE001  another CrewAI version: the box shows, no harm
        pass


def say(line: str) -> None:
    """A line for the screen and the log, also while CrewAI's own output goes to the log only."""
    from crew.terminal_log import current
    tee = current()
    with _LOCK:
        if tee is not None:
            tee.say(line + "\n")
        else:
            print(line, flush=True)


def _short(text, n: int = 110) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _args(raw) -> str:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            pass
    if isinstance(raw, dict):
        shown = [f"{k}={_short(v, 40)}" for k, v in raw.items() if v not in (None, "", [], {})]
        return f" ({', '.join(shown[:3])}{', …' if len(shown) > 3 else ''})" if shown else ""
    return f" ({_short(raw, 60)})" if raw else ""


def _task_name(event) -> str:
    task = getattr(event, "task", None)
    return (getattr(task, "name", None) or getattr(event, "task_name", None) or "").strip()


def _role(event) -> str:
    task = getattr(event, "task", None)
    agent = getattr(task, "agent", None) or getattr(event, "agent", None)
    return (getattr(agent, "role", None) or getattr(event, "agent_role", None) or "").strip()


# ── The CrewAI events, as one line each ──────────────────────────────────────

def _task_started(source, event):
    if not _ON:
        return
    name = _task_name(event)
    _STARTED[name] = time.monotonic()
    role = _role(event)
    say(f"▶ {role + ': ' if role else ''}{LABELS.get(name, name.replace('_', ' ') or 'a task')}")


def _task_completed(source, event):
    if not _ON:
        return
    took = time.monotonic() - _STARTED.pop(_task_name(event), time.monotonic())
    say(f"  ✓ done in {took:.0f} s")


def _task_failed(source, event):
    if _ON:
        say(f"  ✗ the task failed: {_short(getattr(event, 'error', ''))}")


def _tool_started(source, event):
    if _ON:
        say(f"  · {getattr(event, 'tool_name', 'a tool')}{_args(getattr(event, 'tool_args', None))}")


def _tool_error(source, event):
    if _ON:
        say(f"  ! {getattr(event, 'tool_name', 'a tool')} failed: {_short(getattr(event, 'error', ''))}")


def _llm_failed(source, event):
    if _ON:
        say(f"  ! model call failed (retrying): {_short(getattr(event, 'error', ''), 90)}")


def _register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    try:
        from crewai.events import crewai_event_bus
        from crewai.events.types.llm_events import LLMCallFailedEvent
        from crewai.events.types.task_events import TaskCompletedEvent, TaskFailedEvent, TaskStartedEvent
        from crewai.events.types.tool_usage_events import ToolUsageErrorEvent, ToolUsageStartedEvent
    except Exception:                                   # noqa: BLE001  another CrewAI: no step lines, the log has all
        _REGISTERED = True
        return
    for event, handler in ((TaskStartedEvent, _task_started), (TaskCompletedEvent, _task_completed),
                           (TaskFailedEvent, _task_failed), (ToolUsageStartedEvent, _tool_started),
                           (ToolUsageErrorEvent, _tool_error), (LLMCallFailedEvent, _llm_failed)):
        crewai_event_bus.on(event)(handler)
    _REGISTERED = True


def _flush_events() -> None:
    """Wait for CrewAI's event handlers (they run on a thread pool) so the last ✓ prints before what follows."""
    try:
        from crewai.events import crewai_event_bus
        crewai_event_bus.flush(timeout=5.0)
    except Exception:                                   # noqa: BLE001
        pass


@contextlib.contextmanager
def crew_progress():
    """While a crew works: its panels to the log only, one line per step to the screen.
    With ESAM_VERBOSE the panels show on the screen as well, and there are no step lines."""
    global _ON
    from crew.terminal_log import current
    quiet_crewai()
    tee = current()
    if verbose():
        yield
        return
    _register()
    _ON = True
    if tee is not None:
        tee.screen = False
    try:
        yield
    finally:
        _flush_events()
        _ON = False
        _STARTED.clear()
        if tee is not None:
            tee.screen = True
        sys.stdout.flush()
