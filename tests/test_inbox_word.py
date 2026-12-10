"""Legacy Word files (.doc) go through the inbox like markdown: found in the
folder, converted, classified, checked against the ontology and reviewed.

Each file is read twice where possible: by the built-in .doc reader (always
there) and through LibreOffice (when installed). The agents are not run; the
functions their tools call are.

One sample (header_label_lines_STR-BRK-001.doc) ends with a table, which
LibreOffice flattens into a line of text when it reads the file: the reader
notices the lost rows and uses the built-in reader instead."""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

import wordfiles as wf
from esamkit import intake
from esamkit.config import PROJECT_ROOT, settings
from esamkit.ontology import load_ontology
from esamkit.readers import document_files
from test_requirement_levels import Graph

WORD = PROJECT_ROOT / "tests" / "fixtures" / "word"
STAGED = PROJECT_ROOT / "lessons" / "06_missing_document" / "staged"
HAS_OFFICE = bool(shutil.which("soffice") or shutil.which("libreoffice"))
CONVERTERS = ["builtin"] + (["auto"] if HAS_OFFICE else [])        # auto: through LibreOffice when it is installed


@pytest.fixture(params=CONVERTERS)
def bench(request, tmp_path):
    """The corpus (with the brake test description ingested, so the graph has test cases) and an empty inbox."""
    docs = tmp_path / "documents"
    shutil.copytree(settings.documents_dir, docs)
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    s = replace(settings, baseline_yaml=tmp_path / "baseline.yaml", documents_dir=docs, diagrams="local", vision_model="",
                doc_converter=request.param)
    graph = Graph()
    intake.reload_graph(graph, s)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    return s, graph, inbox, tmp_path


def through_the_inbox(path, s, graph, tmp_path):
    got = intake.receive(path, tmp_path / "runs" / path.stem / "incoming", s)
    entry = got["entry"]
    text = (tmp_path / "runs" / path.stem / got["document"]).read_text()
    return got, intake.ontology_check(load_ontology(), s.baseline_yaml, entry), intake.review_document(text, entry, graph, s)


def test_doc_files_are_found_in_the_inbox_whatever_the_case_of_the_extension(bench):
    _, _, inbox, _ = bench
    shutil.copy2(WORD / "STD-BRK-001.doc", inbox / "STD-BRK-001.doc")
    shutil.copy2(WORD / "SRS-PWR-001.doc", inbox / "SRS-PWR-001.DOC")
    (inbox / "~$D-BRK-001.doc").write_bytes(b"Word's lock file while the document is open")
    (inbox / ".~lock.STD-BRK-001.doc#").write_bytes(b"LibreOffice's")
    assert [p.name for p in document_files(inbox)] == ["SRS-PWR-001.DOC", "STD-BRK-001.doc"]


def test_a_test_description_in_doc_is_reviewed_like_its_markdown(bench):
    s, graph, inbox, tmp_path = bench
    shutil.copy2(WORD / "STD-BRK-001.doc", inbox / "STD-BRK-001.doc")
    got, check, review = through_the_inbox(inbox / "STD-BRK-001.doc", s, graph, tmp_path)
    assert got["entry"] == {"id": "STD-BRK-001", "name": "Brake Control ECU Software Test Description", "type": "std",
                            "revision": "A", "attached_to": "SUB-BRK-ECU", "file": "STD-BRK-001.md"}
    assert got["conversion"]["from"] == "STD-BRK-001.doc" and got["original"].endswith("original/STD-BRK-001.doc")
    assert check["ok"], check
    # the same review the markdown the .doc was made from gets
    md = intake.review_document((STAGED / "STD-BRK-001.md").read_text(), got["entry"], graph, s)
    assert [c["id"] for c in review["test_cases"]] == [c["id"] for c in md["test_cases"]] == [
        "TC-BRK-010", "TC-BRK-011", "TC-BRK-021", "TC-BRK-030"]
    assert [[r["id"] for r in c["verifies"]] for c in review["test_cases"]] == [[r["id"] for r in c["verifies"]] for c in md["test_cases"]]
    assert review["issues"] == md["issues"] == [] and review["still_untested"] == md["still_untested"]


