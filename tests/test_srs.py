"""Pipeline B's deterministic core: the brief, the SRS lint and the evidence
pack, without any agent. Uses the committed brief and a reference draft."""

import pytest
import yaml

from esamkit.config import PROJECT_ROOT
from esamkit.ontology import default_ontology
from esamkit.srs import check_brief, check_srs, evidence_pack, load_brief
from esamkit.standards import default_library
from esamkit.traceability import read_requirements

BRIEF = PROJECT_ROOT / "data" / "briefs" / "SRS-ENG-001.yaml"
DRAFT = (PROJECT_ROOT / "tests" / "fixtures" / "SRS-ENG-001_reference.md").read_text()


SYSTEM = {"SYS-SSDD-LTV-040": "The lead variant shall reduce engine torque, through its Engine Control Module, when the brake ECU requests traction control.",
          "SYS-SSDD-LTV-041": "The lead variant shall keep its engine controlled, in a defined degraded mode, when the Engine Control Module loses the J1939 backbone.",
          "SYS-SSDD-LTV-042": "The lead variant shall withdraw engine braking while the brake ECU reports anti-lock control active.",
          "SYS-SSDD-LTV-043": "The lead variant's electronic control units shall exchange data with one another only over the J1939 backbone."}


class _Graph:
    """Just enough graph: the subsystem under its system and vehicle, its candidate EBC1 interface, one brake
    requirement, and the system requirements the variant's SSDD states (SSDD-LTV-001 §7, already ingested)."""
    def snapshot(self):
        system = [{"eid": i, "label": "Requirement", "props": {"level": "system", "text": text, "source_artifact": "SSDD-LTV-001",
                                                               "subsystem": "VAR-001"}} for i, text in SYSTEM.items()]
        return {"vertices": [{"eid": "SUB-ENG-ECM", "label": "Subsystem", "props": {}},
                             {"eid": "SW-SRS-BRK-011", "label": "Requirement",
                              "props": {"source_artifact": "SRS-BRK-001", "level": "software"}}] + system,
                "edges": [{"type": "INTERFACES_WITH", "from_eid": "SUB-J1939-BB", "to_eid": "SUB-ENG-ECM",
                           "props": {"message": "EBC1 (PGN 61441)"}},
                          {"type": "PART_OF", "from_eid": "SUB-ENG-ECM", "to_eid": "SYS-PWR", "props": {}},
                          {"type": "PART_OF", "from_eid": "SYS-PWR", "to_eid": "VAR-001", "props": {}}]}


@pytest.fixture(scope="module")
def ctx():
    brief = load_brief(BRIEF)
    lib, onto = default_library(), default_ontology()
    return brief, check_brief(brief, lib, onto), lib, onto


def _lint(ctx, text):
    brief, a, lib, onto = ctx
    return check_srs(text, brief, a, _Graph(), lib, onto)


def _rules(r):
    return {(f["rule"], f["where"]) for f in r["findings"] if f["level"] == "error"}


def test_brief_swci_from_table_v(ctx):
    a = ctx[1]
    assert a["ok"] and a["csci_swci"] == "SwCI 2"
    assert {x["id"]: x["swci"] for x in a["ssfs"]} == {"SSF-ENG-01": "SwCI 2", "SSF-ENG-02": "SwCI 3", "SSF-ENG-03": "SwCI 2"}
    assert any("3.2.31" in f["basis"] for f in a["findings"])      # baseline says not safety-critical


def test_reference_draft_passes(ctx):
    r = _lint(ctx, DRAFT)
    assert r["ok"], [f for f in r["findings"] if f["level"] == "error"]
    # an SRS holds software requirements only; each sits under a system requirement the variant's SSDD states
    assert len(r["requirements"]) == 4 and r["levels"] == {"system": 0, "software": 4}
    assert r["parents"] == {"SW-SRS-ENG-010": ["SYS-SSDD-LTV-040"], "SW-SRS-ENG-030": ["SYS-SSDD-LTV-043"],
                            "SW-SRS-ENG-020": ["SYS-SSDD-LTV-042"], "SW-SRS-ENG-021": ["SYS-SSDD-LTV-041"]}
    assert not [f for f in r["findings"] if f["rule"] in ("requirement level", "flow-down")]      # ids, wording and traces agree


