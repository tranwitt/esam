"""The standards library: citations resolve only to real clauses, and the
tables held as data match the text extracted from the standard."""

import re
import shutil

import pytest

from esamkit import standards
from esamkit.config import PROJECT_ROOT
from esamkit.ontology import load_ontology
from esamkit.standards import default_library, for_document_type, outline_check

LIB = default_library()


@pytest.mark.parametrize("citation,clause", [
    ("MIL-STD-882E 4.4.2", "4.4.2"), ("MIL-STD-882E B.2.2.5a", "B.2.2.5"), ("MIL-STD-882E Table V", "4.4.2"),
    ("MIL-STD-882E Table IV", "4.4.1"), ("MIL-STD-882E 3.2.31", "3.2.31"), ("DI-IPSC-81433A 3.7", "3.7"),
    ("DI-IPSC-81433A 3.3.xe", "3.3.x"), ("DI-IPSC-81433A 4b", "4"),
    ("DI-IPSC-81435 4.1", "4.1"), ("DI-IPSC-81435 5.x", "5.x"), ("DI-IPSC-81432 4.3.x", "4.3.x"),
    ("DI-IPSC-81434 3.y", "3.y"), ("DI-IPSC-81436 3.xa", "3.x"), ("DI-IPSC-81438 4.2.x.y", "4.2.x.y"),
    ("DI-IPSC-81439 4.x.y.4", "4.x.y.4"), ("DI-IPSC-81440 4.x.2.y", "4.x.2.y"), ("DI-IPSC-81440 I.10.1f", "I.10.1")])
def test_real_citations_resolve(citation, clause):
    r = LIB.resolve(citation)
    assert r["ok"] and r["clause"] == clause and r["text"]


@pytest.mark.parametrize("citation", [
    "MIL-STD-882E 4.4.9", "MIL-STD-882E B.2.2.5k", "MIL-STD-882 4.4.2", "DO-178C 6.3",
    "ISO/IEC/IEEE-29148 5.2.5", "MIL-STD-882E", "DI-IPSC-81433A 3.19",
    "DI-IPSC-81435A 4", "DI-IPSC-81435 8", "DI-IPSC-81439 4.x.y.8", "DI-IPSC-81437 1"])       # rev A and the DBDD are not held
def test_made_up_or_unheld_citations_do_not(citation):
    assert not LIB.resolve(citation)["ok"]


def test_table_v_matches_the_extracted_text():
    text = LIB.resolve("MIL-STD-882E Table V")["text"]
    for scc in range(1, 6):
        row = re.search(rf"^\s*{scc}\s+(SwCI \d)\s+(SwCI \d)\s+(SwCI \d)\s+(SwCI \d)\s*$", text, re.M)
        assert row, scc
        for col, sev in enumerate(["Catastrophic", "Critical", "Marginal", "Negligible"]):
            assert LIB.swci(sev, scc) == row[col + 1]
    # the layout puts the 'SwCI n' label inside a hyphenated line break: take labels out first
    flat = " ".join(re.sub(r"-\s+SwCI \d\s+", "-", text).split())
    for swci in ("SwCI 1", "SwCI 2", "SwCI 3", "SwCI 4"):
        lor = " ".join(LIB.level_of_rigor(swci).split())
        assert lor in flat or lor in " ".join(re.sub(r"\s+SwCI \d\s+", " ", text).split()), swci


def test_table_vi_risk_levels_match_the_extracted_text():
    flat = " ".join(LIB.resolve("MIL-STD-882E Table VI")["text"].split())
    for swci in ("SwCI 1", "SwCI 2", "SwCI 3", "SwCI 4"):
        assert f"{swci} {LIB.unmet_lor_risk(swci)}" in flat


def test_did_outline_is_complete():
    want = ["1", "1.1", "1.2", "1.3", "2", "3", "3.1", "3.2", "3.3", "3.3.1", "3.4", "3.5", "3.6", "3.7", "3.8",
            "3.9", "3.10", "3.10.1", "3.10.2", "3.10.3", "3.10.4", "3.11", "3.12", "3.13", "3.14", "3.15", "3.16",
            "3.17", "3.18", "4", "5", "6"]
    assert set(want) <= set(LIB.clauses("DI-IPSC-81433A"))


def test_copyrighted_standard_is_held_by_name_only():
    s = LIB.standards["ISO/IEC/IEEE-29148"]
    assert s["text"] is None and "singular" in s["characteristics"]


# ── the data item description of every document type the inbox reviews ──────

