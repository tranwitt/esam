"""
The task list: crew work queued in PostgreSQL and done by a worker.

An SE (or the Cockpit) adds a task; a worker claims the oldest,
highest-priority one, runs it, and records the outcome and the run it made.
Several workers can run at once: a claim locks the row, so no two take the
same task.

    kind      what the worker does                      payload
    review    Pipeline A up to the SE's approval         {"file": path, "set": ["revision=A", ...]}
    approve   the SE's approval → ingest + verify        {"run": run id, "note": text}
    author    Pipeline B: SRS draft + evidence pack      {"brief": path}
    ask       a question to the three agents             {"question": text}
    env       the environment check                      {}
    traces    suggest a parent for every requirement     {"only": document id or "", "k": 3, "min_score": 0.3}
              that has none (no agent, no chat model);
              an SE confirms or rejects each in the Cockpit
    autolink  link the clear cases automatically, as     {"only": document id or "", "level": strict | standard |
              one batch that can be undone; with         loose, "preview": bool}
              "preview" it only says what it would do

Statuses: queued → running → done | failed; queued → cancelled. A task that
ends waiting for a person (a review awaiting approval) is `done`, and its
`outcome` says what the person must do next. The worker never approves
anything: an `approve` task is the SE's own decision.

    python -m crew.main tasks add review work/inbox/STD-BRK-001.md
    python -m crew.main tasks list
    python -m crew.main tasks clear --yes # remove finished tasks (the history); queued and running ones stay
    python -m crew.main tasks clear --yes --reset-numbers   # ... and start the task numbers again at 1
    python -m crew.main worker            # loop;  --once: one task and stop
"""

import json
import socket
import traceback
from typing import Callable

KINDS = ("review", "approve", "author", "ask", "env", "traces", "autolink")
FINISHED = ("done", "failed", "cancelled")      # the history: tasks no worker will touch again

SCHEMA = """
CREATE TABLE IF NOT EXISTS esam_tasks (
    id           BIGSERIAL PRIMARY KEY,
    kind         TEXT NOT NULL,
    payload      JSONB NOT NULL DEFAULT '{}',
    status       TEXT NOT NULL DEFAULT 'queued',   -- queued | running | done | failed | cancelled
    priority     INTEGER NOT NULL DEFAULT 0,       -- higher first
    created_by   TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    environment  TEXT NOT NULL DEFAULT '',
    worker       TEXT NOT NULL DEFAULT '',
    started_at   TIMESTAMPTZ,
    finished_at  TIMESTAMPTZ,
    attempts     INTEGER NOT NULL DEFAULT 0,
    run_id       TEXT NOT NULL DEFAULT '',
    outcome      TEXT NOT NULL DEFAULT '',         -- one line for people
    result       JSONB NOT NULL DEFAULT '{}',
    error        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS esam_tasks_queue ON esam_tasks (status, priority DESC, id);
"""

_COLS = ("id", "kind", "payload", "status", "priority", "created_by", "created_at", "environment", "worker",
         "started_at", "finished_at", "attempts", "run_id", "outcome", "result", "error")


class TaskQueue:
    def __init__(self, dsn: str):
        if not dsn:
            raise ValueError("the task list needs a PostgreSQL database (the profile has none)")
        self.dsn = dsn
        with self._conn() as c:
            c.execute(SCHEMA)

    def _conn(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row)

    def add(self, kind: str, payload: dict, created_by: str = "", priority: int = 0, environment: str = "") -> int:
        if kind not in KINDS:
            raise ValueError(f"unknown task kind {kind!r}; one of {KINDS}")
        with self._conn() as c:
            return c.execute("INSERT INTO esam_tasks (kind, payload, created_by, priority, environment) "
                             "VALUES (%s, %s::jsonb, %s, %s, %s) RETURNING id",
                             (kind, json.dumps(payload), created_by, priority, environment)).fetchone()["id"]

    def claim(self, worker: str, kinds: tuple[str, ...] = KINDS) -> dict | None:
        """Take the next queued task (highest priority, then oldest) and mark it running."""
        with self._conn() as c:
            row = c.execute(
                f"""UPDATE esam_tasks SET status = 'running', worker = %s, started_at = now(), attempts = attempts + 1
                    WHERE id = (SELECT id FROM esam_tasks WHERE status = 'queued' AND kind = ANY(%s)
                                ORDER BY priority DESC, id LIMIT 1 FOR UPDATE SKIP LOCKED)
                    RETURNING {', '.join(_COLS)}""", (worker, list(kinds))).fetchone()
        return dict(row) if row else None

    def finish(self, task_id: int, ok: bool, run_id: str = "", outcome: str = "", result: dict | None = None,
               error: str = "") -> None:
        with self._conn() as c:
            c.execute("UPDATE esam_tasks SET status = %s, finished_at = now(), run_id = %s, outcome = %s, "
                      "result = %s::jsonb, error = %s WHERE id = %s",
                      ("done" if ok else "failed", run_id, outcome[:500], json.dumps(result or {}, default=str),
                       error[-4000:], task_id))

    def cancel(self, task_id: int) -> bool:
        with self._conn() as c:
            return c.execute("UPDATE esam_tasks SET status = 'cancelled', finished_at = now() "
                             "WHERE id = %s AND status = 'queued'", (task_id,)).rowcount == 1

    def requeue(self, task_id: int) -> bool:
        """Put a failed (or stuck running) task back in the queue."""
        with self._conn() as c:
            return c.execute("UPDATE esam_tasks SET status = 'queued', worker = '', error = '' "
                             "WHERE id = %s AND status IN ('failed', 'running')", (task_id,)).rowcount == 1

    def clear(self, statuses: tuple[str, ...] = FINISHED, older_than_days: float | None = None,
              dry_run: bool = False) -> int:
        """Remove finished tasks (done, failed, cancelled) from the list; returns how many.
        Queued and running tasks are never removed. `older_than_days` keeps the recent
        ones; `dry_run` only counts. Run folders (work/runs/) are not touched."""
        statuses = tuple(statuses)
        if not statuses or set(statuses) - set(FINISHED):
            raise ValueError(f"only finished tasks can be cleared: {', '.join(FINISHED)}")
        where, params = "status = ANY(%s)", [list(statuses)]
        if older_than_days is not None:
            where += " AND COALESCE(finished_at, created_at) < now() - make_interval(secs => %s)"
            params.append(float(older_than_days) * 86400)
        with self._conn() as c:
            if dry_run:
                return c.execute(f"SELECT count(*) AS n FROM esam_tasks WHERE {where}", params).fetchone()["n"]
            return c.execute(f"DELETE FROM esam_tasks WHERE {where}", params).rowcount

    def reset_numbers(self) -> dict:
        """Start task numbers again: the next task gets 1 when the list is empty. Tasks still in the
        list keep their numbers, so with any left the next number is the one after the highest
        (a number is never given twice). Returns {"next": the next task's number, "kept": tasks left}."""
        with self._conn() as c, c.transaction():
            c.execute("LOCK TABLE esam_tasks IN EXCLUSIVE MODE")      # no task is added between reading the highest and setting the next
            row = c.execute("SELECT count(*) AS kept, COALESCE(max(id), 0) + 1 AS next FROM esam_tasks").fetchone()
            c.execute("SELECT setval(pg_get_serial_sequence('esam_tasks', 'id'), %s, false)", (row["next"],))
        return {"next": row["next"], "kept": row["kept"]}

    def get(self, task_id: int) -> dict | None:
        with self._conn() as c:
            row = c.execute(f"SELECT {', '.join(_COLS)} FROM esam_tasks WHERE id = %s", (task_id,)).fetchone()
        return dict(row) if row else None

    def list(self, status: str | None = None, limit: int = 30) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(f"SELECT {', '.join(_COLS)} FROM esam_tasks"
                             + (" WHERE status = %s" if status else "") + " ORDER BY id DESC LIMIT %s",
                             ((status, limit) if status else (limit,))).fetchall()
        return [dict(r) for r in rows]


