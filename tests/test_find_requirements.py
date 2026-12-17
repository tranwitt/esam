"""At review ESAM converts what a document marks as a requirement but does not write in ESAM's form,
and in the same pass looks for anything else that reads like one (esamkit.restructure.find,
esamkit.intake.convert_stated_requirements). The fixture requirements_loose.doc is a Word 97 file
whose requirements are stated every way but ESAM's (make_loose_requirements.py writes it)."""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from esamkit import readers
from esamkit import restructure as rs
from esamkit.config import settings
from esamkit.intake import conversion_summary, receive
from esamkit.traceability import read_requirements

WORD = Path(__file__).parent / "fixtures" / "word"
HEAD = "# SRS-BRK-002 — Brake ECU software requirements, increment 2\n\nRevision: A\n\n## 3. Requirements\n\n"

# layout it is found as, the document's own id, the words, attributes
MARKED = {
    "its own id at the start": ("REQ-012: The software shall release the brake.", [("numbered", "REQ-012", "The software shall release the brake.", {})]),
    "its own id in brackets": ("[BRK_REQ_7] The software shall arm.", [("numbered", "BRK_REQ_7", "The software shall arm.", {})]),
    "a paragraph number": ("3.2.1 The software shall hold.", [("numbered", "3.2.1", "The software shall hold.", {})]),
    "the word Requirement": ("Requirement 12: The software shall chirp.\n\nReq. 13 - The software shall hum.",
                             [("numbered", "Requirement 12", "The software shall chirp.", {}), ("numbered", "Req. 13", "The software shall hum.", {})]),
    "the id at the end": ("The software shall beep twice. [REQ-77]\n\nThe software shall flash once (REQ-78).",
                          [("numbered", "REQ-77", "The software shall beep twice.", {}), ("numbered", "REQ-78", "The software shall flash once", {})]),
    "the id on the line above": ("**BRK-REQ-12**\n\nThe software shall dim the lamp.", [("numbered", "BRK-REQ-12", "The software shall dim the lamp.", {})]),
    "attribute paragraphs below": ("REQ-013 The software shall report its state.\n\nVerification: Test\n\nParent: SYS-SSDD-SUSP-040\n\nSafety: SwCI 2",
                                   [("numbered", "REQ-013", "The software shall report its state.",
                                     {"Verification": "T", "Traces to": "SYS-SSDD-SUSP-040", "Safety": "SwCI 2"})]),
    "a numbered heading": ("### 3.2.1 Brake hold\n\nThe software shall hold the brake on a slope.",
                           [("heading", "3.2.1", "The software shall hold the brake on a slope.", {})]),
    "list items": ("- The software shall log every fault.\n- The software shall time-stamp every fault.\n\n1. The software shall count them.",
                   [("list", "", "The software shall log every fault.", {}), ("list", "", "The software shall time-stamp every fault.", {}),
                    ("list", "", "The software shall count them.", {})]),
    "a plain paragraph": ("This is informative. In normal operation the software shall poll at 100 Hz. See 4.2.",
                          [("paragraph", "", "In normal operation the software shall poll at 100 Hz.", {})]),
    "a table with other headings": ("| Identifier | Shall Statement | Verif. | Parent |\n|---|---|---|---|\n| R-1 | The software shall start. | Test | SYS-SSDD-SUSP-040 |",
                                    [("table", "R-1", "The software shall start.", {"Verification": "T", "Traces to": "SYS-SSDD-SUSP-040"})]),
    "a table with no heading row": ("| R-2 | The software shall stop. |\n|---|---|\n| R-3 | The software shall idle. |",
                                    [("table", "R-2", "The software shall stop.", {}), ("table", "R-3", "The software shall idle.", {})]),
    "one small table per requirement": ("| ID | BRK-9 |\n|---|---|\n| Requirement | The software shall latch the fault. |\n| Verification | Analysis |",
                                        [("table", "BRK-9", "The software shall latch the fault.", {"Verification": "A"})]),
}


