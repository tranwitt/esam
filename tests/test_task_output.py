"""What a traces or autolink task says while it runs, kept for the Cockpit (esamkit/task_output.py)."""

from pathlib import Path

from esamkit import task_output, tasks

PAGE = (Path(__file__).parent.parent / "cockpit" / "static" / "index.html").read_text()


def test_lines_are_kept_as_they_are_said_and_read_from_where_the_reader_was(tmp_path):
    heard = []
    say = task_output.writer(7, also=heard.append, folder=tmp_path)
    assert task_output.summary(7, tmp_path) is None and task_output.read(7, folder=tmp_path)["lines"] == []
    say("Reading the wording of 10 requirement(s)...")
    say("  link     A -> B  0.82\n")
    assert task_output.path(7, tmp_path).read_text() == "Reading the wording of 10 requirement(s)...\n  link     A -> B  0.82\n"    # on disk at once
    assert heard == ["Reading the wording of 10 requirement(s)...", "  link     A -> B  0.82\n"]
    assert task_output.summary(7, tmp_path) == {"lines": 2, "last": "link     A -> B  0.82"}
    got = task_output.read(7, folder=tmp_path)
    assert got == {"lines": ["Reading the wording of 10 requirement(s)...", "  link     A -> B  0.82"], "after": 2, "total": 2, "more": False}
    say("Checked in the graph: 1 of 1 link(s) made.")
    assert task_output.read(7, after=got["after"], folder=tmp_path) == {"lines": ["Checked in the graph: 1 of 1 link(s) made."], "after": 3, "total": 3, "more": False}
    assert task_output.read(7, after=0, limit=2, folder=tmp_path)["more"] is True
    assert task_output.read(8, folder=tmp_path) == {"lines": [], "after": 0, "total": 0, "more": False}        # a task that said nothing
    # a later task with the same number starts clean
    task_output.writer(7, folder=tmp_path)("new")
    assert task_output.read(7, folder=tmp_path)["lines"] == ["new"]


def test_output_of_tasks_no_longer_listed_is_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(task_output, "FOLDER", tmp_path)
    for n in (1, 2, 3):
        task_output.writer(n)("x")

    class Queue:
        def list(self, status=None, limit=30):
            return [{"id": 2}]
    tasks.forget_output(Queue())
    assert sorted(f.name for f in tmp_path.iterdir()) == ["2.log"]

    class Broken:
        def list(self, **k):
            raise RuntimeError("no database")
    tasks.forget_output(Broken())                               # tidying up never fails a clear


def test_the_worker_keeps_the_output_and_the_cockpit_shows_it():
    main = (Path(__file__).parent.parent / "crew" / "main.py").read_text()
    assert 'say = task_output.writer(task["id"], also=lambda text: print(text, flush=True))' in main
    app = (Path(__file__).parent.parent / "cockpit" / "app.py").read_text()
    assert '@app.get("/api/tasks/{task_id}/output")' in app and 't["output"] = task_output.summary(t["id"])' in app
    assert "api/tasks/${id}/output?after=${seen.after}" in PAGE and "outputOpen.forEach(followOutput)" in PAGE and "t.output.last" in PAGE
