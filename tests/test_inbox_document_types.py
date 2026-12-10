"""Every type of document the ontology knows goes through the inbox the same way:
found in the folder, read, classified, checked against the ontology, reviewed
against the baseline and the graph, and (once an SE approves) ingested.

`python -m crew.main inbox` calls, per file: intake.receive -> the agents'
ontology_check and review_document tools -> stop for approval -> intake.ingest.
The agents are not run here; the functions their tools call are."""

import shutil
from dataclasses import replace

import pytest
import yaml

import wordfiles as wf
from esamkit import intake
from esamkit.config import PROJECT_ROOT, settings
from esamkit.ontology import load_ontology
from esamkit.readers import document_files
from test_ingest_admin import FakeEmbedder, FakeStore
from test_requirement_levels import Graph

STAGED = PROJECT_ROOT / "lessons" / "06_missing_document" / "staged"


def doc(doc_id, name, kind, owner_column, owner, body):
    return (f"# {doc_id} — {name}\n\n| Document | Type | Revision | {owner_column} |\n|---|---|---|---|\n"
            f"| {doc_id} | {kind} | A | {owner} |\n\n{body}\n")


DOCS = {
    "icd": doc("ICD-ENG-001", "Engine Control Module Interface Control Document", "ICD", "Subsystem", "SUB-ENG-ECM",
               "## 1. Scope\n\nThe messages the Engine Control Module (SUB-ENG-ECM) exchanges over the J1939 backbone (SUB-J1939-BB).\n\n"
               "## 2. Received\n\n| Message | PGN | From | Use |\n|---|---|---|---|\n| EBC1 | PGN 61441 | SUB-BRK-ECU | traction control |\n\n"
               "## 3. Sent\n\n| Message | PGN | Period |\n|---|---|---|\n| EEC1 | PGN 61444 | 10 ms |\n"),
    "srs": doc("SRS-ENG-001", "Engine Control Module Software Requirements", "SRS", "Subsystem", "SUB-ENG-ECM",
               "## 3. Requirements\n\n- **SW-SRS-ENG-010** The software shall transmit EEC1 every 10 ms.\n"
               "  Timing: 10 ms | Verification: T | Traces to: SYS-SSDD-SUSP-042, SSDD-PWR-001 §2\n"),
    "sdd": doc("SDD-DCL-002", "Driver Digital Cluster Software Design, Part 2", "SDD", "Subsystem", "SUB-DCL",
               "## 1. Scope\n\nThe design of the warning path of the Driver Digital Cluster.\n\n## 2. Brake warning\n\n"
               "The brake-system warning telltale (FN-DCL-BRKWARN) is driven by a task that reads EBC1 and meets "
               "SW-SRS-DCL-010. The design also covers SW-SRS-DCL-099.\n"),
    "ssdd": doc("SSDD-VETR-001", "Vehicle Electronics System Design Description", "SSDD", "System", "SYS-VETR",
                "## 1. Scope\n\nThe Vehicle Electronics system (SYS-VETR).\n\n## 2. Architecture\n\nThe J1939 Vehicle Data Backbone "
                "(SUB-J1939-BB) carries every message. The body controller (SUB-BODY) is a later addition.\n"),
    "std": doc("STD-DCL-001", "Driver Digital Cluster Software Test Description", "STD", "Subsystem", "SUB-DCL",
               "## 4. Test cases\n\n### TC-DCL-001 — Brake warning latency\n\nVerifies: SW-SRS-DCL-010\nMethod: T\n"
               "Pass criteria: the telltale is lit within 250 ms of the fault bit.\n"),
    "stp": doc("STP-BRK-001", "Brake Control ECU Software Test Plan", "STP", "Subsystem", "SUB-BRK-ECU",
               "## 1. Scope\n\nHow the Brake Control ECU software is qualified.\n\n## 3. Test environment\n\nA hardware-in-the-loop rig "
               "with four wheel-speed simulators.\n\n## 4. Planned tests\n\nSlip regulation (SW-SRS-BRK-010, SW-SRS-BRK-011) is "
               "tested on the rig; status reporting (SW-SRS-BRK-020) on a bus analyser.\n"),
    "str": doc("STR-BRK-001", "Brake Control ECU Software Test Report", "STR", "Subsystem", "SUB-BRK-ECU",
               "## 1. Scope\n\nResults of qualification testing of the Brake Control ECU software, build 3.\n\n## 4. Results\n\n"
               "| Test case | Result | Note |\n|---|---|---|\n| TC-BRK-010 | Pass | |\n| TC-BRK-011 | Failed | pressure released after 31 ms |\n"
               "| TC-BRK-099 | Pass | |\n\nTC-BRK-021 was not run: the bus analyser was unavailable.\n"),
}