@pytest.mark.parametrize("change,expect", [
    (("Basis: MIL-STD-882E 4.4.2, DI-IPSC-81433A 3.7", "Basis: MIL-STD-882E 4.4.7"), ("standards trace", "SW-SRS-ENG-020")),
    (("Safety: SwCI 2 | Timing: 20 ms max", "Safety: SwCI 3 | Timing: 20 ms max"), ("safety", "SW-SRS-ENG-020")),
    (("Traces to: SSF-ENG-03, ICD-ENG-001 §2.1", "Traces to: ICD-ENG-001 §2.9"), ("traceability", "SW-SRS-ENG-021")),
    (("### 3.6 Adaptation requirements\n\nNo requirements.\n", ""), ("outline", "3.6")),
    (("### 3.8 Security and privacy requirements\n\nNo requirements.", "### 3.8 Security and privacy requirements\n"), ("outline", "3.8")),
    (("Safety: SwCI 3 | Verification: T |", "Safety: SwCI 3 | Verification: X |"), ("qualification", "SW-SRS-ENG-010")),
    (("**SW-SRS-ENG-030**", "**SW-SRS-BRK-011**"), ("requirement id", "SW-SRS-BRK-011")),
])
def test_lint_catches(ctx, change, expect):
    old, new = change
    assert old in DRAFT
    assert expect in _rules(_lint(ctx, DRAFT.replace(old, new)))


def test_unreadable_requirement_ids_are_named(ctx):
    # a four-part id isn't read as a requirement; say so instead of reporting the SSF as unimplemented only
    r = _lint(ctx, DRAFT.replace("**SW-SRS-ENG-020**", "**SRS-ENG-ECM-020**"))
    assert ("requirement id", "SRS-ENG-ECM-020") in _rules(r)


def test_unimplemented_safety_function_is_an_error(ctx):
    text = DRAFT.replace("Traces to: SSF-ENG-03, ICD-ENG-001 §2.1", "Traces to: ICD-ENG-001 §2.1")
    assert ("coverage", "SSF-ENG-03") in _rules(_lint(ctx, text))


def test_29148_heuristics_warn(ctx):
    text = DRAFT.replace("shall transmit EEC1 (PGN 61444) every 10 ms.",
                         "shall transmit EEC1 (PGN 61444) as appropriate and shall log TBD.")
    w = {(f["rule"], f["where"]) for f in _lint(ctx, text)["findings"] if f["level"] == "warning"}
    assert {("29148 singular (heuristic)", "SW-SRS-ENG-030"), ("29148 unambiguous (heuristic)", "SW-SRS-ENG-030"),
            ("29148 complete (heuristic)", "SW-SRS-ENG-030")} <= w


def test_a_requirement_implementing_an_ssf_needs_its_swci(ctx):
    text = DRAFT.replace("Safety: SwCI 3 | Verification: T | Traces to: SSF-ENG-02", "Verification: T | Traces to: SSF-ENG-02")
    assert ("safety", "SW-SRS-ENG-010") in _rules(_lint(ctx, text))


def test_tbd_timing_and_tool_names(ctx):
    text = DRAFT.replace("Timing: 20 ms max", "Timing: TBD").replace(
        "shall transmit EEC1 (PGN 61444) every 10 ms.", "shall transmit EEC1 (PGN 61444) every 10 ms [read_brief].")
    r = _lint(ctx, text)
    assert ("29148 complete (heuristic)", "SW-SRS-ENG-020") in {(f["rule"], f["where"]) for f in r["findings"]}
    assert ("form", "SW-SRS-ENG-030") in _rules(r)


