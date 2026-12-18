"""The recommendation on an incoming document is decided by rules from the
deterministic checks (esamkit/recommendation.py), not by the model. The model
gives only the pass-criteria verdict of each test case.

The broken documents below make the review report each kind of issue it
knows; every one must have a rule, so a new kind of issue is never passed
over without the SE seeing it."""

import json

import pytest

from esamkit.baseline import load_baseline
from esamkit.config import settings
from esamkit.intake import ontology_check, review_document
from esamkit.ontology import load_ontology
from esamkit.recommendation import (DO_NOT_INGEST, INGEST, classify, decide, render, verdicts_from,
                                    without_model_recommendation)
from esamkit.traceability import load_traceability
from tests.test_trace_suggestions import Graph

LESSON_STD = (settings.documents_dir.parent.parent / "lessons" / "06_missing_document" / "staged" / "STD-BRK-001.md")


class G(Graph):
    """The stand-in graph, plus what review_document asks of it."""

    def verified_by(self, requirement):
        return [{"eid": e.from_eid, "document": self.vertices[e.from_eid].props.get("source_artifact")}
                for e in self.edges if e.type == "VERIFIES" and e.to_eid == requirement]

    def untested_requirements(self):
        tested = {e.to_eid for e in self.edges if e.type == "VERIFIES"}
        return [{"eid": i, "subsystem": v.props.get("subsystem"), "document": v.props.get("source_artifact")}
                for i, v in self.vertices.items() if v.label == "Requirement" and i not in tested]


@pytest.fixture(scope="module")
def graph():
    base = load_baseline(settings.baseline_yaml)
    g = G(list(base.vertices))
    g.edges = list(base.edges)
    load_traceability(g, base, settings.documents_dir)
    return g


def entry(doc_id, kind, owner, revision="A"):
    return {"id": doc_id, "name": "Test document", "type": kind, "revision": revision, "attached_to": owner,
            "file": f"{doc_id}.md"}


def review(graph, text, e):
    return review_document(text, e, graph, settings)


def ontology(e):
    return ontology_check(load_ontology(settings.ontology_yaml), settings.baseline_yaml, e)


BROKEN_SRS = """# SRS-BRK-002 — Brake Control ECU Software Requirements, part 2

## 1. Requirements

- **SW-SRS-BRK-050** The software shall log every wheel-lock event within 10 ms.
  Traces to: SYS-SSDD-SUSP-040
- **SW-SRS-BRK-050** The software shall log every pressure release within 10 ms.
  Traces to: SYS-SSDD-SUSP-040
- **SW-SRS-BRK-051** The software logs faults.
  Traces to: SYS-SSDD-SUSP-040
- **SW-SRS-BRK-010** The software shall execute the control loop every 5 ms.
  Traces to: SYS-SSDD-SUSP-040
- **SYS-SSDD-BRK-052** The Brake Control ECU shall weigh less than 2 kg.
- **SRS-BRK-053** The software shall report its version on request within 1 s.
  Traces to: SYS-SSDD-SUSP-040 | Level: firmware
- **SW-SRS-BRK-054** The software shall store fault codes for 30 days.
  Traces to: SYS-SSDD-SUSP-099, SW-SRS-BRK-011, ICD-XYZ-001 §2
- **SW-SRS-BRK-055** The software shall accept a calibration file within 5 s.
"""

BROKEN_STD = """# STD-BRK-002 — Brake Control ECU Software Test Description, part 2

## TC-BRK-060 — Event log timing

Method: Test.
Pass criteria: every event logged within 10 ms.

## TC-BRK-061 — Version report

Verifies: SW-SRS-BRK-099.
Pass criteria: version reported within 1 s.

## TC-BRK-062 — Pressure release

Verifies: SW-SRS-BRK-011.
Method: Test.

## TC-BRK-062 — Pressure release again

Verifies: SW-SRS-BRK-011.
Method: Test.
Pass criteria: release within 15 ms.
"""

BROKEN_ICD = """# ICD-BRK-002 — Brake Control ECU interface, part 2

## 1. Messages

The brake ECU sends EBC2 to SUB-XYZ-NOPE as described in ICD-NOPE-009, and applies SW-SRS-BRK-998.
The message carries wheel speeds and is sent every 100 ms by the brake ECU to the cluster.
"""

