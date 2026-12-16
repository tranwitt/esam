"""Restructure (esamkit/restructure.py): the requirements a document states in a
table, in numbered paragraphs or in prose, drafted in the form ESAM reads. It
extracts and never writes: the wording is the document's, and nothing in the
document is changed or removed. No model, no database."""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from esamkit import intake, restructure as rs
from esamkit.config import PROJECT_ROOT, settings
from esamkit.intake import read_header
from test_requirement_levels import Graph

SAMPLE = PROJECT_ROOT / "tests" / "fixtures" / "restructure" / "SRS-PWR-002.md"


@pytest.fixture()
def sample():
    text = SAMPLE.read_text()
    return text, read_header(text)


def test_statements_are_found_in_a_table_numbered_paragraphs_and_prose(sample):
    text, _ = sample
    found = rs.find(text)
    assert [(st.layout, st.own_id, st.line) for st in found] == [
        ("table", "PDU-REQ-001", 18), ("table", "PDU-REQ-002", 19), ("table", "PDU-REQ-003", 20),
        ("numbered", "REQ-PDU-10", 24), ("numbered", "3.2.2", 26), ("heading", "3.3", 31)]
    assert found[0].attrs == {"Safety": "SwCI 2", "Verification": "T", "Traces to": "SYS-SSDD-LTV-041"}
    assert found[1].attrs == {"Verification": "T, A"}                 # "System spec 4.2" is not an id ESAM can follow
    assert found[2].flags == ["says 'will', not 'shall'"] and found[4].flags == ["says 'must', not 'shall'"]
    assert found[4].text == "The software must ignore a load-shed command whose checksum is wrong."      # two lines joined
    assert found[5].text == "The software shall keep every feed open until the self test has passed."    # one sentence of three
    texts = " ".join(st.text for st in found)
    assert "will be installed" not in texts                             # description, not a requirement
    assert "should prefer" not in texts                                 # guidance
    assert "debounce" not in texts                                      # already in ESAM's form


def test_the_draft_is_the_document_plus_lines_in_its_own_words(sample):
    text, entry = sample
    res = rs.restructure(text, entry)
    assert res["problems"] == [] and res["level"] == "software" and res["already"] == ["SW-SRS-PWR-200"]
    assert [st.id for st in res["statements"]] == [f"SW-SRS-PWR-0{n}" for n in (10, 20, 30, 40, 50, 60)]
    out = res["text"]
    assert ("- **SW-SRS-PWR-010** The software shall open the main contactor within 50 ms of an overcurrent trip.\n"
            "  Safety: SwCI 2 | Verification: T | Traces to: SYS-SSDD-LTV-041 | Original id: PDU-REQ-001") in out
    # each drafted line sits right after its source, under the document's own heading
    assert out.index("| PDU-REQ-003 |") < out.index("**SW-SRS-PWR-010**") < out.index("### 3.2 Interface requirements")
    assert out.index("REQ-PDU-10: The software shall") < out.index("**SW-SRS-PWR-040**") < out.index("**3.2.2**")
    # nothing of the original is gone: the only original line not in the candidate is the header's
    import difflib
    removed = [d[2:] for d in difflib.ndiff(text.split("\n"), out.split("\n")) if d.startswith("- ")]
    assert removed == ["| SRS-PWR-002 | SRS | A | SUB-ENG-ECM |"]              # which now says revision B
    assert "| SRS-PWR-002 | SRS | B | SUB-ENG-ECM |" in out and res["revision"] == "B" and res["revision_written"]


def test_the_candidate_is_read_by_the_review_as_requirements(sample):
    text, entry = sample
    s = replace(settings, diagrams="local", vision_model="")
    graph = Graph()
    intake.reload_graph(graph, s)
    before = intake.review_document(text, entry, graph, s)
    assert len(before["requirements"]) == 1 and before["unread_requirements"] == 6
    assert any("6 requirement statement(s) are written in another layout" in n and "crew.main restructure" in n
               for n in before["notes"])
    res = rs.restructure(text, entry, rs.taken_ids(s))
    after = intake.review_document(res["text"], read_header(res["text"]), graph, s)
    by_id = {r["id"]: r for r in after["requirements"]}
    assert len(by_id) == 7 and after["levels"] == {"system": 0, "software": 7} and "unread_requirements" not in after
    assert by_id["SW-SRS-PWR-010"]["section"] == "3.1 Capability requirements"           # the document's own section
    assert by_id["SW-SRS-PWR-060"]["text"] == "The software shall keep every feed open until the self test has passed."
    # what is still missing is the review's to say, not restructure's to make up
    assert "SW-SRS-PWR-020" in after["without_parent"]
    # restructuring the candidate again finds nothing more
    assert rs.find(res["text"]) == [] and rs.restructure(res["text"], read_header(res["text"]))["statements"] == []
    assert any("SW-SRS-PWR-030: no 'shall'" in i for i in after["issues"])