def numbering_line(reset: dict) -> str:
    """What reset_numbers did, in words."""
    if reset["kept"]:
        return (f"Task numbers continue at {reset['next']}: {reset['kept']} queued or running task(s) keep their numbers, "
                "and a number is never given twice.")
    return "Task numbers start again: the next task is number 1."


def clear_history(queue, status: str | None = None, older_than_days: float | None = None, yes: bool = False,
                  reset_numbers: bool = False) -> tuple[str, int]:
    """`tasks clear`: (what to print, exit code). Without `yes` nothing is removed:
    the count is shown, and the exit code is 1 when there was something to remove.
    `reset_numbers` also starts the task numbers again (see TaskQueue.reset_numbers)."""
    if status and status not in FINISHED:
        raise ValueError(f"--status is one of {', '.join(FINISHED)}; queued and running tasks are never cleared")
    statuses = (status,) if status else FINISHED
    what = (f"{status} task(s)" if status else "finished task(s) (done, failed, cancelled)") + (
        f" older than {older_than_days:g} days" if older_than_days is not None else "")
    if not yes:
        n = queue.clear(statuses, older_than_days, dry_run=True)
        return (f"{n} {what} would be removed from the task list" + (", and the task numbers would start again" if reset_numbers else "")
                + ". Nothing was changed: add --yes to do it."), 1 if n or reset_numbers else 0
    n = queue.clear(statuses, older_than_days)
    text = (f"Removed {n} {what} from the task list. Queued and running tasks, and the run folders in "
            "work/runs/, are untouched.")
    if reset_numbers:
        text += " " + numbering_line(queue.reset_numbers())
    forget_output(queue)
    return text, 0


def forget_output(queue) -> None:
    """Drop the kept output (esamkit/task_output.py) of tasks that are no longer in the list, so that a task
    that later gets the same number does not show it."""
    from . import task_output
    try:
        task_output.prune({t["id"] for t in queue.list(limit=100000)})
    except Exception:  # noqa: BLE001  tidying up never fails a clear
        pass


def worker_name() -> str:
    import os
    return f"{socket.gethostname()}:{os.getpid()}"


# A handler runs one task and returns {"ok", "run_id", "outcome", "result"}.
Handler = Callable[[dict], dict]


def process_one(queue: TaskQueue, handlers: dict[str, Handler], worker: str | None = None) -> dict | None:
    """Claim one task, run its handler, record the outcome. Returns the finished
    task, or None if the queue is empty. A handler that raises (or calls
    sys.exit) fails the task with the reason; the worker carries on."""
    task = queue.claim(worker or worker_name(), tuple(handlers))
    if task is None:
        return None
    try:
        out = handlers[task["kind"]](task)
        queue.finish(task["id"], bool(out.get("ok")), out.get("run_id", ""), out.get("outcome", ""), out.get("result"))
    except SystemExit as e:                     # the crew commands exit with a reason on a refusal
        queue.finish(task["id"], False, outcome=f"stopped: {e.code}" if not isinstance(e.code, int) else "stopped",
                     error=str(e.code))
    except Exception as e:
        queue.finish(task["id"], False, outcome=f"{type(e).__name__}: {e}"[:500], error=traceback.format_exc())
    return queue.get(task["id"])