DIDS = {"DI-IPSC-81432": ("ssdd", ["Scope", "Referenced documents", "System-wide design decisions", "System architectural design",
                                   "Requirements traceability", "Notes"]),
        "DI-IPSC-81434": ("icd", ["Scope", "Referenced documents", "Requirements", "Qualification provisions",
                                  "Requirements traceability", "Notes"]),
        "DI-IPSC-81435": ("sdd", ["Scope", "Referenced documents", "CSCI-wide design decisions", "CSCI architectural design",
                                  "CSCI detailed design", "Requirements traceability", "Notes"]),
        "DI-IPSC-81436": ("icd", ["Scope", "Referenced documents", "Interface design", "Requirements traceability", "Notes"]),
        "DI-IPSC-81438": ("stp", ["Scope", "Referenced documents", "Software test environment", "Test identification",
                                  "Test schedules", "Requirements traceability", "Notes"]),
        "DI-IPSC-81439": ("std", ["Scope", "Referenced documents", "Test preparations", "Test descriptions",
                                  "Requirements traceability", "Notes"]),
        "DI-IPSC-81440": ("str", ["Scope", "Referenced documents", "Overview of test results", "Detailed test results",
                                  "Test log", "Notes"])}


def test_every_document_type_of_the_ontology_has_its_specification_in_the_library():
    types = set(load_ontology().document_types)
    assert {t: for_document_type(t) for t in sorted(types)} == {
        "icd": ["DI-IPSC-81434", "DI-IPSC-81436"], "sdd": ["DI-IPSC-81435"], "srs": ["DI-IPSC-81433A"],
        "ssdd": ["DI-IPSC-81432"], "std": ["DI-IPSC-81439"], "stp": ["DI-IPSC-81438"], "str": ["DI-IPSC-81440"]}
    assert for_document_type("sss") == []                              # a type with no DID held: nothing to compare with


@pytest.mark.parametrize("std", sorted(DIDS))
def test_each_did_is_held_whole_and_says_where_it_came_from(std):
    spec, clauses = LIB.standards[std], LIB.clauses(std)
    doc_type, top = DIDS[std]
    assert spec["document_type"] == doc_type
    assert [c["title"] for cid, c in clauses.items() if cid.isdigit()] == top          # 1, 2, 3 ... in order, none missing
    assert list(clauses)[:4] == ["I.3", "I.7", "I.10.1", "I.10.2"]
    assert all(c["text"] for c in clauses.values()), [cid for cid, c in clauses.items() if not c["text"]]
    assert "This DID supersedes" in clauses["I.7"]["text"] and "i." in clauses["I.10.1"]["text"]
    assert "Approved for public release" in spec["distribution"] and f"{std}A" in spec["not_included"]
    pdf = PROJECT_ROOT / spec["source"]["file"]
    assert standards.sha256(pdf) == spec["source"]["sha256"]                           # the PDF kept is the one described
    head = (LIB.dir / spec["text"]).read_text().split("## ")[0]
    assert std in head and "1994 issue" in head and "not held" in head


@pytest.mark.skipif(not shutil.which("pdftotext"), reason="pdftotext (poppler) is not installed")
@pytest.mark.parametrize("std", sorted(DIDS))
def test_the_text_held_is_what_the_pdf_gives(std):
    spec = LIB.standards[std]
    assert standards.did_text(PROJECT_ROOT / spec["source"]["file"]) == (LIB.dir / spec["text"]).read_text()
    assert standards.did_facts(PROJECT_ROOT / spec["source"]["file"])["number"] == std


def test_a_documents_headings_against_its_did():
    got = outline_check(["Scope", "System architecture", "Hydraulic control", "Unit interfaces", "Design decisions"], "DI-IPSC-81432")
    assert [(s["clause"], s["heading"]) for s in got["sections"]] == [
        ("DI-IPSC-81432 1", "Scope"), ("DI-IPSC-81432 2", None), ("DI-IPSC-81432 3", "Design decisions"),
        ("DI-IPSC-81432 4", "System architecture"), ("DI-IPSC-81432 5", None), ("DI-IPSC-81432 6", None)]
    assert got["not_found"] == ["DI-IPSC-81432 2 Referenced documents", "DI-IPSC-81432 5 Requirements traceability",
                                "DI-IPSC-81432 6 Notes"]
    for line in got["not_found"]:                                      # each is a citation the library resolves
        assert LIB.resolve(" ".join(line.split()[:2]))["ok"]
    whole = outline_check(DIDS["DI-IPSC-81440"][1], "DI-IPSC-81440")
    assert whole["not_found"] == [] and outline_check([], "DI-IPSC-81440")["not_found"][0] == "DI-IPSC-81440 1 Scope"