@pytest.mark.parametrize("body, expected", MARKED.values(), ids=MARKED.keys())
def test_what_a_document_marks_as_a_requirement_is_found(body, expected):
    found = rs.find(HEAD + body + "\n")
    assert [(st.layout, st.own_id, st.text, st.attrs) for st in found] == expected
    # and it converts: the result is the document plus the drafted lines, and every one is then read
    res = rs.restructure(HEAD + body + "\n", {"id": "SRS-BRK-002", "type": "srs", "revision": "A"}, revision="A")
    assert res["problems"] == []
    assert len(read_requirements(res["text"], "SRS-BRK-002", "SUB-BRK-ECU").vertices) == len(expected)
    assert rs.find(res["text"]) == []                               # nothing left to find: converting twice adds nothing


def test_what_only_reads_like_a_requirement_is_found_but_kept_apart():
    text = (HEAD.replace("## 3. Requirements", "## 2. Design decisions")
            + "The supplier shall deliver monthly. The harness must be shielded. When hot, the fan should run. "
              "The ECU will enter limp mode on a fault. The driver is required to confirm. What the system must do is below. "
              "This section will describe it. The software may cache the value.\n")
    assert [st.layout for st in rs.find(text)] == ["prose"]         # as before: only 'shall' counts unless asked
    found = rs.find(text, weak=True)
    assert [(st.layout, st.text) for st in found] == [
        ("prose", "The supplier shall deliver monthly."), ("weak", "The harness must be shielded."),
        ("weak", "When hot, the fan should run."), ("weak", "The ECU will enter limp mode on a fault."),
        ("weak", "The driver is required to confirm.")]
    assert found[1].flags == ["says 'must', not 'shall': a requirement only if you say so"]


def test_a_statement_that_holds_more_than_one_requirement_is_flagged():
    found = rs.find(HEAD + "REQ-5 The software shall arm the valve. The software shall then confirm it.\n\nREQ-6 The software shall stop.\n")
    assert found[0].text == "The software shall arm the valve. The software shall then confirm it."      # kept whole, under its id
    assert found[0].flags == ["holds 2 requirement sentences: it may be more than one requirement"] and found[1].flags == []


def test_a_heading_number_is_not_lent_to_one_statement_among_several():
    text = HEAD + "### 3.3 Timing\n\n| ID | Requirement |\n|---|---|\n| T-1 | The software shall tick. |\n\nThe software shall also tock.\n"
    assert [(st.layout, st.own_id) for st in rs.find(text)] == [("table", "T-1"), ("paragraph", "")]


def test_things_that_are_not_requirements_are_left_alone():
    text = (HEAD + "| Term | Description |\n|---|---|\n| ECU | Electronic control unit |\n\n"             # a glossary
            "| Rev | Date |\n|---|---|\n| A-1 | 2026-12-01 |\n\n"                                          # ids, no requirement sentences
            "**Table-3**\n\nShows the limits.\n\n"                                                        # a caption
            "See the limits in the appendix (ICD-BRK-001).\n\n"                                           # a reference at the end
            "> REQ-9 The software shall be quoted.\n")
    assert rs.find(text, weak=True) == []


@pytest.fixture
def s(tmp_path):
    shutil.copytree(settings.documents_dir, tmp_path / "documents")
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    return replace(settings, baseline_yaml=tmp_path / "baseline.yaml", documents_dir=tmp_path / "documents",
                   diagrams="local", vision_model="", convert_requirements=True, convert_candidates=False)