BROKEN_STR = """# STR-BRK-001 — Brake Control ECU Software Test Report

## 1. Results

| Test case | Result |
|---|---|
| TC-BRK-010 | Pass |
| TC-BRK-010 | Fail |
| TC-BRK-777 | Pass |
"""


@pytest.mark.parametrize("text, e", [
    (BROKEN_SRS, entry("SRS-BRK-002", "srs", "SUB-BRK-ECU")),
    (BROKEN_STD, entry("STD-BRK-002", "std", "SUB-BRK-ECU")),
    (BROKEN_ICD, entry("ICD-BRK-002", "icd", "SUB-BRK-ECU")),
    (BROKEN_STR, entry("STR-BRK-001", "str", "SUB-BRK-ECU")),
    ("# STR-BRK-003 — Empty report\n", entry("STR-BRK-003", "str", "SUB-BRK-ECU")),
    ("# SRS-BRK-004 — Nothing\n\nNothing here yet.\n", entry("SRS-BRK-004", "srs", "SUB-BRK-ECU")),
])
def test_every_issue_the_review_reports_has_a_rule(graph, text, e):
    issues = review(graph, text, e)["issues"]
    assert issues                                                         # the document is broken
    assert [i for i in issues if classify(i)[0] == "unknown"] == []


def test_a_broken_srs_is_stopped_for_the_right_reasons(graph):
    e = entry("SRS-BRK-002", "srs", "SUB-BRK-ECU")
    d = decide(ontology(e), review(graph, BROKEN_SRS, e))
    assert d["recommendation"] == DO_NOT_INGEST
    stops = "\n".join(d["blocks"])
    assert "a requirement id is used twice: SW-SRS-BRK-050" in stops
    assert "not a 'shall' statement, so it cannot be tested: SW-SRS-BRK-051" in stops
    assert "already specified in another document: SW-SRS-BRK-010" in stops
    assert "in the wrong document: SYS-SSDD-BRK-052" in stops
    assert "traces to one at its own level: SW-SRS-BRK-054" in stops
    assert "no system requirement above it" not in stops
    notes = "\n".join(d["notes"])
    assert "no system requirement above it (`traces suggest` after the ingest)" in notes and "SW-SRS-BRK-055" in notes
    assert "no level marker" in notes and "a trace names a requirement not ingested yet: SW-SRS-BRK-054" in notes


def test_orphans_are_a_note_unless_set_to_stop_it(graph):
    e = entry("SRS-BRK-002", "srs", "SUB-BRK-ECU")
    text = ("# SRS-BRK-002 — Part 2\n\n## 1. Requirements\n\n- **SW-SRS-BRK-055** The software shall accept a "
            "calibration file from the maintenance port within 5 s of the request and confirm it on the bus.\n")
    r = review(graph, text, e)
    d = decide(ontology(e), r)
    assert d["recommendation"] == INGEST and any("no system requirement above it" in n for n in d["notes"])
    assert decide(ontology(e), r, orphans_block=True)["recommendation"] == DO_NOT_INGEST


# ── Test descriptions: the model's verdicts ──────────────────────────────────

def test_the_lesson_std_is_recommended_whatever_is_still_untested(graph):
    """The case the model got wrong twice: all four MATCH, five requirements remain untested, the DID's
    headings are missing. Those last two are notes."""
    e = entry("STD-BRK-001", "std", "SUB-BRK-ECU")
    r = review(graph, LESSON_STD.read_text(), e)
    verdicts = {c["id"]: "MATCHES" for c in r["test_cases"]}
    d = decide(ontology(e), r, verdicts)
    assert d["recommendation"] == INGEST and d["blocks"] == [] and d["se_decides"] == []
    assert any("still untested" in n for n in d["notes"]) and any("no heading of their own" in n for n in d["notes"])


def test_a_weaker_test_case_stops_it_and_an_unclear_one_is_noted(graph):
    e = entry("STD-BRK-001", "std", "SUB-BRK-ECU")
    r = review(graph, LESSON_STD.read_text(), e)
    d = decide(ontology(e), r, {"TC-BRK-010": "MATCHES", "TC-BRK-011": "WEAKER", "TC-BRK-021": "STRICTER"})
    assert d["recommendation"] == DO_NOT_INGEST
    assert d["blocks"] == ["a test case's pass criteria are WEAKER than the requirement it verifies: TC-BRK-011"]
    assert d["verdicts"]["TC-BRK-030"] == "UNCLEAR" and any("UNCLEAR" in n and "TC-BRK-030" in n for n in d["notes"])