def test_requirements_in_a_doc_are_read_with_their_links(bench):
    s, graph, inbox, tmp_path = bench
    shutil.copy2(WORD / "SRS-BRK-001.doc", inbox / "SRS-BRK-001.doc")
    got = intake.receive(inbox / "SRS-BRK-001.doc", tmp_path / "runs" / "srs" / "incoming", s,
                         {"revision": "B", "attached_to": "SUB-BRK-ECU"})       # this sample has no header table
    entry = got["entry"]
    review = intake.review_document((tmp_path / "runs" / "srs" / got["document"]).read_text(), entry, graph, s)
    assert intake.ontology_check(load_ontology(), s.baseline_yaml, entry)["ok"]
    assert len(review["requirements"]) == 9 and review["levels"] == {"system": 0, "software": 9}
    by_id = {r["id"]: r for r in review["requirements"]}
    assert by_id["SW-SRS-BRK-020"]["parents"] == ["SYS-SSDD-SUSP-040", "SYS-SSDD-SUSP-041"]
    assert by_id["SW-SRS-BRK-010"]["parents"] == ["SYS-SSDD-SUSP-040"]          # named from the SSDD's side
    assert review["issues"] == []


@pytest.mark.parametrize("name, entry", [
    # one label and its value per table row; the id is only in the table; "Document type" is spelt out
    ("header_title_block_STP-BRK-001.doc",
     {"id": "STP-BRK-001", "name": "Brake Control ECU Software Test Plan", "type": "stp", "revision": "B",
      "attached_to": "SUB-BRK-ECU"}),
    # "Label: value" lines under a bold "<ID>: <name>" first line
    ("header_label_lines_STR-BRK-001.doc",
     {"id": "STR-BRK-001", "name": "Brake Control ECU Software Test Report", "type": "str", "revision": "A",
      "attached_to": "SUB-BRK-ECU"}),
    # the id after the name in the title; a row of labels: Doc No. | Rev | Attached to
    ("header_id_after_name_ICD-ENG-001.doc",
     {"id": "ICD-ENG-001", "name": "Engine Control Module Interface Control Document", "type": "icd", "revision": "A",
      "attached_to": "SUB-ENG-ECM"}),
])
def test_the_header_is_read_in_the_layouts_word_authors_use(bench, name, entry):
    s, graph, inbox, tmp_path = bench
    shutil.copy2(WORD / name, inbox / name)
    got, check, review = through_the_inbox(inbox / name, s, graph, tmp_path)
    assert got["entry"] == {**entry, "file": f"{entry['id']}.md"}
    assert check["ok"], check
    assert review["type"] == entry["type"] and len(review["sections"]) >= 2 and review["chunks"] >= 1


def test_the_test_report_in_doc_is_set_against_the_graph(bench):
    s, graph, inbox, tmp_path = bench
    name = "header_label_lines_STR-BRK-001.doc"
    shutil.copy2(WORD / name, inbox / name)
    _, _, review = through_the_inbox(inbox / name, s, graph, tmp_path)
    assert "TC-BRK-011" in str(review) and review["mentions"]["entries"] == ["SUB-BRK-ECU"]


def test_a_doc_that_does_not_say_what_it_is_gives_no_entry_id(bench):
    s, _, inbox, tmp_path = bench
    (inbox / "notes.doc").write_bytes(wf.make_doc([("Minutes of the brake review.\r", False)]))
    got = intake.receive(inbox / "notes.doc", tmp_path / "runs" / "notes" / "incoming", s)
    assert "id" not in got["entry"] and got["document"] is None
    # ... and the SE can say what it is
    got = intake.receive(inbox / "notes.doc", tmp_path / "runs" / "notes" / "incoming", s,
                         {"id": "STP-BRK-002", "name": "Brake review minutes", "revision": "A", "attached_to": "SUB-BRK-ECU"})
    assert got["entry"]["id"] == "STP-BRK-002" and got["conversion"]["from"] == "notes.doc"