@pytest.fixture
def bench(tmp_path):
    """A copy of the corpus with the brake test description ingested, so there are test cases in the graph."""
    docs = tmp_path / "documents"
    shutil.copytree(settings.documents_dir, docs)
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    shutil.copy2(STAGED / "STD-BRK-001.md", docs / "STD-BRK-001.md")
    intake._append_artifact(tmp_path / "baseline.yaml", intake.baseline_line(
        intake.read_header((docs / "STD-BRK-001.md").read_text())))
    s = replace(settings, baseline_yaml=tmp_path / "baseline.yaml", documents_dir=docs, diagrams="local", vision_model="")
    graph = Graph()
    intake.reload_graph(graph, s)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    for kind, text in DOCS.items():
        (inbox / f"{intake.read_header(text)['id']}.md").write_text(text)
    return s, graph, inbox, tmp_path


def through_the_inbox(path, s, graph, tmp_path):
    got = intake.receive(path, tmp_path / "runs" / path.stem / "incoming", s)
    entry = got["entry"]
    text = (tmp_path / "runs" / path.stem / got["document"]).read_text()
    return got, intake.ontology_check(load_ontology(), s.baseline_yaml, entry), intake.review_document(text, entry, graph, s)


def test_every_document_type_of_the_ontology_has_a_case_here():
    assert set(DOCS) == set(load_ontology().document_types)


def test_each_type_is_found_classified_and_reviewed(bench):
    s, graph, inbox, tmp_path = bench
    files = document_files(inbox)
    assert len(files) == 7
    seen = {}
    for path in files:
        got, check, review = through_the_inbox(path, s, graph, tmp_path)
        entry = got["entry"]
        assert check["ok"], (path.name, check)
        assert review["type"] == entry["type"] and review["sections"] and review["chunks"] >= 1
        assert set(review["mentions"]) == {"entries", "documents", "requirements", "test_cases"}
        seen[entry["type"]] = (entry, review)
    assert set(seen) == set(DOCS)
    assert {t: e["attached_to"] for t, (e, _) in seen.items()} == {
        "icd": "SUB-ENG-ECM", "srs": "SUB-ENG-ECM", "sdd": "SUB-DCL", "ssdd": "SYS-VETR", "std": "SUB-DCL",
        "stp": "SUB-BRK-ECU", "str": "SUB-BRK-ECU"}

    # every type is set beside the data item description that specifies it (an ICD: the IRS and the IDD)
    spec = {t: {x["standard"]: x for x in r["specification"]} for t, (_, r) in seen.items()}
    assert {t: sorted(x) for t, x in spec.items()} == {
        "icd": ["DI-IPSC-81434", "DI-IPSC-81436"], "sdd": ["DI-IPSC-81435"], "srs": ["DI-IPSC-81433A"],
        "ssdd": ["DI-IPSC-81432"], "std": ["DI-IPSC-81439"], "stp": ["DI-IPSC-81438"], "str": ["DI-IPSC-81440"]}
    stp_spec = spec["stp"]["DI-IPSC-81438"]
    assert [(x["title"], x["heading"]) for x in stp_spec["sections"]][:3] == [
        ("Scope", "1. Scope"), ("Referenced documents", None), ("Software test environment", "3. Test environment")]
    assert stp_spec["not_found"] == ["DI-IPSC-81438 2 Referenced documents", "DI-IPSC-81438 4 Test identification",
                                     "DI-IPSC-81438 5 Test schedules", "DI-IPSC-81438 6 Requirements traceability",
                                     "DI-IPSC-81438 7 Notes"]
    assert "DI-IPSC-81440 5 Test log" in spec["str"]["DI-IPSC-81440"]["not_found"]
    assert not any("DI-IPSC" in issue for _, r in seen.values() for issue in r["issues"])      # advice, never an issue

    icd = seen["icd"][1]                    # the owner's interfaces in the baseline, against the text
    assert icd["issues"] == []
    assert icd["interfaces"] == [{"from": "SUB-J1939-BB", "to": "SUB-ENG-ECM", "message": "EBC1 (PGN 61441)",
                                  "status": "candidate", "defined_in": None, "in_document": True}]
    assert icd["messages_not_in_baseline"] == ["61444"]            # EEC1: the SE may want an interface for it
    assert icd["mentions"]["entries"] == ["SUB-BRK-ECU", "SUB-ENG-ECM", "SUB-J1939-BB"]

    srs = seen["srs"][1]
    assert srs["levels"] == {"system": 0, "software": 1} and srs["issues"] == []          # software requirements only
    assert srs["requirements"][0]["parents"] == ["SYS-SSDD-SUSP-042"]                      # a system requirement an SSDD states
    assert srs["requirements"][0]["derived_from"] == [{"document": "SSDD-PWR-001", "section": "2", "in_baseline": True}]

    sdd = seen["sdd"][1]                    # its subsystem's functions and requirements
    assert [(f["id"], f["in_document"]) for f in sdd["functions"]] == [("FN-DCL-BRKWARN", True), ("FN-DCL-NVG", False)]
    assert sdd["functions_not_mentioned"] == ["FN-DCL-NVG"] and sdd["requirements_cited"] == ["SW-SRS-DCL-010"]
    assert "SW-SRS-DCL-011" in sdd["requirements_not_cited"]
    assert sdd["issues"] == ["cites SW-SRS-DCL-099, which is not a requirement in the graph"]

    ssdd = seen["ssdd"][1]                  # what is under the system it is attached to
    assert [(c["id"], c["in_document"]) for c in ssdd["covers"]] == [("SUB-DCL", False), ("SUB-J1939-BB", True)]
    assert ssdd["not_mentioned"] == ["SUB-DCL"]
    assert len(ssdd["issues"]) == 1 and ssdd["issues"][0].startswith("names SUB-BODY, which is not in the vehicle baseline")

    std = seen["std"][1]
    assert [c["id"] for c in std["test_cases"]] == ["TC-DCL-001"] and std["test_cases"][0]["verifies"][0]["exists"]
    assert std["issues"] == []

    stp = seen["stp"][1]                    # which of the subsystem's requirements it plans for
    assert stp["requirements_planned"] == ["SW-SRS-BRK-010", "SW-SRS-BRK-011", "SW-SRS-BRK-020"]
    assert "SW-SRS-BRK-032" in stp["requirements_not_mentioned"] and "SW-SRS-BRK-032" in stp["untested_now"]
    assert stp["issues"] == []

    report = seen["str"][1]                 # a result per test case, set against the STD in the graph
    rows = {r["test_case"]: r for r in report["results"]}
    assert {k: v["result"] for k, v in rows.items()} == {"TC-BRK-010": "pass", "TC-BRK-011": "fail", "TC-BRK-021": "not run",
                                                         "TC-BRK-099": "pass"}
    assert rows["TC-BRK-011"] == {"test_case": "TC-BRK-011", "result": "fail", "exists": True, "defined_in": "STD-BRK-001",
                                  "verifies": ["SW-SRS-BRK-011"]}
    assert report["requirements_with_a_failed_test"] == ["SW-SRS-BRK-011"]
    assert report["issues"] == ["reports a result for TC-BRK-099, which no test description in the graph defines"]
    assert report["test_cases_without_a_result"] == ["TC-BRK-030"]