def test_verdicts_are_read_from_the_models_review():
    text = """| Test case | Requirement | Verdict |
|---|---|---|
| TC-BRK-010 | SW-SRS-BRK-010 | MATCHES |
| TC-BRK-011 | SW-SRS-BRK-011 | Stricter |
TC-BRK-010 and TC-BRK-011 both look fine (MATCHES)
VERDICT TC-BRK-021: WEAKER
VERDICT TC-BRK-030: MATCHES
VERDICT TC-BRK-030: UNCLEAR
"""
    got = verdicts_from(text, ["TC-BRK-010", "TC-BRK-011", "TC-BRK-021", "TC-BRK-030", "TC-BRK-040"])
    assert got == {"TC-BRK-010": "MATCHES", "TC-BRK-011": "STRICTER", "TC-BRK-021": "WEAKER",
                   "TC-BRK-030": "UNCLEAR",                                # two verdicts: the weaker one
                   "TC-BRK-040": "UNCLEAR"}                                # none given


# ── The rest ─────────────────────────────────────────────────────────────────

def test_an_ontology_error_stops_it(graph):
    e = entry("SRS-BRK-001", "srs", "SUB-BRK-ECU")                      # already in the baseline at A
    d = decide(ontology(e), {"type": "srs", "issues": []})
    assert d["recommendation"] == DO_NOT_INGEST and d["blocks"][0].startswith("ontology: already in the baseline")


def test_an_issue_with_no_rule_is_for_the_se_and_stops_it():
    d = decide({"ok": True, "findings": []}, {"type": "sdd", "issues": ["something new that no rule knows"]})
    assert d["recommendation"] == DO_NOT_INGEST and d["se_decides"] == ["something new that no rule knows"]
    assert "Issues ESAM has no rule for" in render(d)


def test_a_failed_test_in_a_report_is_a_note():
    d = decide({"ok": True, "findings": []},
               {"type": "str", "issues": [], "requirements_with_a_failed_test": ["SW-SRS-BRK-010"]})
    assert d["recommendation"] == INGEST and "failed test: SW-SRS-BRK-010" in d["notes"][0]


def test_the_section_replaces_the_models_own_line():
    model = "# Approval request\n\nAll good.\n\n**RECOMMENDATION: DO NOT INGEST**\n"
    d = decide({"ok": True, "findings": []}, {"type": "sdd", "issues": []})
    out = without_model_recommendation(model) + "\n\n" + render(d)
    assert out.count("RECOMMENDATION:") == 1 and out.rstrip().endswith("RECOMMENDATION: INGEST")
    assert "not by the model" in out


# ── In the review command ────────────────────────────────────────────────────

def test_the_review_command_records_the_rules_decision(graph, tmp_path):
    from crew import main

    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "STD-BRK-001.md").write_text(LESSON_STD.read_text())
    (folder / "a2_document_review.md").write_text("VERDICT TC-BRK-010: MATCHES\nVERDICT TC-BRK-011: MATCHES\n"
                                                  "VERDICT TC-BRK-021: MATCHES\nVERDICT TC-BRK-030: STRICTER\n")
    state = {"entry": entry("STD-BRK-001", "std", "SUB-BRK-ECU"), "document": "STD-BRK-001.md"}
    wb = type("WB", (), {"graph": graph, "s": settings, "onto": load_ontology(settings.ontology_yaml),
                         "document_text": lambda self: (folder / "STD-BRK-001.md").read_text()})()
    out = main._recommend(wb, folder, state, "# Request\n\nRECOMMENDATION: DO NOT INGEST (untested requirements)")
    assert state["recommendation"] == INGEST and state["model_recommendation"] == "DO NOT INGEST"
    assert state["decision"]["verdicts"]["TC-BRK-030"] == "STRICTER"
    assert out.rstrip().endswith("RECOMMENDATION: INGEST") and out.count("RECOMMENDATION:") == 1
    json.dumps(state)                                                     # state.json can hold it


def test_a_request_the_model_put_in_a_code_block_is_unwrapped():
    model = "```markdown\n# Approval request\n\nAll good.\n```\n"
    assert without_model_recommendation(model) == "# Approval request\n\nAll good."
    kept = "# Request\n\n```\nsome quoted text\n```\n\nMore."
    assert without_model_recommendation(kept) == kept                     # a block inside it stays