def test_evidence_pack(ctx, tmp_path):
    brief, a, lib, onto = ctx
    lint = _lint(ctx, DRAFT)
    files = evidence_pack(DRAFT, brief, a, lint, lib, tmp_path,
                          {"run_id": "test", "environment": "local", "model": "none", "generated": "now"})
    index = (tmp_path / "evidence_pack.md").read_text()
    assert "not a certification" in index and "candidate" in index
    matrix = (tmp_path / "compliance_matrix.md").read_text()
    assert "| SSF-ENG-01 |" in matrix and "SwCI 2" in matrix and "4.4.2 Software Safety Criticality Matrix" in matrix
    rows = (tmp_path / "traceability_matrix.csv").read_text().splitlines()
    assert rows[0].startswith("requirement,level,section,") and len(rows) == 5
    assert rows[1].startswith("SW-SRS-ENG-010,software,3.2,") and sum(",software," in r for r in rows) == 4
    assert "| Requirements | 4: 0 system, 4 software (3 safety) |" in index
    assert set(files) == {"draft", "traceability_matrix", "compliance_matrix", "lint", "evidence_pack"}


# ── system and software requirements in a draft ──────────────────────────────

def _level(r, level="warning"):
    return {f["where"]: f["message"] for f in r["findings"] if f["rule"] == "requirement level" and f["level"] == level}


def test_an_srs_holds_software_requirements_only(ctx):
    """A system requirement is made only from an SSDD. One written into the draft is refused, however it is marked."""
    line = ("- **SYS-SRS-ENG-040** The Engine Control Module shall reduce engine torque when the brake ECU requests traction control.\n"
            "  Verification: T | Traces to: ICD-ENG-001 §2.1\n")
    r = _lint(ctx, DRAFT.replace("- **SW-SRS-ENG-010**", line + "- **SW-SRS-ENG-010**"))
    assert not r["ok"] and r["levels"] == {"system": 0, "software": 5}         # read as what an SRS holds, and reported
    msg = _level(r, "error")["SYS-SRS-ENG-040"]
    assert msg.startswith("an SRS holds software requirements only, but its id is marked as a system requirement. "
                          "A system requirement is made only from the SSDD of the system or the variant")
    assert "number it SW-SRS-ENG-040" in msg
    # marked software but worded as a system requirement: a warning to reword or move it
    worded = _lint(ctx, DRAFT.replace("the software shall limit engine torque", "the Engine Control Module shall limit engine torque"))
    assert worded["ok"] and 'its wording reads as a system requirement ("the engine control module shall")' in _level(worded)["SW-SRS-ENG-010"]
    stated = _lint(ctx, DRAFT.replace("  Timing: 10 ms period | Verification: T |", "  Level: system | Timing: 10 ms period | Verification: T |"))
    assert not stated["ok"] and "its attribute line says 'Level: system'" in _level(stated, "error")["SW-SRS-ENG-030"]
    bad = _lint(ctx, DRAFT.replace("  Timing: 10 ms period | Verification: T |", "  Level: firmware | Timing: 10 ms period | Verification: T |"))
    assert _level(bad, "error")["SW-SRS-ENG-030"] == "Level: 'firmware' is not 'system' or 'software'"


def test_an_unmarked_id_is_a_software_requirement_and_is_asked_to_say_so(ctx):
    r = _lint(ctx, DRAFT.replace("**SW-SRS-ENG-030**", "**SRS-ENG-030**"))
    assert r["ok"] and r["levels"] == {"system": 0, "software": 4}
    assert _level(r) == {"SRS-ENG-030": "no SW- marker: read as a software requirement, as every requirement of an SRS is. "
                                        "Number it SW-SRS-ENG-030 to say so"}


def test_ids_must_be_this_documents(ctx):
    for wrong in ("SW-SRS-BRK-040", "SRS-BRK-040", "SW-ENG-040", "SW-SRS-ENG-004", "SYS-SSDD-LTV-050"):
        r = _lint(ctx, DRAFT.replace("**SW-SRS-ENG-010**", f"**{wrong}**"))
        found = {f["where"]: f["message"] for f in r["findings"] if f["rule"] == "requirement id"}
        assert wrong in found and "renumber it SW-SRS-ENG-010 to SW-SRS-ENG-099" in found[wrong], wrong
    r = _lint(ctx, DRAFT.replace("- **SW-SRS-ENG-010**", "- **SW_SRS-ENG-10**"))        # not readable as a requirement at all
    msg = next(f["message"] for f in r["findings"] if f["rule"] == "requirement id" and f["where"] == "SW_SRS-ENG-10")
    assert "use the form SW-SRS-ENG-0NN" in msg and "a system requirement is stated in the SSDD" in msg