def test_what_a_review_catches_whatever_the_type(bench):
    s, graph, inbox, tmp_path = bench
    # nothing under the header
    empty = doc("STP-DCL-001", "Cluster Test Plan", "STP", "Subsystem", "SUB-DCL", "")
    review = intake.review_document(empty, intake.read_header(empty), graph, s)
    assert review["issues"] == ["no section headings ('## 1. Scope'): the document cannot be cited by section",
                                "the document has almost no text under its title and header table"]
    # a test report with no results
    bare = doc("STR-DCL-001", "Cluster Test Report", "STR", "Subsystem", "SUB-DCL",
               "## 1. Scope\n\nTesting was carried out in May on the bench rig and everything went broadly as expected.\n")
    review = intake.review_document(bare, intake.read_header(bare), graph, s)
    assert len(review["issues"]) == 1 and review["issues"][0].startswith("no test results found")
    # a new revision that drops a section requirements were derived from
    text = (s.documents_dir / "SSDD-SUSP-001.md").read_text()
    cut = text[: text.index("## 4. Fault reporting")] + "## 5. Design decisions\n\nThe brake function keeps working with no data bus.\n"
    entry = {**intake.read_header(cut), "revision": "B"}
    review = intake.review_document(cut, entry, graph, s)
    assert review["requirements_derived_from_it"] == [
        {"requirement": "SW-SRS-BRK-021", "sections": ["2.1"], "allocated_to": "SUB-BRK-ECU"},
        {"requirement": "SW-SRS-BRK-031", "sections": ["4"], "allocated_to": "SUB-BRK-ECU"}]
    assert [i for i in review["issues"] if "was derived from" in i] == [
        "SW-SRS-BRK-031 was derived from §4 of this document, and this revision has no section 4: the requirement's "
        "trace would point at nothing"]
    # an ICD revision that no longer defines what the baseline says it defines
    icd = (s.documents_dir / "ICD-BRK-001.md").read_text().replace("EBC1", "EBX9").replace("61441", "60000")
    entry = next(a for a in yaml.safe_load(s.baseline_yaml.read_text())["artifacts"] if a["id"] == "ICD-BRK-001")
    review = intake.review_document(icd, entry, graph, s)
    assert any("carries 'EBC1 (PGN 61441)' as defined in this document, but the text does not mention it" in i for i in review["issues"])
    # ... and the shipped documents themselves raise nothing, but for the gap the corpus shows on purpose:
    # the cluster's display requirements have no system requirement, because its system has no SSDD
    for a in yaml.safe_load(settings.baseline_yaml.read_text())["artifacts"]:
        text = (s.documents_dir / a["file"]).read_text()
        issues = intake.review_document(text, a, graph, s)["issues"]
        if a["id"] == "SRS-DCL-001":
            assert [i.split(":")[0] for i in issues] == ["SW-SRS-DCL-010", "SW-SRS-DCL-011", "SW-SRS-DCL-022",
                                                         "SW-SRS-DCL-030", "SW-SRS-DCL-031"]
            assert all("sits one level below a system requirement" in i for i in issues)
        else:
            assert issues == [], a["id"]


