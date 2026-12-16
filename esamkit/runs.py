"""
Crew run folders (work/runs/<timestamp>_<kind>[_<doc>]/), read without CrewAI:
what the Cockpit's Tasks tab lists, and the one decision it can record
directly (a rejection; an approval is queued as a task so the worker ingests).

Each folder may hold state.json (pipeline runs), reports (*.md), the run log
(terminal.log / terminal.html, crew/terminal_log.py) and error.log.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .config import PROJECT_ROOT

RUNS = PROJECT_ROOT / "work" / "runs"
DRAFTS = PROJECT_ROOT / "work" / "drafts"
INBOX = PROJECT_ROOT / "work" / "inbox"
BRIEFS = PROJECT_ROOT / "data" / "briefs"
_RUN_ID = re.compile(r"^\d{8}_\d{6}_[A-Za-z0-9_.-]+$")
SHOWN = (".html", ".md", ".json", ".log", ".csv")


def valid_run_id(run_id: str) -> bool:
    return bool(_RUN_ID.match(run_id)) and (RUNS / run_id).is_dir()


def read_state(folder: Path) -> dict:
    f = folder / "state.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _kind(name: str) -> str:
    rest = name.split("_", 2)[2] if name.count("_") >= 2 else name
    return {"environment": "env"}.get(rest.split("_")[0], rest.split("_")[0])


def verification_lines(state: dict) -> list[str]:
    """The two results of an approved run, computed by the tools (not the agents' words):
    was the document ingested, and does the baseline's health check pass with it in."""
    if (state.get("verification") or {}).get("summary"):
        lines = list(state["verification"]["summary"])
        if state.get("undo"):
            lines.append("Undone:              YES        automatically: the document is not in the baseline YAML, the "
                         "documents folder, the search index or the graph"
                         + (" (the previous revision is back)" if state["undo"].get("previous_revision_restored") else ""))
        elif state.get("undo_failed"):
            lines.append(f"Undone:              NO         the automatic undo failed ({state['undo_failed']}); run "
                         f"python -m crew.main undo {state['run_id']}")
        return lines
    if state["state"] == "ingest_refused":
        refusal = state.get("ingest_refusal")
        if not refusal:
            return ["Ingestion:           REFUSED    nothing was ingested (see the report)",
                    "Health verification: NOT RUN    there is nothing to verify"]
        return ([f"Ingestion:           REFUSED    {refusal['reason']}",
                 "Undone:              " + ("YES        " if refusal["clean"] else "PARTLY     ") + "; ".join(refusal["did"])]
                + [f"Left to do by hand:  {x}" for x in refusal["left"]]
                + ["Health verification: NOT RUN    there is nothing to verify",
                   f"Fix the cause, then approve again:  python -m crew.main approve {state['run_id']} --by <you>"])
    return ["Ingestion:           NOT VERIFIED  the verification step did not run (see the report)",
            "Health verification: NOT RUN"]


def record_decision(state: dict, decision: dict) -> None:
    """Make `decision` the run's decision (state["approval"]) and add it to its history (state["decisions"]).
    A run can be decided more than once: an approval whose ingest was refused and undone is approved again."""
    if state.get("approval") and not state.get("decisions"):
        state["decisions"] = [state["approval"]]                   # a run decided before the history was kept
    state["approval"] = decision
    state.setdefault("decisions", []).append(decision)


def decisions_of(state: dict) -> list[dict]:
    """Every decision an SE made on the run, oldest first: who, when, which, the reason given, and whether an
    approval went against the reviewer's recommendation."""
    made = state.get("decisions") or ([state["approval"]] if state.get("approval") else [])
    return [{"decision": d.get("decision", ""), "by": d.get("by", ""), "at": d.get("at", ""), "note": (d.get("note") or "").strip(),
             "against_recommendation": bool(d.get("against_recommendation"))} for d in made]


def awaits_decision(folder: Path, state: dict) -> bool:
    """Can an SE approve or reject this run? Yes while it awaits approval, and again after an ingest that was
    refused and undone (nothing of it is in the baseline, so approving runs the ingest afresh)."""
    return state.get("state") == "awaiting_approval" or (
        state.get("state") == "ingest_refused" and not (folder / "manifest.json").exists())


def summary(folder: Path) -> dict:
    s = read_state(folder)
    refusal = s.get("ingest_refusal") if s.get("state") == "ingest_refused" else None
    files = sorted(f.name for f in folder.iterdir() if f.is_file() and f.suffix in SHOWN and f.name != "state.json")
    pack = (s.get("evidence_pack") or {}).get("evidence_pack")
    return {"run_id": folder.name, "kind": s.get("kind") or _kind(folder.name), "state": s.get("state", ""),
            "document": (s.get("entry") or {}).get("id", ""), "recommendation": s.get("recommendation", ""),
            "verdict": s.get("verdict", ""), "lint": s.get("final_lint"), "approval": s.get("approval"),
            "decisions": decisions_of(s),
            "ingestion": ((s.get("verification") or {}).get("ingestion") or {}).get("ok"),      # None: not verified (yet)
            "health": ((s.get("verification") or {}).get("health") or {}).get("ok"),
            "awaits_decision": awaits_decision(folder, s),
            "converted_requirements": len((s.get("requirement_conversion") or {}).get("converted") or []),
            "refusal": {"reason": refusal["reason"], "undone": refusal["clean"], "left": refusal["left"]} if refusal else None,
            "undone": bool(s.get("undo")) or s.get("state") == "undone",
            "created": s.get("created") or datetime.fromtimestamp(folder.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "files": files, "has_error": any(f.startswith("error") for f in files),
            "evidence_pack": str(Path(pack).relative_to(PROJECT_ROOT)) if pack and Path(pack).is_relative_to(PROJECT_ROOT) else None}


def list_runs(limit: int = 40) -> list[dict]:
    if not RUNS.exists():
        return []
    folders = sorted((p for p in RUNS.iterdir() if p.is_dir() and _RUN_ID.match(p.name)), reverse=True)
    return [summary(p) for p in folders[:limit]]


def reject(run_id: str, by: str, note: str) -> dict:
    """Record an SE's rejection of a run awaiting approval. Nothing is ingested."""
    if not valid_run_id(run_id):
        raise LookupError(f"no run {run_id!r}")
    if not by.strip() or not note.strip():
        raise ValueError("a rejection needs who rejects it and why")
    folder = RUNS / run_id
    state = read_state(folder)
    if not awaits_decision(folder, state):
        raise ValueError(f"{run_id} is {state.get('state') or 'not a pipeline run'}, not awaiting approval")
    state["state"] = "rejected"
    record_decision(state, {"decision": "rejected", "by": by.strip(), "note": note.strip(),
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    (folder / "state.json").write_text(json.dumps(state, indent=1, default=str))
    return state


def choices() -> dict:
    """Files an SE may queue: documents in the inbox (and lesson 06's staged ones) in any
    format the readers support (markdown, Word, pictures), and briefs."""
    rel = lambda p: str(p.relative_to(PROJECT_ROOT))  # noqa: E731
    staged = PROJECT_ROOT / "lessons" / "06_missing_document" / "staged"
    from .readers import document_files
    docs = document_files(INBOX) + document_files(staged)
    return {"documents": [rel(p) for p in docs], "briefs": [rel(p) for p in sorted(BRIEFS.glob("*.yaml"))]}