def test_the_inbox_keeps_what_it_could_not_review(bench):
    s, graph, inbox, tmp_path = bench
    shutil.copy2(WORD / "STD-BRK-001.doc", inbox / "STD-BRK-001.doc")
    (inbox / "notes.doc").write_bytes(wf.make_doc([("Minutes of the brake review.\r", False)]))
    (inbox / "locked.doc").write_bytes(wf.make_doc([("secret\r", False)], encrypted=True))
    (inbox / "done").mkdir()
    (inbox / "done" / "STD-BRK-001.doc").write_bytes(b"an earlier delivery")

    def review(path):                       # what `crew.main inbox` does per file, without the agents
        from esamkit.readers import UnsupportedDocument
        try:
            got = intake.receive(path, tmp_path / "runs" / path.stem / "incoming", s)
        except UnsupportedDocument:
            return 1
        return 0 if got["entry"].get("id") else 1

    out = intake.sweep_inbox(inbox, review)
    assert out == {"reviewed": ["STD-BRK-001.doc"], "left": ["locked.doc", "notes.doc"], "rc": 1}
    assert sorted(p.name for p in document_files(inbox)) == ["locked.doc", "notes.doc"]          # still there to be seen
    assert (inbox / "done" / "STD-BRK-001.doc").read_bytes() == b"an earlier delivery"          # never overwritten
    assert (inbox / "done" / "STD-BRK-001-2.doc").read_bytes() == (WORD / "STD-BRK-001.doc").read_bytes()
    assert intake.sweep_inbox(inbox, lambda p: 0) == {"reviewed": ["locked.doc", "notes.doc"], "left": [], "rc": 0}


@pytest.mark.skipif(not HAS_OFFICE, reason="LibreOffice is not installed")
def test_a_table_libreoffice_loses_is_not_lost(tmp_path):
    from esamkit.readers import convert
    path = WORD / "header_label_lines_STR-BRK-001.doc"
    auto = convert(path, replace(settings, doc_converter="auto", diagrams="local"))
    assert "| TC-BRK-011 | Failed | pressure released after 31 ms |" in auto.text
    assert auto.converter == "built-in .doc reader"
    assert any("lost table rows (0 of the 3 in the file); the built-in .doc reader was used" in n for n in auto.notes)
    forced = convert(path, replace(settings, doc_converter="libreoffice", diagrams="local"))       # told to use it: say so
    assert "| TC-BRK-011 |" not in forced.text
    assert any("lost table rows" in n and "check every table against the original" in n for n in forced.notes)
    # a document LibreOffice converts whole is still read through it
    whole = convert(WORD / "STD-BRK-001.doc", replace(settings, doc_converter="auto", diagrams="local"))
    assert whole.converter.startswith("LibreOffice") and not any("lost" in n for n in whole.notes)


def test_header_fields_in_every_layout_and_not_from_prose():
    read = intake.read_header
    # ESAM's own layout, unchanged
    assert read("# SRS-BRK-001 — Brake SRS\n\n| Document | Type | Revision | Subsystem |\n|---|---|---|---|\n"
                "| SRS-BRK-001 | SRS | B | SUB-BRK-ECU |\n") == {
        "id": "SRS-BRK-001", "name": "Brake SRS", "type": "srs", "revision": "B", "attached_to": "SUB-BRK-ECU", "file": "SRS-BRK-001.md"}
    # a title block, bold labels, a part
    assert read("# SDD-DCL-002: Cluster design\n\n| **Document** | SDD-DCL-002 |\n|---|---|\n| **Issue** | 1.2 |\n"
                "| **System** | SYS-VETR |\n| **Part** | 2 / 3 |\n") == {
        "id": "SDD-DCL-002", "name": "Cluster design", "type": "sdd", "revision": "1.2", "attached_to": "SYS-VETR",
        "part": "2 of 3", "file": "SDD-DCL-002.md"}
    # label lines; the title has no separator at all
    assert read("# STP-BRK-001 Brake test plan\n\n**Rev:** C\n\nAttached to: SUB-BRK-ECU\n")["revision"] == "C"
    assert read("# STP-BRK-001 Brake test plan\n\n**Rev:** C\n\nAttached to: SUB-BRK-ECU\n")["attached_to"] == "SUB-BRK-ECU"
    # prose that happens to start with a label is not a header field
    e = read("# STP-BRK-001 — Brake test plan\n\nIssue: the brake fades after ten stops.\n\nSystem: see section 2.\n\n"
             "Version: 2 of the protocol is used.\n")
    assert "revision" not in e and "attached_to" not in e
    # nothing that says what it is
    assert read("# Minutes\n\nRevision: A\n") == {"revision": "A"}
    # the header is looked for at the start only
    assert "revision" not in read("# STP-BRK-001 — Plan\n" + "\ntext\n" * 60 + "\nRevision: Z\n")