def test_a_type_the_ontology_does_not_know_is_stopped_at_the_ontology_check(bench):
    s, graph, inbox, tmp_path = bench
    (inbox / "OCD-LTV-001.md").write_text(doc("OCD-LTV-001", "Operational Concept", "OCD", "Vehicle", "V-001",
                                              "## 1. Scope\n\nHow the vehicle is used, by whom and where, in peace and on operations.\n"))
    got, check, review = through_the_inbox(inbox / "OCD-LTV-001.md", s, graph, tmp_path)
    assert got["entry"]["type"] == "ocd" and not check["ok"]
    assert any("type = 'ocd': not an allowed value" in str(f) for f in check["findings"])
    assert review["sections"] == ["1. Scope"]                    # it is still read, so the SE sees what arrived


def test_word_files_of_the_other_types_come_in_through_the_inbox_too(bench):
    s, graph, inbox, tmp_path = bench
    body = (wf.p("STR-BRK-001 — Brake Control ECU Software Test Report", "Title")
            + wf.table([["Document", "Type", "Revision", "Subsystem"], ["STR-BRK-001", "STR", "A", "SUB-BRK-ECU"]])
            + wf.p("Results", "Heading1") + wf.p("Qualification testing of build 3 on the hardware-in-the-loop rig.")
            + wf.table([["Test case", "Result"], ["TC-BRK-010", "Pass"], ["TC-BRK-011", "Fail"]]))
    word = tmp_path / "word"
    word.mkdir()
    (word / "brake test report.docx").write_bytes(wf.make_docx(body))
    assert [p.name for p in document_files(word)] == ["brake test report.docx"]
    got, check, review = through_the_inbox(word / "brake test report.docx", s, graph, tmp_path)
    assert got["entry"]["id"] == "STR-BRK-001" and got["entry"]["type"] == "str" and got["conversion"] and check["ok"]
    assert {r["test_case"]: r["result"] for r in review["results"]} == {"TC-BRK-010": "pass", "TC-BRK-011": "fail"}
    assert review["issues"] == [] and review["requirements_with_a_failed_test"] == ["SW-SRS-BRK-011"]


@pytest.mark.parametrize("kind", ["icd", "sdd", "stp", "str"])
def test_the_other_types_are_ingested_and_undone_like_any_document(bench, monkeypatch, kind):
    s, graph, inbox, tmp_path = bench
    monkeypatch.setattr(intake, "reload_graph", lambda graph, s: {})
    before = s.baseline_yaml.read_text()
    path = inbox / f"{intake.read_header(DOCS[kind])['id']}.md"
    got, check, review = through_the_inbox(path, s, graph, tmp_path)
    store = FakeStore()
    manifest = intake.ingest(tmp_path / "runs" / path.stem / got["document"], got["entry"], FakeEmbedder(), store, None,
                             tmp_path / "replaced", s)
    assert manifest["chunks"] == review["chunks"] == store.count()
    listed = {a["id"]: a for a in yaml.safe_load(s.baseline_yaml.read_text())["artifacts"]}
    assert listed[got["entry"]["id"]]["type"] == kind and (s.documents_dir / got["entry"]["file"]).is_file()
    intake.undo(manifest, store, None, None, s)
    assert s.baseline_yaml.read_text() == before and store.count() == 0


def test_the_review_agents_are_told_what_to_report_for_each_type():
    tasks = yaml.safe_load((PROJECT_ROOT / "crew" / "config" / "tasks.yaml").read_text())
    text = " ".join(tasks["a2_document_review"]["description"].split())
    for word in ("(ICD)", "(SDD)", "(SSDD)", "(STP)", "(STR)", "messages_not_in_baseline", "functions_not_mentioned",
                 "not_mentioned", "requirements_planned", "requirements_with_a_failed_test", "requirements_derived_from_it",
                 "specification", "not_found", "standard_clause", "developer format"):
        assert word in text, word
