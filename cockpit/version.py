"""
What the Cockpit page asks every few seconds: has anything it shows changed?

`version_of` answers with two short fingerprints, cheap to compute:

    data   the graph, the baseline file, the ontology file, the documents folder and the stored chunks.
           When it changes (an ingest, an undo, a graph reload, a baseline or ontology edit) the page
           fetches everything again and redraws, keeping the SE's place.
    work   the task list, the run folders, and the suggested traces with the decisions on them. When only this changes the page refreshes its Tasks tab.

A part that cannot be read (the database is down) becomes the text of the error, so the page also
notices when it comes back.
"""

import hashlib
from pathlib import Path

from esamkit import runs as crew_runs
from esamkit.config import Settings, settings as default_settings


def _digest(*parts) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _file(path: Path) -> str:
    try:
        st = Path(path).stat()
        return f"{st.st_mtime_ns}:{st.st_size}"
    except OSError as e:
        return type(e).__name__


def _folder(path: Path) -> str:
    """Names, sizes and times of the files in a folder (the documents; one level and the originals)."""
    try:
        return _digest(*sorted(f"{p.relative_to(path)}:{p.stat().st_mtime_ns}:{p.stat().st_size}"
                               for p in Path(path).rglob("*") if p.is_file()))
    except OSError as e:
        return type(e).__name__


def _try(fn) -> str:
    try:
        return str(fn())
    except Exception as e:
        return f"{type(e).__name__}"


def _chunks(dsn: str, collection: str) -> str:
    from esamkit.vectorstores.pgvector_store import chunk_counts
    return _digest(*sorted(chunk_counts(dsn, collection).items()))


def _tasks(dsn: str) -> str:
    from esamkit.tasks import TaskQueue
    return _digest(*((t["id"], t["status"], t.get("outcome"), t.get("run_id")) for t in TaskQueue(dsn).list(limit=50)))


def _runs(folder: Path) -> str:
    if not folder.exists():
        return ""
    return _digest(*sorted(f"{p.name}:{_file(p / 'state.json')}:{_file(p / 'manifest.json')}"
                           for p in folder.iterdir() if p.is_dir()))


def _traces(s: Settings) -> str:
    """The suggested traces and the SE's decisions on them (the Tasks tab's Suggested traces panel)."""
    from esamkit import trace_work
    return _digest(_file(trace_work.SUGGESTIONS), _file(trace_work.PREVIEW), _file(s.trace_decisions_yaml))


def version_of(graph, dsn: str, s: Settings = default_settings) -> dict:
    parts = {"graph": _try(graph.fingerprint), "baseline": _file(s.baseline_yaml), "ontology": _file(s.ontology_yaml),
             "documents": _folder(s.documents_dir), "chunks": _try(lambda: _chunks(dsn, s.collection)),
             "tasks": _try(lambda: _tasks(dsn)), "runs": _runs(crew_runs.RUNS),
             "traces": _traces(s)}
    return {"data": _digest(*(parts[k] for k in ("graph", "baseline", "ontology", "documents", "chunks"))),
            "work": _digest(parts["tasks"], parts["runs"], parts["traces"]), "parts": parts}
