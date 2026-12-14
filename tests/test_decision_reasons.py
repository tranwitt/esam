"""The reason an SE gives when approving or rejecting a run is kept with the run and listed in the Cockpit:
who decided, when, what, why, and whether an approval went against the reviewer's recommendation."""

import json

import pytest

from esamkit import runs
from esamkit.config import PROJECT_ROOT

PAGE = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()
RUN = "20261214_090000_review_SSDD-LTV-001_ab12"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "RUNS", tmp_path)
    f = tmp_path / RUN
    f.mkdir()
    (f / "state.json").write_text(json.dumps({"run_id": RUN, "state": "awaiting_approval", "recommendation": "DO NOT INGEST",
                                              "entry": {"id": "SSDD-LTV-001"}}))
    return f


def test_a_rejection_is_kept_with_its_reason(folder):
    runs.reject(RUN, "T. Witt", "  Section 4 allocates two functions to no subsystem.  ")
    got = runs.summary(folder)
    assert got["state"] == "rejected" and got["approval"]["note"] == "Section 4 allocates two functions to no subsystem."
    assert [(d["decision"], d["by"], d["note"], d["against_recommendation"]) for d in got["decisions"]] == [
        ("rejected", "T. Witt", "Section 4 allocates two functions to no subsystem.", False)]
    assert got["decisions"][0]["at"]
    with pytest.raises(ValueError, match="who rejects it and why"):
        runs.reject(RUN, "T. Witt", "   ")                       # a rejection always has a reason


def test_every_decision_on_a_run_is_kept(folder):
    state = json.loads((folder / "state.json").read_text())
    first = {"decision": "approved", "by": "A. Chen", "at": "2026-12-14T09:30:00", "note": "Gap accepted by the chief.", "against_recommendation": True}
    runs.record_decision(state, first)
    again = {"decision": "approved", "by": "A. Chen", "at": "2026-12-14T09:40:00", "note": "", "against_recommendation": True}
    runs.record_decision(state, again)                           # its ingest was refused and undone; approved again
    assert state["approval"] == again and state["decisions"] == [first, again]
    (folder / "state.json").write_text(json.dumps(state))
    listed = runs.summary(folder)["decisions"]
    assert [(d["note"], d["against_recommendation"]) for d in listed] == [("Gap accepted by the chief.", True), ("", True)]


def test_a_run_decided_before_the_history_was_kept_still_lists_its_decision(folder):
    state = json.loads((folder / "state.json").read_text())
    state["approval"] = {"decision": "approved", "by": "A. Chen", "at": "2026-12-01T10:00:00", "note": "ok"}
    (folder / "state.json").write_text(json.dumps(state))
    assert [(d["decision"], d["note"], d["against_recommendation"]) for d in runs.summary(folder)["decisions"]] == [("approved", "ok", False)]
    runs.record_decision(state, {"decision": "rejected", "by": "B", "at": "x", "note": "no"})
    assert [d["decision"] for d in state["decisions"]] == ["approved", "rejected"]       # the old one is not lost
    assert runs.decisions_of({}) == []


def test_the_cockpit_lists_the_reason():
    assert "function decisionsOf(r)" in PAGE
    assert PAGE.count("decisionsOf(r)") == 3                     # its definition, the run list and the decision card
    assert '"Reason: ", h("q", {}, d.note)' in PAGE and '"No reason was given."' in PAGE
    assert '" against the recommendation"' in PAGE
    assert 't.kind === "approve" && (t.payload.note || t.payload.against_recommendation)' in PAGE     # the task list
    assert "pending.payload.note ?" in PAGE                      # the card of an approval that is queued
    assert "`${r.approval.decision} by ${r.approval.by}`" not in PAGE       # it used to say only who
    main = (PROJECT_ROOT / "crew" / "main.py").read_text()
    assert "record_decision(state, {\"decision\": \"approved\"" in main