# ── a .doc whose allocation table is damaged or missing ──────────────────────

def _damage(data: bytes, how: str) -> bytes:
    import struct
    if how == "no allocation sectors named":
        return data[:0x4C] + b"\xff" * 436 + data[0x200:]
    if how == "directory pointer wrong":
        return data[:0x30] + struct.pack("<I", 0x00FFFFF0) + data[0x34:]
    out = bytearray(data)                                       # "allocation table zeroed"
    for s in struct.unpack_from("<109I", data, 0x4C):
        if s < 0xFFFFFFF0:
            out[(s + 1) * 512:(s + 2) * 512] = b"\0" * 512
    return bytes(out)


@pytest.mark.parametrize("how", ["no allocation sectors named", "directory pointer wrong", "allocation table zeroed"])
@pytest.mark.parametrize("name", ["STD-BRK-001.doc", "SRS-BRK-001.doc", "header_title_block_STP-BRK-001.doc"])
def test_a_doc_with_a_damaged_allocation_table_is_still_read(name, how):
    from esamkit.docmodel import to_markdown
    from esamkit.word_doc import parse_doc
    good = (WORD / name).read_bytes()
    want, _ = parse_doc(good)
    got, notes = parse_doc(_damage(good, how))
    assert to_markdown(got, None) == to_markdown(want, None)                 # the same text as the intact file
    assert any("allocation table is damaged" in n and "Check the text against the original" in n for n in notes)


def test_the_damaged_doc_goes_through_the_inbox_with_the_note(bench):
    s, graph, inbox, tmp_path = bench
    (inbox / "STD-BRK-001.doc").write_bytes(_damage((WORD / "STD-BRK-001.doc").read_bytes(), "no allocation sectors named"))
    got, check, review = through_the_inbox(inbox / "STD-BRK-001.doc", s, graph, tmp_path)
    assert got["entry"]["id"] == "STD-BRK-001" and check["ok"] and len(review["test_cases"]) == 4
    if s.doc_converter == "builtin":                # through LibreOffice the file is repaired on the way
        assert any("allocation table is damaged" in n for n in got["conversion"]["notes"])


def test_an_incomplete_doc_is_refused_with_the_facts_and_what_to_do():
    from esamkit.word_doc import DocError, inspect, parse_doc
    good = (WORD / "STD-BRK-001.doc").read_bytes()
    with pytest.raises(DocError) as cut:                                    # cut short in transfer
        parse_doc(good[:6000])
    assert "damaged or incomplete" in str(cut.value) and "6000 bytes" in str(cut.value)
    assert "past the end of the file" in str(cut.value) and "Get the file again" in str(cut.value)
    with pytest.raises(DocError) as empty:                                  # a placeholder: the right size, no contents
        parse_doc(good[:1024] + b"\0" * (len(good) - 1024))
    assert "% of the file is empty (zero bytes)" in str(empty.value) and "partly downloaded or copied" in str(empty.value)
    with pytest.raises(DocError, match="no directory"):
        parse_doc(good[:8] + b"\0" * 22 + b"\x09\x00\x06\x00" + b"\xff" * 2000)
    # the structure report shows no document text
    report = inspect(good)
    assert "'WordDocument': 9789 bytes" in report and "read as a Word document" in report and "TC-BRK" not in report
    assert "not readable as a .doc" in inspect(b"not a word file at all")
