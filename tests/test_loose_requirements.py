"""A requirement that is written nearly, but not exactly, in ESAM's form is still read:

    - **SW-SRS-BRK-010** The software shall ...
      Verification: T | Traces to: SYS-SSDD-SUSP-040

Word processors and people vary the bullet, the bold, the dashes in the id, the indentation and the
names of the attributes. The reader accepts those, says which lines it read that way, and does not
take ordinary sentences for requirements or attribute lines."""

import pytest

from esamkit import restructure
from esamkit.traceability import read_attributes, read_requirements

T = "The software shall hold brake pressure."
A = "  Verification: T | Traces to: SYS-SSDD-SUSP-040"

REQUIREMENT_LINES = {
    "star bullet": f"* **SW-SRS-BRK-010** {T}",
    "plus bullet": f"+ **SW-SRS-BRK-010** {T}",
    "word bullet": f"• **SW-SRS-BRK-010** {T}",
    "no bullet": f"**SW-SRS-BRK-010** {T}",
    "no bold": f"- SW-SRS-BRK-010 {T}",
    "no bullet, no bold": f"SW-SRS-BRK-010 {T}",
    "underscore bold": f"- __SW-SRS-BRK-010__ {T}",
    "colon inside the bold": f"- **SW-SRS-BRK-010:** {T}",
    "colon after the bold": f"- **SW-SRS-BRK-010**: {T}",
    "dash after the bold": f"- **SW-SRS-BRK-010** — {T}",
    "two spaces after the bullet": f"-  **SW-SRS-BRK-010** {T}",
    "no space after the bullet": f"-**SW-SRS-BRK-010** {T}",
    "indented": f"    - **SW-SRS-BRK-010** {T}",
    "numbered list": f"1. **SW-SRS-BRK-010** {T}",
    "lettered list": f"a) SW-SRS-BRK-010 {T}",
    "lower case id": f"- **sw-srs-brk-010** {T}",
    "underscores in the id": f"- **SW_SRS_BRK_010** {T}",
    "non-breaking hyphens": f"- **SW‑SRS‑BRK‑010** {T}",
    "en dashes in the id": f"- **SW–SRS–BRK–010** {T}",
    "id in brackets": f"- **[SW-SRS-BRK-010]** {T}",
    "spaces inside the bold": f"- ** SW-SRS-BRK-010 ** {T}",
    "whole line bold": f"- **SW-SRS-BRK-010 {T}**",
}

ATTRIBUTE_LINES = {
    "not indented": "Verification: T | Traces to: SYS-SSDD-SUSP-040",
    "tab": "\tVerification: T | Traces to: SYS-SSDD-SUSP-040",
    "after a blank line": "\nVerification: T | Traces to: SYS-SSDD-SUSP-040",
    "case and spaces": "  verification : T | TRACES TO : SYS-SSDD-SUSP-040",
    "dash for the colon": "  Verification - T | Traces to - SYS-SSDD-SUSP-040",
    "equals": "  Verification = T | Traces to = SYS-SSDD-SUSP-040",
    "semicolon between": "  Verification: T; Traces to: SYS-SSDD-SUSP-040",
    "comma between": "  Verification: T, Traces to: SYS-SSDD-SUSP-040",
    "bold keys": "  **Verification:** T | **Traces to:** SYS-SSDD-SUSP-040",
    "method as a word": "  Verification: Test | Traces to: SYS-SSDD-SUSP-040",
    "other names": "  Verification method: T | Parent: SYS-SSDD-SUSP-040",
    "derived from": "  Qualification method: test | Derived from: SYS-SSDD-SUSP-040",
    "one per line": "  Verification: T\n  Traces to: SYS-SSDD-SUSP-040",
}


def read(body: str):
    return read_requirements("# SRS\n\n## 3. Requirements\n\n" + body + "\n", "SRS-BRK-001", "SUB-BRK-ECU")


