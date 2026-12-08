"""`tasks clear` (esamkit.tasks.clear_history) with a stand-in queue: no database."""

import pytest

from esamkit.tasks import FINISHED, clear_history


class Queue:
    def __init__(self, n):
        self.n, self.calls = n, []

    def clear(self, statuses, older_than_days=None, dry_run=False):
        self.calls.append((tuple(statuses), older_than_days, dry_run))
        return self.n


def test_without_yes_nothing_is_removed():
    q = Queue(4)
    text, rc = clear_history(q)
    assert q.calls == [(FINISHED, None, True)]                      # asked only to count
    assert text.startswith("4 finished task(s) (done, failed, cancelled) would be removed") and "add --yes" in text
    assert rc == 1                                                  # there was something to remove
    assert clear_history(Queue(0))[1] == 0


def test_yes_removes_and_says_what_stays():
    q = Queue(4)
    text, rc = clear_history(q, yes=True)
    assert q.calls == [(FINISHED, None, False)] and rc == 0
    assert text.startswith("Removed 4 finished task(s)") and "Queued and running tasks" in text and "work/runs/" in text


def test_status_and_age_are_passed_on():
    q = Queue(2)
    text, _ = clear_history(q, status="failed", older_than_days=7, yes=True)
    assert q.calls == [(("failed",), 7, False)]
    assert text.startswith("Removed 2 failed task(s) older than 7 days")


@pytest.mark.parametrize("status", ["queued", "running", "nonsense"])
def test_only_finished_statuses_can_be_cleared(status):
    q = Queue(1)
    with pytest.raises(ValueError, match="never cleared"):
        clear_history(q, status=status, yes=True)
    assert q.calls == []
