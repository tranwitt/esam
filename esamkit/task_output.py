"""What a task says while it runs, kept so the Cockpit can show it.

A worker writes one line at a time to work/tasks/<task id>.log; the Cockpit, which reads the same folder,
shows the lines as they arrive. Only tasks that report their work use it (traces, autolink): the crew's
runs have their own terminal log in the run folder.

    say = writer(task_id)       start a task's output (anything an earlier task of that number left is dropped)
    say("  link  A -> B  0.82")
    read(task_id, after=120)    the lines from the 121st on
    summary(task_id)            how many lines there are and the last one
"""

from __future__ import annotations

from pathlib import Path

from .config import PROJECT_ROOT

FOLDER = PROJECT_ROOT / "work" / "tasks"


def path(task_id: int, folder: Path | None = None) -> Path:
    return (folder or FOLDER) / f"{int(task_id)}.log"


def writer(task_id: int, also=None, folder: Path | None = None):
    """Start the output of a task and return `say(text)`, which adds a line to it at once.
    `also(text)`: told the same (a worker prints it to its own terminal)."""
    file = path(task_id, folder)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("", encoding="utf-8")

    def say(text: str) -> None:
        with file.open("a", encoding="utf-8") as f:           # opened per line: a reader sees it at once
            f.write(str(text).rstrip("\n") + "\n")
        if also:
            also(text)
    return say


def read(task_id: int, after: int = 0, limit: int = 2000, folder: Path | None = None) -> dict:
    """{"lines": up to `limit` lines after the first `after`, "after": where to read on from, "total", "more"}.
    A task with no output has none."""
    try:
        lines = path(task_id, folder).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    after = max(0, min(int(after), len(lines)))
    part = lines[after:after + max(1, int(limit))]
    return {"lines": part, "after": after + len(part), "total": len(lines), "more": after + len(part) < len(lines)}


def summary(task_id: int, folder: Path | None = None) -> dict | None:
    """{"lines": how many, "last": the last one}, or None when the task has written nothing."""
    try:
        data = path(task_id, folder).read_bytes()
    except OSError:
        return None
    if not data.strip():
        return None
    last = data.rstrip(b"\n").rsplit(b"\n", 1)[-1].decode("utf-8", "replace").strip()
    return {"lines": data.count(b"\n"), "last": last}


def prune(keep: set[int], folder: Path | None = None) -> int:
    """Remove the output of every task not in `keep` (the tasks still in the list). Returns how many."""
    gone = 0
    for file in (folder or FOLDER).glob("*.log"):
        if not file.stem.isdigit() or int(file.stem) not in keep:
            file.unlink(missing_ok=True)
            gone += 1
    return gone