def test_the_exact_form_is_read_and_not_reported():
    got = read(f"- **SW-SRS-BRK-010** {T}\n{A}")
    assert [(v.eid, v.props["text"], v.props["verification"], v.props["traces_to"]) for v in got.vertices] == [
        ("SW-SRS-BRK-010", T, ["T"], ["SYS-SSDD-SUSP-040"])]
    assert got.loose == []


@pytest.mark.parametrize("line", REQUIREMENT_LINES.values(), ids=REQUIREMENT_LINES.keys())
def test_a_requirement_line_written_loosely_is_read(line):
    got = read(f"{line}\n{A}")
    assert [(v.eid, v.props["text"], v.props["verification"], v.props["traces_to"]) for v in got.vertices] == [
        ("SW-SRS-BRK-010", T, ["T"], ["SYS-SSDD-SUSP-040"])]
    assert ("SW-SRS-BRK-010", "TRACES_TO", "SYS-SSDD-SUSP-040") in {(e.from_eid, e.type, e.to_eid) for e in got.edges}
    assert got.loose == [{"id": "SW-SRS-BRK-010", "line": 5, "what": "requirement line"}]
    assert restructure.find("# SRS\n\n## 3. Requirements\n\n" + line + "\n" + A + "\n") == []      # nothing left to draft


@pytest.mark.parametrize("attrs", ATTRIBUTE_LINES.values(), ids=ATTRIBUTE_LINES.keys())
def test_an_attribute_line_written_loosely_is_read(attrs):
    got = read(f"- **SW-SRS-BRK-010** {T}\n{attrs}")
    p = got.vertices[0].props
    assert (p["text"], p["verification"], p["traces_to"]) == (T, ["T"], ["SYS-SSDD-SUSP-040"])
    assert restructure.find(f"## 3. Requirements\n\n- **SW-SRS-BRK-010** {T}\n{attrs}\n") == []


def test_attributes_on_the_requirements_own_line():
    got = read(f"- **SW-SRS-BRK-010** {T} Verification: T | Traces to: SYS-SSDD-SUSP-040\n"
               f"- **SW-SRS-BRK-011** The software shall release it\n  on throttle. Verification: D")
    props = {v.eid: v.props for v in got.vertices}
    assert (props["SW-SRS-BRK-010"]["text"], props["SW-SRS-BRK-010"]["traces_to"]) == (T, ["SYS-SSDD-SUSP-040"])
    assert (props["SW-SRS-BRK-011"]["text"], props["SW-SRS-BRK-011"]["verification"]) == (
        "The software shall release it on throttle.", ["D"])
    # a colon in the sentence itself is not an attribute
    kept = read("- **SW-SRS-BRK-012** The software shall report the level: high or low.").vertices[0].props
    assert kept["text"] == "The software shall report the level: high or low." and "level_as_written" not in kept


def test_sentences_are_not_taken_for_requirements_or_attributes():
    got = read("SW-SRS-BRK-010 is superseded by SW-SRS-BRK-011.\n"                # names an id, states nothing
               "- See SW-SRS-BRK-010 for the slip limit.\n"
               "- SRS-BRK-001 is the parent document and shall be read first.\n"   # a document id (001-009)
               "ICD-BRK-001 shall be followed.\n"
               "| SW-SRS-BRK-010 | The software shall hold. |\n"                  # a table row: `restructure` drafts those
               "> SW-SRS-BRK-010 The software shall hold.\n"
               "- **SW-SRS-BRK-10** The software shall hold.\n\n"                  # not an id: two digits
               "Verification: all requirements are verified by test.\n\n"
               f"- **SW-SRS-BRK-020** {T}\n{A}\n\n"
               "Timing: all values in this section are worst case.\n\n"            # a paragraph, not its attribute line
               f"- **SW-SRS-BRK-021** {T}\n\n"
               "Verification: see table 4.\n")
    assert [(v.eid, v.props.get("verification"), v.props.get("timing")) for v in got.vertices] == [
        ("SW-SRS-BRK-020", ["T"], None), ("SW-SRS-BRK-021", None, None)]
    assert got.loose == []