def test_every_software_requirement_sits_under_a_system_requirement_of_an_ssdd(ctx):
    flow = lambda r: {(f["level"], f["where"]) for f in r["findings"] if f["rule"] == "flow-down"}      # noqa: E731
    assert flow(_lint(ctx, DRAFT)) == set() and not any(f["rule"] == "traceability" for f in _lint(ctx, DRAFT)["findings"])
    # one that names no system requirement: an error, and the ones the SSDDs offer this subsystem are listed
    orphan = _lint(ctx, DRAFT.replace(", SYS-SSDD-LTV-040", ""))
    assert flow(orphan) == {("error", "SW-SRS-ENG-010")} and not orphan["ok"]
    msg = next(f["message"] for f in orphan["findings"] if f["rule"] == "flow-down")
    assert "sits one level below a system requirement" in msg and "ids of the form SYS-SSDD-…" in msg
    assert "System requirements stated for what this subsystem is part of: SYS-SSDD-LTV-040 (SSDD-LTV-001: The lead variant" in msg
    assert [x["id"] for x in orphan["system_requirements"]] == sorted(SYSTEM)
    # a system requirement the graph does not hold cannot be a parent
    r = _lint(ctx, DRAFT.replace(", SYS-SSDD-LTV-040", ", SYS-SSDD-LTV-099"))
    assert ("traceability", "SW-SRS-ENG-010") in _rules(r) and ("flow-down", "SW-SRS-ENG-010") in _rules(r)
    # nor can another requirement of the SRS
    r = _lint(ctx, DRAFT.replace(", SYS-SSDD-LTV-040", ", SW-SRS-ENG-030"))
    assert ("flow-down", "SW-SRS-ENG-010") in _rules(r)
    assert any("another requirement of this SRS" in f["message"] for f in r["findings"])

    class Empty(_Graph):                                   # no SSDD with system requirements has been ingested
        def snapshot(self):
            snap = super().snapshot()
            return {**snap, "vertices": [v for v in snap["vertices"] if v["props"].get("level") != "system"]}
    brief, a, lib, onto = ctx
    none = check_srs(DRAFT, brief, a, Empty(), lib, onto)
    assert not none["ok"] and none["system_requirements"] == []
    assert "No SSDD in the graph states a system requirement" in next(f["message"] for f in none["findings"] if f["rule"] == "flow-down")


def test_the_design_descriptions_are_sources_and_state_the_system_requirements(ctx, tmp_path):
    """The SSDD is where system requirements come from: the staged vehicle SSDD states the four the reference
    draft sits under, and an SSDD listed under sources: can still be cited by section."""
    brief, a, lib, onto = ctx
    assert {x["id"]: sorted(x["sections"]) for x in a["sources"]}["SSDD-LTV-001"] == ["1", "2", "3", "4", "5", "6", "7"]
    staged = PROJECT_ROOT / "lessons" / "06_missing_document" / "staged" / "SSDD-LTV-001.md"
    stated = read_requirements(staged.read_text(), "SSDD-LTV-001", "VAR-001", doc_type="ssdd").vertices
    assert {v.eid: v.props["text"] for v in stated} == SYSTEM                  # what the test graph holds is what the SSDD says
    assert {v.props["level"] for v in stated} == {"system"} and not any("level_expected" in v.props for v in stated)
    r = _lint(ctx, DRAFT.replace("Traces to: ICD-ENG-001 §3.1, SYS-SSDD-LTV-043", "Traces to: ICD-ENG-001 §3.1, SSDD-LTV-001 §2, SYS-SSDD-LTV-043"))
    assert r["ok"] and "SSDD-LTV-001 §2" not in {f["where"] for f in r["findings"]}
    bad = _lint(ctx, DRAFT.replace("Traces to: ICD-ENG-001 §3.1, SYS-SSDD-LTV-043", "Traces to: SSDD-LTV-001 §9, SYS-SSDD-LTV-043"))
    assert ("traceability", "SW-SRS-ENG-030") in _rules(bad)