def test_an_srs_with_no_readable_requirement_gets_the_hint_as_an_issue():
    text = ("# SRS-DCL-002 — Cluster SRS\n\n| Document | Type | Revision | Subsystem |\n|---|---|---|---|\n"
            "| SRS-DCL-002 | SRS | A | SUB-DCL |\n\n## 3. Requirements\n\n3.1 The software shall show the brake telltale.\n")
    s = replace(settings, diagrams="local", vision_model="")
    graph = Graph()
    intake.reload_graph(graph, s)
    review = intake.review_document(text, read_header(text), graph, s)
    assert any(i.startswith("no requirement lines") for i in review["issues"])
    assert any("1 requirement statement(s) are written in another layout" in i and "line 9" in i for i in review["issues"])


def test_the_check_catches_a_draft_that_changes_or_adds_words(sample):
    text, entry = sample
    res = rs.restructure(text, entry)
    kept = res["statements"]
    assert rs.check(text, res["text"], kept, 4) == []
    assert rs.check(text, res["text"].replace("within 50 ms of an overcurrent trip. |", "within 5 ms of an overcurrent trip. |"), kept, 4) == [
        "the restructured document is not the original plus the drafted lines"]
    reworded = [rs.Statement(**{**st.__dict__, "text": st.text.replace("50 ms", "5 ms")}) for st in kept]
    assert "SW-SRS-PWR-010: its text is not in the document word for word" in rs.check(text, rs.build(text, reworded)[0], reworded)
    twice = [kept[0], rs.Statement(**{**kept[1].__dict__, "id": kept[0].id})]
    assert any("drafted twice" in p for p in rs.check(text, rs.build(text, twice)[0], twice))


def test_ids_avoid_those_in_use_and_an_esam_id_in_the_document_is_kept():
    text = ("# SRS-BRK-002 — More brake software\n\n| Req | Requirement |\n|---|---|\n"
            "| SRS-BRK-015 | The software shall log each ABS activation. |\n| R2 | The software shall time-stamp the log. |\n")
    entry = {"id": "SRS-BRK-002", "type": "srs", "revision": "A"}
    res = rs.restructure(text, entry, taken={"SW-SRS-BRK-010", "SW-SRS-BRK-020"})
    assert [(st.id, st.own_id) for st in res["statements"]] == [("SW-SRS-BRK-015", "SRS-BRK-015"), ("SW-SRS-BRK-030", "R2")]
    assert res["problems"] == [] and not res["revision_written"]         # no header states the revision


def test_a_system_design_description_gives_system_requirements():
    text = ("# SSDD-PWR-001 — Power system design\n\nRevision: 2\n\nSystem: SYS-PWR\n\n## 6. Requirements\n\n"
            "PWR-1. The Power Package system shall start the engine at -32 °C.\n")
    res = rs.restructure(text, read_header(text))
    assert [(st.id, st.own_id) for st in res["statements"]] == [("SYS-SSDD-PWR-010", "PWR-1")] and res["level"] == "system"
    assert "Revision: 3" in res["text"] and res["revision_written"] and res["problems"] == []


def test_other_document_types_state_no_requirements():
    text = "# ICD-PWR-009 — Power interface\n\n## 3. Signals\n\nThe sender shall transmit FEED1 every 100 ms.\n"
    with pytest.raises(rs.RestructureError, match="requirements are stated in an SRS .software. or an SSDD .system."):
        rs.restructure(text, {"id": "ICD-PWR-009", "type": "icd", "revision": "A"})


def test_more_statements_than_fit_on_the_grid_of_ten_still_get_ids(monkeypatch):
    rows = "".join(f"| R-{n} | The software shall do thing {n}. |\n" for n in range(1, 301))
    text = f"# SRS-BIG-001 — Big\n\n## 3. Requirements\n\n| ID | Requirement |\n|---|---|\n{rows}"
    res = rs.restructure(text, {"id": "SRS-BIG-001", "type": "srs", "revision": "A"})
    ids = [st.id for st in res["statements"]]
    assert len(ids) == 300 and ids[0] == "SW-SRS-BIG-010" and ids[-1] == "SW-SRS-BIG-3000" and res["problems"] == []
    from esamkit import traceability as trace
    got = trace.read_requirements(res["text"], "SRS-BIG-001", "SUB-X", doc_type="srs")
    assert len(got.vertices) == 300 and got.vertices[150].props["original_id"] == "R-151"
    monkeypatch.setattr(rs, "MAX_REQUIREMENTS", 990)                         # as if ids stopped at 999
    packed = [st.id for st in rs.restructure(text, {"id": "SRS-BIG-001", "type": "srs"})["statements"]]
    assert packed[0] == "SW-SRS-BIG-010" and packed[-1] == "SW-SRS-BIG-309"   # no room for tens: one after another
    with pytest.raises(rs.RestructureError, match="more than the 100 ids"):
        monkeypatch.setattr(rs, "MAX_REQUIREMENTS", 100)
        rs.restructure(text, {"id": "SRS-BIG-001", "type": "srs"})