def test_attribute_values():
    assert read_attributes("Verification: Test / Analysis | SwCI: 2") == {"verification": ["T", "A"], "safety": "2"}
    assert read_attributes("  Traces to: SYS-SSDD-SUSP-040; ICD-BRK-001 §3.1") == {"traces_to": ["SYS-SSDD-SUSP-040", "ICD-BRK-001 §3.1"]}
    assert read_attributes("  The software shall do it: quickly") is None
    two = read(f"- **SW-SRS-BRK-010** {T}\n  Verification: T | Traces to: SSF-BRK-01\n  Verification: A | Traces to: SYS-SSDD-SUSP-040")
    assert (two.vertices[0].props["verification"], two.vertices[0].props["traces_to"]) == (["T", "A"], ["SSF-BRK-01", "SYS-SSDD-SUSP-040"])


def test_the_review_says_which_requirements_it_read_loosely():
    from dataclasses import replace

    from esamkit import intake
    from esamkit.config import settings
    from esamkit.intake import read_header
    from test_requirement_levels import Graph
    s = replace(settings, diagrams="local", vision_model="")
    graph = Graph()
    intake.reload_graph(graph, s)
    text = ("# SRS-BRK-002 Brake ECU software requirements, increment 2\n\nRevision: A\n\n## 3. Requirements\n\n"
            f"- **SW-SRS-BRK-070** {T}\n{A}\n"
            "* SW_SRS_BRK_071: The software shall release it on throttle.\n\nVerification method: Test; Parent: SYS-SSDD-SUSP-040\n")
    review = intake.review_document(text, {**read_header(text), "attached_to": "SUB-BRK-ECU"}, graph, s)
    by_id = {r["id"]: r for r in review["requirements"]}
    assert set(by_id) == {"SW-SRS-BRK-070", "SW-SRS-BRK-071"} and "unread_requirements" not in review
    assert by_id["SW-SRS-BRK-071"]["verification"] == ["T"] and by_id["SW-SRS-BRK-071"]["parents"] == ["SYS-SSDD-SUSP-040"]
    assert {x["id"] for x in review["read_loosely"]} == {"SW-SRS-BRK-071"}
    note = next(n for n in review["notes"] if "were read anyway" in n)
    assert note.startswith("1 requirement(s) are not written exactly as '- **SW-SRS-BRK-0NN** text'") \
        and "SW-SRS-BRK-071 (line 9)" in note and "SW-SRS-BRK-070" not in note


def test_a_word_document_with_loose_requirements(tmp_path):
    docx = pytest.importorskip("docx")
    from esamkit import readers
    d = docx.Document()
    d.add_heading("SRS-BRK-001 Brake ECU software requirements", 0)
    d.add_heading("3. Requirements", 1)
    p = d.add_paragraph(style="List Bullet")
    p.add_run("SW‑SRS‑BRK‑010").bold = True
    p.add_run(": The software shall hold brake pressure.")
    d.add_paragraph("Verification: Test | Traces to: SYS-SSDD-SUSP-040")
    d.add_paragraph("SW-SRS-BRK-011 The software shall release on throttle.")
    d.add_paragraph("Verification method: D; Parent: SYS-SSDD-SUSP-041")
    d.add_paragraph(style="List Number").add_run("SW-SRS-BRK-012 The software shall log faults.").bold = True
    path = tmp_path / "SRS-BRK-001.docx"
    d.save(path)
    got = read_requirements(readers.convert(path).text, "SRS-BRK-001", "SUB-BRK-ECU")
    assert [(v.eid, v.props["text"], v.props.get("verification"), v.props.get("traces_to")) for v in got.vertices] == [
        ("SW-SRS-BRK-010", "The software shall hold brake pressure.", ["T"], ["SYS-SSDD-SUSP-040"]),
        ("SW-SRS-BRK-011", "The software shall release on throttle.", ["D"], ["SYS-SSDD-SUSP-041"]),
        ("SW-SRS-BRK-012", "The software shall log faults.", None, None)]
    assert {x["id"] for x in got.loose} == {"SW-SRS-BRK-010", "SW-SRS-BRK-011", "SW-SRS-BRK-012"}