@pytest.mark.parametrize("converter", ["builtin", "auto"])
def test_a_doc_file_with_requirements_in_every_other_form(tmp_path, s, converter):
    got = receive(WORD / "requirements_loose.doc", tmp_path / "incoming", replace(s, doc_converter=converter))
    conv = got["requirement_conversion"]
    assert got["entry"]["id"] == "SRS-BRK-002" and got["entry"]["revision"] == "A"
    assert conv["not_converted"] == "" and conv["already"] == 0
    assert [(c["found_as"], c["original_id"], c["text"], c["attributes"]) for c in conv["converted"]] == [
        ("numbered", "REQ-012", "The software shall release the brake on throttle.", {"Verification": "T", "Traces to": "SYS-SSDD-SUSP-040"}),
        ("numbered", "BRK-REQ-13", "The software shall dim the lamp. The software shall then confirm it.", {}),
        ("numbered", "REQ-77", "The software shall beep twice.", {}),
        ("numbered", "Requirement 14", "The software shall chirp.", {}),
        ("list", "", "The software shall log every fault.", {}),
        ("list", "", "The software shall time-stamp every fault.", {}),
        ("heading", "3.2.1", "The software shall hold the brake on a slope.", {}),
        ("table", "R-1", "The software shall start in 2 s.", {"Verification": "T"}),
        ("table", "R-2", "The software must stop in 1 s.", {"Verification": "A"}),
        ("table", "BRK-9", "The software shall latch the fault.", {"Verification": "I"}),
        ("paragraph", "", "In normal operation the software shall poll the sensor at 100 Hz.", {})]
    # every one of them is read from the converted text, under an ESAM id, with what the document said about it
    reqs = {v.props.get("original_id", v.props["text"]): v.props
            for v in read_requirements((tmp_path / got["document"]).read_text(), "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert len(reqs) == 11 and all(p["id"].startswith("SW-SRS-BRK-") for p in reqs.values())
    assert (reqs["REQ-012"]["verification"], reqs["REQ-012"]["traces_to"]) == (["T"], ["SYS-SSDD-SUSP-040"])
    # what only reads like a requirement is listed, with why, and not converted
    assert [(x["why"].split(":")[0], x["text"]) for x in conv["left_as_text"]] == [
        ("says 'shall', outside a requirements section", "The supplier shall deliver a build every month."),
        ("says 'must', not 'shall'", "The harness must be shielded."),
        ("says 'should', not 'shall'", "The driver should be seated.")]
    look = {c["original_id"]: c["look_at"] for c in conv["converted"] if c["look_at"]}
    assert set(look) == {"BRK-REQ-13", "R-2"} and look["R-2"] == ["says 'must', not 'shall'"]
    lines = conversion_summary(conv)
    assert lines[0].startswith("11 requirement(s) the document states in another layout were converted")
    assert any(x.startswith("2 of them need a look") for x in lines)
    assert any(x.startswith("3 more sentence(s) read like requirements and were left as text for you to judge") for x in lines)
    report = (tmp_path / conv["report"]).read_text()
    assert "## Possible requirements, left as text" in report and "| The harness must be shielded. |" in report
    assert got["original"].endswith("requirements_loose.doc") and (tmp_path / got["original"]).exists()   # the Word file stays the original


def test_candidates_are_converted_by_default_each_marked_for_a_check(tmp_path, s):
    assert settings.convert_candidates is True                                    # the default (ESAM_CONVERT_CANDIDATES)
    got = receive(WORD / "requirements_loose.doc", tmp_path / "incoming", replace(s, doc_converter="builtin", convert_candidates=True))
    conv = got["requirement_conversion"]
    assert len(conv["converted"]) == 14 and conv["left_as_text"] == []
    cands = [c for c in conv["converted"] if c["candidate"]]
    assert [(c["found_as"], c["text"]) for c in cands] == [
        ("prose", "The supplier shall deliver a build every month."), ("weak", "The harness must be shielded."),
        ("weak", "The driver should be seated.")]
    assert all(c["look_at"] for c in cands)                                       # each says why it needs a check
    assert cands[0]["look_at"] == ["a candidate: it says 'shall' outside a requirements section; check it is a requirement"]
    assert cands[1]["look_at"] == ["says 'must', not 'shall': a requirement only if you say so"]
    assert sum(not c["candidate"] for c in conv["converted"]) == 11               # what the document marks is not a candidate
    # they are requirements in the converted text, in the document's own words
    reqs = {v.props["text"] for v in read_requirements((tmp_path / got["document"]).read_text(), "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert len(reqs) == 14 and "The harness must be shielded." in reqs
    lines = conversion_summary(conv)
    assert lines[0].startswith("14 requirement(s) the document states in another layout were converted")
    said = next(x for x in lines if x.startswith("3 of them are candidates"))
    assert all(c["id"] in said for c in cands) and "review <file> --no-convert-candidates" in said
    assert any(x.startswith("2 of the others need a look") for x in lines)
    report = (tmp_path / conv["report"]).read_text()
    assert "## Candidates, converted" in report and report.index("## Candidates, converted") < report.index("The harness must be shielded.")
    assert report.index("The software shall chirp.") < report.index("## Candidates, converted")


def test_candidates_can_be_left_as_text(tmp_path, s):
    for off in (dict(convert_candidates=False), {}):                              # for one document, or by the setting
        base = replace(s, doc_converter="builtin", convert_candidates=bool(off))
        got = receive(WORD / "requirements_loose.doc", tmp_path / f"in{len(off)}" / "incoming", base, **off)
        conv = got["requirement_conversion"]
        assert len(conv["converted"]) == 11 and len(conv["left_as_text"]) == 3 and not any(c["candidate"] for c in conv["converted"])
    assert "Candidates were not converted (--no-convert-candidates or ESAM_CONVERT_CANDIDATES=0)" in " ".join(conversion_summary(conv))
    main = (Path(__file__).parents[1] / "crew" / "main.py").read_text()
    assert '"--no-convert-candidates"' in main and '"--convert-candidates"' in main


def test_a_document_already_in_form_gains_only_its_candidates(tmp_path, s):
    # The lead-variant SSDD states four requirements properly; one design decision says "shall". With candidates
    # converted, that sentence becomes a fifth requirement, marked as a candidate. Nothing else changes.
    f = Path(__file__).parents[1] / "lessons" / "06_missing_document" / "staged" / "SSDD-LTV-001.md"
    got = receive(f, tmp_path / "incoming", replace(s, convert_candidates=True))
    conv = got["requirement_conversion"]
    assert conv["already"] == 4 and [c["candidate"] for c in conv["converted"]] == [True] * len(conv["converted"])
    assert [c["found_as"] for c in conv["converted"]].count("prose") == 1 and all(c["id"].startswith("SYS-SSDD-LTV-") for c in conv["converted"])
    off = receive(f, tmp_path / "off" / "incoming", s)
    assert off["requirement_conversion"]["converted"] == [] and (tmp_path / "off" / off["document"]).read_text() == f.read_text()


# The document's own id, wherever the statement carries it: (layout, own id, the words that are kept)
IDS = {
    "a tag after the stop": ("The software shall beep twice. [REQ-77]", [("numbered", "REQ-77", "The software shall beep twice.")]),
    "a tag before the stop": ("The software shall flash once (REQ-78).", [("numbered", "REQ-78", "The software shall flash once")]),
    "a tag at the start": ("[REQ-79] The software shall hum.", [("numbered", "REQ-79", "The software shall hum.")]),
    "a tag in the middle": ("The software (REQ-80) shall hold the brake.", [("numbered", "REQ-80", "The software (REQ-80) shall hold the brake.")]),
    "a labelled tag in the middle": ("The software shall, per the plan (ID: BRK-7), hold.", [("numbered", "BRK-7", "The software shall, per the plan (ID: BRK-7), hold.")]),
    "a label at the start": ("Req ID: BRK-8 The software shall hold.", [("numbered", "BRK-8", "The software shall hold.")]),
    "a label after the sentence": ("The software shall purr. ID: BRK-9", [("numbered", "BRK-9", "The software shall purr.")]),
    "a bare id after the sentence": ("The software shall wink. REQ-81", [("numbered", "REQ-81", "The software shall wink.")]),
    "a label on the line below": ("The software shall nod.\n\nRequirement ID: BRK-10", [("numbered", "BRK-10", "The software shall nod.")]),
    "a label on the line above": ("ID: BRK-11\n\nThe software shall bow.", [("numbered", "BRK-11", "The software shall bow.")]),
    "two tagged sentences in one paragraph": ("The software shall arm [REQ-82]. The software shall fire [REQ-83].",
                                              [("numbered", "REQ-82", "The software shall arm"), ("numbered", "REQ-83", "The software shall fire")]),
    "list items with tags": ("- The software shall log. (REQ-84)\n- [REQ-85] The software shall stamp.",
                             [("numbered", "REQ-84", "The software shall log."), ("numbered", "REQ-85", "The software shall stamp.")]),
    "a table with the id in the requirement cell": ("| Requirement | Verification |\n|---|---|\n| R-1 The software shall start. | Test |\n| The software shall stop. [R-2] | Test |",
                                                    [("table", "R-1", "The software shall start."), ("table", "R-2", "The software shall stop.")]),
    "a table whose id column has another heading": ("| Tag | Requirement |\n|---|---|\n| BRK.1 | The software shall start. |\n| BRK.2 | The software shall stop. |",
                                                    [("table", "BRK.1", "The software shall start."), ("table", "BRK.2", "The software shall stop.")]),
    "under a numbered heading, its own id wins": ("### 3.2.1 Hold\n\nThe software shall hold. [REQ-90]", [("numbered", "REQ-90", "The software shall hold.")]),
}


@pytest.mark.parametrize("body, expected", IDS.values(), ids=IDS.keys())
def test_the_documents_own_id_is_found_wherever_the_statement_carries_it(body, expected):
    text = HEAD + body + "\n"
    assert [(st.layout, st.own_id, st.text) for st in rs.find(text)] == expected
    res = rs.restructure(text, {"id": "SRS-BRK-002", "type": "srs", "revision": "A"}, revision="A")
    assert res["problems"] == []                                    # the words are still the document's, word for word
    read = {v.props["original_id"]: v.props["text"] for v in read_requirements(res["text"], "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert read == {own: words for _, own, words in expected}       # and the id is kept on the Original id line


def test_attributes_and_the_id_below_one_statement_go_together():
    found = rs.find(HEAD + "The software shall nod.\n\nRequirement ID: BRK-10\n\nVerification: Test\n\nParent: SYS-SSDD-SUSP-040\n")
    assert [(st.own_id, st.attrs) for st in found] == [("BRK-10", {"Verification": "T", "Traces to": "SYS-SSDD-SUSP-040"})]


def test_an_id_that_is_a_reference_is_not_taken_for_the_statements_own():
    body = ("The software shall hold the brake (SYS-SSDD-SUSP-040). The software shall comply (ISO-26262). "
            "The software shall serve the variant (VAR-001). The software shall follow (ICD-BRK-001). "
            "The software shall behave as in REQ-12 when cold. The software shall use the bus (CAN-2) at 500 kbit/s.")
    found = rs.find(HEAD + body + "\n")
    assert len(found) == 6 and all(st.own_id == "" and st.layout == "paragraph" for st in found)


def test_several_ids_in_one_statement():
    found = rs.find(HEAD + "The software shall hold (REQ-86), replacing (REQ-12).\n")
    assert found[0].own_id == "REQ-86" and found[0].text == "The software shall hold (REQ-86), replacing (REQ-12)."
    assert found[0].flags == ["names other ids too (REQ-12): REQ-86, the first, was taken as its own"]


# ── Every file format, and every document type ───────────────────────────────

ALL_ELEVEN = {"The software shall release the brake on throttle.", "The software shall dim the lamp. The software shall then confirm it.",
              "The software shall beep twice.", "The software shall chirp.", "The software shall log every fault.",
              "The software shall time-stamp every fault.", "The software shall hold the brake on a slope.",
              "The software shall start in 2 s.", "The software must stop in 1 s.", "The software shall latch the fault.",
              "In normal operation the software shall poll the sensor at 100 Hz."}
NEEDS = {".odt": lambda: shutil.which("soffice") or shutil.which("libreoffice"),
         ".pdf": lambda: shutil.which("pdftotext") or __import__("importlib").util.find_spec("pypdf")}


@pytest.mark.parametrize("ext", [".docx", ".rtf", ".odt", ".pdf", ".txt"])       # .doc: the test of that file above, line by line
def test_the_same_document_in_every_other_file_format(tmp_path, s, ext):
    if ext in NEEDS and not NEEDS[ext]():
        pytest.skip(f"{ext} needs a tool that is not installed here")
    got = receive(WORD / f"requirements_loose{ext}", tmp_path / "incoming", s)
    conv = got["requirement_conversion"]
    assert got["entry"]["id"] == "SRS-BRK-002" and got["entry"]["revision"] == "A" and conv["not_converted"] == ""
    done = {c["text"]: c for c in conv["converted"]}
    assert set(done) == ALL_ELEVEN                                  # every requirement, whatever the format
    own = {c["original_id"] for c in conv["converted"]}
    assert {"REQ-012", "BRK-REQ-13", "REQ-77", "Requirement 14", "3.2.1", "R-1", "R-2"} <= own
    assert done["The software shall release the brake on throttle."]["attributes"] == {"Verification": "T", "Traces to": "SYS-SSDD-SUSP-040"}
    assert [x["text"] for x in conv["left_as_text"]] == ["The supplier shall deliver a build every month.",
                                                         "The harness must be shielded.", "The driver should be seated."]
    # a format that keeps tables keeps what the table said about each requirement
    if ext not in (".pdf", ".txt"):
        assert done["The software shall start in 2 s."]["attributes"] == {"Verification": "T"} and "BRK-9" in own
    reqs = read_requirements((tmp_path / got["document"]).read_text(), "SRS-BRK-002", "SUB-BRK-ECU").vertices
    assert len(reqs) == 11 and (tmp_path / got["original"]).exists()


def test_plain_text_gets_its_structure_marked():
    text, marked = readers.plain_structure((WORD / "requirements_loose.txt").read_text(encoding="utf-8-sig"))
    assert marked and text.startswith("# SRS-BRK-002 Brake ECU software requirements, increment 2\n\nRevision: A\n")
    assert "\n## 3. Requirements\n" in text and "\n#### 3.2.1 Brake hold\n" in text and "\n- The software shall log every fault.\n" in text
    # text that shows no structure, or is markdown already, comes back as it is
    for same in ("Just a note.\nNothing more.\n", "# Title\n\n3. Requirements\n\nText.\n", "The value 3.5 is used here.\n"):
        assert readers.plain_structure(same) == (same, False)
    # a sentence that starts with a number is not a heading
    assert readers.plain_structure("SRS-BRK-002 X\n3 The software shall hold.\n")[0].count("#") == 1


def test_a_pdf_without_text_and_a_file_that_is_not_a_pdf_are_refused_with_the_reason(tmp_path):
    fake = tmp_path / "scan.pdf"
    fake.write_bytes(b"not a pdf at all")
    with pytest.raises(readers.UnsupportedDocument, match="is not a PDF file"):
        readers.convert(fake)
    assert readers.is_supported(Path("x.pdf")) and readers.is_supported(Path("x.odt"))


TYPES = {"SSDD-SUSP-002": ("ssdd", "system", "SYS-SSDD-SUSP-"), "SRS-BRK-003": ("srs", "software", "SW-SRS-BRK-")}


@pytest.mark.parametrize("doc_id", TYPES)
def test_every_document_type_that_states_requirements_is_converted(tmp_path, s, doc_id):
    dtype, _, form = TYPES[doc_id]
    body = ("## 3. Requirements\n\nREQ-012: The unit shall release the brake on throttle.\n\nVerification: Test\n\n"
            "| ID | Requirement |\n|---|---|\n| R-1 | The unit shall start in 2 s. |\n\nThe unit shall log every fault. [REQ-77]\n\n- The unit shall stamp faults.\n")
    f = tmp_path / "d.md"
    f.write_text(f"# {doc_id} — A document\n\nRevision: A\n\n" + body)
    got = receive(f, tmp_path / "incoming", s)
    conv = got["requirement_conversion"]
    assert got["entry"]["type"] == dtype and conv["states_requirements"]
    assert [c["original_id"] for c in conv["converted"]] == ["REQ-012", "R-1", "REQ-77", ""]
    assert all(c["id"].startswith(form) for c in conv["converted"])                 # ids of that type's own level


@pytest.mark.parametrize("doc_id", ["ICD-BRK-002", "SDD-BRK-002", "STD-BRK-002", "STP-BRK-002", "STR-BRK-002"])
def test_a_type_that_states_none_has_its_statements_listed_with_their_ids(tmp_path, s, doc_id):
    text = (f"# {doc_id} — A document\n\nRevision: A\n\n## 3. Interface requirements\n\nIF-012: The bus shall run at 500 kbit/s.\n\n"
            "| ID | Requirement |\n|---|---|\n| IF-1 | The frame shall be 8 bytes. |\n\nThe node shall answer in 10 ms. [IF-77]\n\n"
            "## 4. Notes\n\nThe harness shall be shielded.\n")
    f = tmp_path / "d.md"
    f.write_text(text)
    got = receive(f, tmp_path / "incoming", s)
    conv = got["requirement_conversion"]
    assert conv["converted"] == [] and conv["states_requirements"] is False and (tmp_path / got["document"]).read_text() == text
    assert [(x["original_id"], x["text"]) for x in conv["left_as_text"]] == [
        ("IF-012", "The bus shall run at 500 kbit/s."), ("IF-1", "The frame shall be 8 bytes."), ("IF-77", "The node shall answer in 10 ms.")]
    assert f"a document of type {doc_id.split('-')[0].lower()} states no requirements under the ontology" in conversion_summary(conv)[0]


# ── A requirement that is already in ESAM's form: its statement is analysed too ──

READ = {
    "a tag at the end": ("The software shall hold brake pressure. [REQ-12]", "REQ-12"),
    "a tag before the stop": ("The software shall hold brake pressure (BRK-REQ-7).", "BRK-REQ-7"),
    "a tag at the start": ("[REQ-13] The software shall hold brake pressure.", "REQ-13"),
    "a tag in the middle": ("The software (REQ-14) shall hold brake pressure.", "REQ-14"),
    "a labelled id": ("The software shall hold brake pressure (ID: X-9).", "X-9"),
    "a label at the start": ("Req ID: X-10 The software shall hold brake pressure.", "X-10"),
    "a thing it speaks of": ("The software shall report to the gateway (GW-1).", None),
    "a parent, a standard, a node": ("The software shall hold (SYS-SSDD-SUSP-040) per (ISO-26262) for the variant (VAR-001).", None),
    "a reference in running text": ("The software shall behave as in REQ-12 when cold.", None),
    "nothing": ("The software shall hold brake pressure.", None),
}


@pytest.mark.parametrize("statement, own", READ.values(), ids=READ.keys())
def test_a_readable_requirements_statement_is_analysed_for_its_original_id(statement, own):
    text = HEAD + f"- **SW-SRS-BRK-070** {statement}\n  Verification: T | Traces to: SYS-SSDD-SUSP-040\n"
    props = read_requirements(text, "SRS-BRK-002", "SUB-BRK-ECU").vertices[0].props
    assert props.get("original_id") == own and props["text"] == statement          # the words are left as they are
    assert props.get("original_id_from") == ("its statement" if own else None)
    assert rs.find(text) == []                                                     # and it is not converted again


def test_an_original_id_line_comes_first():
    text = HEAD + "- **SW-SRS-BRK-070** The software shall hold. [REQ-12]\n  Verification: T | Original id: PDU-REQ-001\n"
    props = read_requirements(text, "SRS-BRK-002", "SUB-BRK-ECU").vertices[0].props
    assert (props["original_id"], props["original_id_from"]) == ("PDU-REQ-001", "its Original id: line")


def test_the_review_reports_the_original_ids(tmp_path, s):
    from esamkit import intake
    from test_requirement_levels import Graph
    graph = Graph()
    intake.reload_graph(graph, s)
    text = (HEAD + "- **SW-SRS-BRK-070** The software shall hold brake pressure. [REQ-12]\n  Verification: T | Traces to: SYS-SSDD-SUSP-040\n"
            "- **SW-SRS-BRK-071** The software shall release it.\n  Verification: T | Traces to: SYS-SSDD-SUSP-040 | Original id: REQ-13\n"
            "- **SW-SRS-BRK-072** The software shall log it.\n  Verification: T | Traces to: SYS-SSDD-SUSP-040\n"
            "- **SW-SRS-BRK-073** The software shall hold (REQ-86), replacing (REQ-15).\n  Verification: T | Traces to: SYS-SSDD-SUSP-040\n")
    review = intake.review_document(text, {**intake.read_header(text), "attached_to": "SUB-BRK-ECU"}, graph, s)
    rows = {r["id"]: r for r in review["requirements"]}
    assert [(r["original_id"], r.get("original_id_from")) for r in rows.values()] == [
        ("REQ-12", "its statement"), ("REQ-13", "its Original id: line"), (None, None), ("REQ-86", "its statement")]
    assert review["original_ids"] == {"analysed": 4, "found": 3, "from_the_statement": 2, "from_an_original_id_line": 1, "none": 1}
    note = next(n for n in review["notes"] if "carry their original id in the statement itself" in n)
    assert "SW-SRS-BRK-070 ← REQ-12, SW-SRS-BRK-073 ← REQ-86" in note
    assert any(n.startswith("SW-SRS-BRK-073: its statement names other ids too (REQ-15)") for n in review["notes"])


def test_the_original_id_reaches_the_graph_and_keeps_the_id_in_the_next_revision(tmp_path, s):
    first = HEAD + "- **SW-SRS-BRK-070** The software shall hold brake pressure. [REQ-12]\n  Verification: T\n"
    v = read_requirements(first, "SRS-BRK-002", "SUB-BRK-ECU").vertices[0]
    assert v.props["original_id"] == "REQ-12"                                      # a property of the requirement in the graph
    # the next revision states REQ-12 in a table: it is the same requirement, so it keeps the id
    before = rs.ids_before(first, {"id": "SRS-BRK-002", "type": "srs"})
    res = rs.restructure(HEAD.replace("Revision: A", "Revision: B") + "| ID | Requirement |\n|---|---|\n| REQ-12 | The software shall hold brake pressure for 2 s. |\n",
                         {"id": "SRS-BRK-002", "type": "srs", "revision": "B"}, revision="B", before=before)
    assert [(st.own_id, st.id) for st in res["statements"]] == [("REQ-12", "SW-SRS-BRK-070")]


def test_rtf_without_libreoffice_keeps_its_title_and_tables(tmp_path, s, monkeypatch):
    """With no LibreOffice an RTF is read as text: its id line must still be its title (or the document has no
    id) and its tables must stay tables (or each requirement in one keeps the '|' of its row)."""
    monkeypatch.setattr(readers.office, "soffice", lambda *a, **k: None)
    got = receive(WORD / "requirements_loose.rtf", tmp_path / "incoming", s)
    conv = got["requirement_conversion"]
    assert got["entry"]["id"] == "SRS-BRK-002" and got["entry"]["revision"] == "A"
    done = {c["text"]: c for c in conv["converted"]}
    assert set(done) == ALL_ELEVEN
    assert done["The software shall start in 2 s."]["attributes"] == {"Verification": "T"}
    assert got["conversion"]["converter"].startswith("built-in RTF text reader")
    assert any(n.startswith("RTF read as text only") for n in got["conversion"]["notes"])