def test_the_se_can_leave_statements_out(sample):
    text, entry = sample
    res = rs.restructure(text, entry, choose=lambda st: "will" not in st.text and st.layout != "heading")
    assert [st.own_id for st in res["statements"]] == ["PDU-REQ-001", "PDU-REQ-002", "REQ-PDU-10", "3.2.2"]
    assert [st.own_id for st in res["left_out"]] == ["PDU-REQ-003", "3.3"] and res["problems"] == []
    assert res["text"].count("will log every trip") == 1                                  # not drafted, still in its table
    none = rs.restructure(text, entry, choose=lambda st: False)
    assert none["statements"] == [] and none["text"] == text


def test_next_revision():
    assert [rs.next_revision(r) for r in ("A", "Z", "3", "1.2", "B1", "draft", "")] == ["B", "AA", "4", "1.3", "B2", "draft-R1", "A"]


def test_the_command_writes_a_candidate_and_a_report_and_touches_nothing_else(tmp_path, sample):
    docs = tmp_path / "documents"
    shutil.copytree(settings.documents_dir, docs)
    s = replace(settings, documents_dir=docs, diagrams="local", vision_model="")
    before = {p.name: p.read_bytes() for p in docs.iterdir() if p.is_file()}
    shutil.copy2(SAMPLE, tmp_path / "SRS-PWR-002.md")

    dry = rs.run(str(tmp_path / "SRS-PWR-002.md"), s, tmp_path / "drafts", dry_run=True)
    assert len(dry["statements"]) == 6 and not (tmp_path / "drafts").exists() and "Dry run: nothing was written." in rs.describe(dry, True)

    res = rs.run(str(tmp_path / "SRS-PWR-002.md"), s, tmp_path / "drafts")
    draft, report = Path(res["draft"]), Path(res["report"])
    assert draft == tmp_path / "drafts" / "SRS-PWR-002_restructured" / "SRS-PWR-002.md" and draft.read_text() == res["text"]
    text = report.read_text()
    assert "| SW-SRS-PWR-010 | PDU-REQ-001 | 18 | 3.1 Capability requirements | table | — | The software shall open" in text
    assert "5 software requirement(s) name no system requirement" in text and "3 requirement(s) state no verification method" in text
    assert "2 statement(s) do not say 'shall'" in text and f"python -m crew.main review {draft}" in text
    said = rs.describe(res)
    assert "6 requirement(s) drafted from the document's own statements; 1 were already in ESAM's form" in said
    assert "└ line 26, numbered, was 3.2.2  ⚠ says 'must', not 'shall'" in said and "It is a candidate, not in the baseline" in said
    assert {p.name: p.read_bytes() for p in docs.iterdir() if p.is_file()} == before          # the baseline's documents are untouched
    assert (tmp_path / "SRS-PWR-002.md").read_bytes() == SAMPLE.read_bytes()

    # by id, for a document already in the baseline: the samples are in ESAM's form, so there is nothing to do
    done = rs.run("SRS-BRK-001", s, tmp_path / "drafts")
    assert done["statements"] == [] and "draft" not in done
    assert rs.describe(done).startswith("SRS-BRK-001: nothing to restructure") and "It already has 9 in ESAM's form" in rs.describe(done)
    with pytest.raises(rs.RestructureError, match="not a file, and not a document in the baseline"):
        rs.run("SRS-NOPE-001", s, tmp_path / "drafts")


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice is needed to make the Word file")
def test_a_word_file_is_restructured_from_its_converted_text(tmp_path):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("SRS-DCL-002 — Cluster Software Requirements", style="Title")
    t = d.add_table(rows=1, cols=2)
    for cell, text in zip(t.rows[0].cells, ("Requirement ID", "Requirement")):
        cell.text = text
    for own, text in (("DCL-1", "The software shall show the brake telltale within 200 ms."), ("DCL-2", "The software shall dim in NVG mode.")):
        row = t.add_row().cells
        row[0].text, row[1].text = own, text
    d.add_paragraph("Notes follow.")
    d.save(tmp_path / "in.docx")
    from esamkit import office
    (tmp_path / "SRS-DCL-002.doc").write_bytes(office.convert((tmp_path / "in.docx").read_bytes(), ".docx", "doc:MS Word 97", settings))
    res = rs.run(str(tmp_path / "SRS-DCL-002.doc"), replace(settings, diagrams="local", vision_model=""), tmp_path / "drafts")
    assert [(st.own_id, st.layout) for st in res["statements"]] == [("DCL-1", "table"), ("DCL-2", "table")]
    first = res["statements"][0].id
    assert first.startswith("SW-SRS-DCL-") and first not in rs.taken_ids(settings)          # SRS-DCL-001 uses some already
    assert f"- **{first}** The software shall show the brake telltale within 200 ms.\n  Original id: DCL-1" in Path(res["draft"]).read_text()
