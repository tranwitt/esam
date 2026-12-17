"""At review, requirements a document states in a layout ESAM does not read (a table, numbered
paragraphs, its own ids, or nothing but prose) are converted to ESAM's form, so that an SRS with
requirements does not arrive in the graph with none (esamkit.intake.convert_stated_requirements).
The conversion is word for word, insert-only, shown to the SE, and can be switched off."""

import json
import shutil
from dataclasses import replace

import pytest

from esamkit import intake, restructure, runs
from esamkit.config import PROJECT_ROOT, settings
from esamkit.intake import conversion_report, conversion_summary, read_header, receive
from esamkit.traceability import read_requirements

HEAD = "# SRS-BRK-002 — Brake ECU software requirements, increment 2\n\nRevision: {rev}\n\n## 3. Requirements\n\n"
TABLE = ("| Req ID | Requirement | Verification | Parent |\n|---|---|---|---|\n"
         "| REQ-012 | The software shall release the brake on throttle. | Test | SYS-SSDD-SUSP-040 |\n"
         "| REQ-013 | The software shall log every fault. | Analysis | |\n")
MIXED = (HEAD.format(rev="A")
         + "- **SW-SRS-BRK-070** The software shall hold brake pressure.\n  Verification: T | Traces to: SYS-SSDD-SUSP-040\n\n"
         + TABLE + "\n3.2.1 The software shall report its state every 100 ms.\n\n"
         "The supplier is responsible for the layout. The unit shall survive a cold start.\n")


@pytest.fixture
def s(tmp_path):
    shutil.copytree(settings.documents_dir, tmp_path / "documents")
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    return replace(settings, baseline_yaml=tmp_path / "baseline.yaml", documents_dir=tmp_path / "documents",
                   diagrams="local", vision_model="", convert_requirements=True, convert_candidates=False)


def arrive(tmp_path, s, text, name="delivered.md", **kw):
    f = tmp_path / name
    f.write_text(text)
    folder = tmp_path / f"in_{len(list(tmp_path.glob('in_*')))}"
    got = receive(f, folder / "incoming", s, **kw)
    return got, folder


def read(folder, got):
    text = (folder / got["document"]).read_text()
    return text, {v.eid: v.props for v in read_requirements(text, got["entry"]["id"], "SUB-BRK-ECU").vertices}


def test_requirements_in_a_table_and_numbered_paragraphs_reach_the_graph(tmp_path, s):
    assert len(read_requirements(MIXED, "SRS-BRK-002", "SUB-BRK-ECU").vertices) == 1          # as written: one of four
    got, folder = arrive(tmp_path, s, MIXED)
    conv = got["requirement_conversion"]
    text, reqs = read(folder, got)
    assert len(reqs) == 5 and conv["already"] == 1
    by_own = {c["original_id"]: c for c in conv["converted"]}
    assert set(by_own) == {"REQ-012", "REQ-013", "3.2.1", ""}
    r12 = reqs[by_own["REQ-012"]["id"]]
    assert (r12["text"], r12["verification"], r12["traces_to"], r12["original_id"]) == (
        "The software shall release the brake on throttle.", ["T"], ["SYS-SSDD-SUSP-040"], "REQ-012")
    assert reqs[by_own["REQ-013"]["id"]]["verification"] == ["A"] and by_own["3.2.1"]["found_as"] == "numbered"
    assert all(i.startswith("SW-SRS-BRK-") for i in reqs) and "SW-SRS-BRK-070" in reqs
    # nothing of the document was changed or removed: taking the added lines out gives it back
    assert (folder / conv["as_received"]).read_text() == MIXED and got["original"] == conv["as_received"]
    added = {line for c in conv["converted"] for line in restructure.Statement(
        c["text"], 0, 0, "", "", c["original_id"], c["attributes"], [], c["id"]).drafted()}
    assert [x for x in text.split("\n") if x not in added and x != ""] == [x for x in MIXED.split("\n") if x != ""]
    # a 'shall' sentence of a paragraph in the requirements section is one of them
    assert by_own[""]["text"] == "The unit shall survive a cold start." and by_own[""]["found_as"] == "paragraph"
    assert conv["left_as_text"] == []


def test_the_se_is_told_what_was_converted(tmp_path, s):
    got, folder = arrive(tmp_path, s, MIXED)
    conv = got["requirement_conversion"]
    lines = conversion_summary(conv)
    assert lines[0].startswith("4 requirement(s) the document states in another layout were converted to ESAM's form")
    assert "2 from a table, 1 from paragraphs with their own id, 1 from paragraphs in a requirements section" in lines[0]
    assert "1 already readable as written" in lines[0]
    assert any("← REQ-012: The software shall release the brake on throttle." in x for x in lines)
    assert "review --no-convert" in lines[-1]
    report = (folder / conv["report"]).read_text()
    assert "| ESAM id | Original id | Line | Section | Found as | Look at | Text |" in report
    assert "| REQ-013 |" in report and "The unit shall survive a cold start." in report


def test_a_document_that_is_only_prose_has_its_shall_sentences_converted(tmp_path, s):
    prose = (HEAD.format(rev="A") + "The software shall hold brake pressure on a slope. It is expected that the driver is "
             "seated.\n\nWhen the throttle is pressed the software shall release the brake within 200 ms.\n")
    got, folder = arrive(tmp_path, s, prose)
    conv = got["requirement_conversion"]
    _, reqs = read(folder, got)
    assert sorted(p["text"] for p in reqs.values()) == [
        "The software shall hold brake pressure on a slope.",
        "When the throttle is pressed the software shall release the brake within 200 ms."]
    assert {c["found_as"] for c in conv["converted"]} == {"paragraph"} and conv["left_as_text"] == []


def test_documents_already_in_form_are_not_touched(tmp_path, s):
    staged = sorted((PROJECT_ROOT / "lessons").rglob("staged/*.md"))
    files = [f for f in sorted(settings.documents_dir.glob("*.md")) + staged if read_header(f.read_text()).get("id")]
    assert len(files) > 8
    for n, f in enumerate(files):
        got = receive(f, tmp_path / f"in{n}" / "incoming", s)
        conv = got["requirement_conversion"]
        assert not conv or (conv["converted"] == [] and conv["not_converted"] == ""), f.name
        assert (tmp_path / f"in{n}" / got["document"]).read_text() == f.read_text(), f.name
        assert not (tmp_path / f"in{n}" / "incoming" / "as_received").exists() and got["original"] is None
        assert conversion_summary(conv) == [] or "left as text for you to judge" in conversion_summary(conv)[0]


def test_it_can_be_switched_off(tmp_path, s):
    got, folder = arrive(tmp_path, s, MIXED, convert_requirements=False)
    assert got["requirement_conversion"] is None and (folder / got["document"]).read_text() == MIXED
    got, folder = arrive(tmp_path, replace(s, convert_requirements=False), MIXED)
    assert got["requirement_conversion"] is None and (folder / got["document"]).read_text() == MIXED
    got, folder = arrive(tmp_path, replace(s, convert_requirements=False), MIXED, convert_requirements=True)
    assert len(got["requirement_conversion"]["converted"]) == 4


def test_a_document_type_that_states_no_requirements_is_not_converted_but_what_it_states_is_listed(tmp_path, s):
    sdd = "# SDD-BRK-002 — Brake ECU software design\n\nRevision: A\n\n## 2. Design\n\n| ID | Requirement |\n|---|---|\n| D-1 | The task shall run at 100 Hz. |\n"
    got, folder = arrive(tmp_path, s, sdd)
    conv = got["requirement_conversion"]
    assert got["entry"]["type"] == "sdd" and conv["converted"] == [] and conv["states_requirements"] is False
    assert (folder / got["document"]).read_text() == sdd and got["original"] is None           # ingested as it came
    assert [(x["original_id"], x["text"]) for x in conv["left_as_text"]] == [("D-1", "The task shall run at 100 Hz.")]
    line = conversion_summary(conv)[0]
    assert line.startswith("1 statement(s) in this document read like requirements (1 with an id of their own)")
    assert "a document of type sdd states no requirements under the ontology" in line
    assert "| D-1 | The task shall run at 100 Hz. |" in (folder / conv["report"]).read_text()
    plain = "# SDD-BRK-003 — Brake ECU software design\n\nRevision: A\n\n## 2. Design\n\nThe scheduler runs at 100 Hz.\n"
    assert arrive(tmp_path, s, plain, name="p.md")[0]["requirement_conversion"] is None        # nothing to say


def test_a_requirement_keeps_its_id_in_the_next_revision(tmp_path, s):
    first, folder = arrive(tmp_path, s, HEAD.format(rev="A") + TABLE)
    ids = {c["original_id"]: c["id"] for c in first["requirement_conversion"]["converted"]}
    shutil.copy2(folder / first["document"], s.documents_dir / "SRS-BRK-002.md")          # revision A is ingested
    # revision B: REQ-013 moved up and reworded, REQ-012 dropped, REQ-014 new, and a statement with no id of its own
    rev_b = (HEAD.format(rev="B") + "| Req ID | Requirement |\n|---|---|\n"
             "| REQ-014 | The software shall time-stamp every fault. |\n"
             "| REQ-013 | The software shall log every fault within 10 ms. |\n")
    second, _ = arrive(tmp_path, s, rev_b)
    now = {c["original_id"]: c for c in second["requirement_conversion"]["converted"]}
    assert now["REQ-013"]["id"] == ids["REQ-013"] and now["REQ-013"]["id_kept_from_previous_revision"]
    assert now["REQ-014"]["id"] not in ids.values() and not now["REQ-014"]["id_kept_from_previous_revision"]   # not REQ-012's old id
    assert "1 kept from the previous revision" in " ".join(conversion_summary(second["requirement_conversion"]))
    # with no id of its own, a statement is recognised by its words
    plain = restructure.ids_before("- **SW-SRS-BRK-200** The software shall dim the lamp.\n", {"id": "SRS-BRK-002", "type": "srs"})
    st = restructure.find("## 3\n\n3.1 The software shall dim the lamp.\n")
    restructure.number(st, "SRS-BRK-002", "srs", before=plain)
    assert st[0].id == "SW-SRS-BRK-200"


def test_when_it_cannot_convert_the_document_is_reviewed_as_it_came(tmp_path, s, monkeypatch):
    monkeypatch.setattr(restructure, "check", lambda *a, **k: ["the restructured document is not the original plus the drafted lines"])
    got, folder = arrive(tmp_path, s, MIXED)
    conv = got["requirement_conversion"]
    assert conv["converted"] == [] and "failed its own check" in conv["not_converted"]
    assert (folder / got["document"]).read_text() == MIXED and got["original"] is None
    assert conversion_summary(conv)[0].startswith("Requirements in another layout were NOT converted:")
    monkeypatch.setattr(restructure, "taken_ids", lambda *a, **k: (_ for _ in ()).throw(OSError("baseline unreadable")))
    got, folder = arrive(tmp_path, s, MIXED)
    assert "OSError: baseline unreadable" in got["requirement_conversion"]["not_converted"]
    assert (folder / got["document"]).read_text() == MIXED


def test_a_word_document_with_a_requirements_table(tmp_path, s):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_heading("SRS-BRK-002 Brake ECU software requirements, increment 2", 0)
    d.add_paragraph("Revision: A")
    d.add_heading("3. Requirements", 1)
    t = d.add_table(rows=3, cols=3)
    for r, row in enumerate([("Req ID", "Requirement", "Verification"),
                             ("BRK-REQ-1", "The software shall release the brake on throttle.", "Test"),
                             ("BRK-REQ-2", "The software shall log every fault.", "Inspection")]):
        for c, value in enumerate(row):
            t.cell(r, c).text = value
    f = tmp_path / "increment 2.docx"
    d.save(f)
    got = receive(f, tmp_path / "w" / "incoming", s)
    _, reqs = read(tmp_path / "w", got)
    assert sorted((p["original_id"], p["verification"]) for p in reqs.values()) == [("BRK-REQ-1", ["T"]), ("BRK-REQ-2", ["I"])]
    assert got["original"].endswith("original/increment 2.docx")                  # the Word file stays the original
    assert (tmp_path / "w" / got["requirement_conversion"]["as_received"]).exists()


def test_the_review_then_finds_them_and_the_run_says_so(tmp_path, s):
    from test_requirement_levels import Graph
    got, folder = arrive(tmp_path, s, MIXED)
    graph = Graph()
    intake.reload_graph(graph, s)
    text = (folder / got["document"]).read_text()
    review = intake.review_document(text, {**got["entry"], "attached_to": "SUB-BRK-ECU"}, graph, s)
    assert len(review["requirements"]) == 5 and not review.get("unread_requirements")
    assert not any("not read as requirements" in i for i in review["issues"])
    run = tmp_path / "20261210-110000_review_SRS-BRK-002_ab12"
    run.mkdir()
    (run / "state.json").write_text(json.dumps({"run_id": run.name, "state": "awaiting_approval", "entry": got["entry"],
                                                "requirement_conversion": got["requirement_conversion"]}))
    assert runs.summary(run)["converted_requirements"] == 4
    page = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()
    assert "r.converted_requirements ?" in page and '"requirement_conversion.md": "converted requirements"' in page
    main = (PROJECT_ROOT / "crew" / "main.py").read_text()
    assert '"--no-convert"' in main and "## Requirements converted to ESAM's form" in main


# ── A requirement the document states more than once (esamkit.restructure.unique) ──

REPEATS_HEAD = "# SRS-BRK-002 — Brake ECU software requirements, increment 2\n\nRevision: A\n\n"


def test_the_review_says_what_was_stated_more_than_once(tmp_path, s):
    text = (REPEATS_HEAD + "## 1 Summary\n\nThe software shall hold the brake on a slope.\n\n## 3. Requirements\n\n| Req ID | Requirement | Verification |\n|---|---|---|\n"
            "| REQ-012 | The software shall hold the brake on a slope. | Test |\n| REQ-013 | The software shall log every fault. | Analysis |\n\n"
            "As stated in REQ-013, the software shall log every fault.\n")
    got, _ = arrive(tmp_path, replace(s, convert_candidates=True), text)
    conv = got["requirement_conversion"]
    first, second = (c["id"] for c in conv["converted"])
    assert [(c["original_id"], c["also_at"], c["candidate"]) for c in conv["converted"]] == [("REQ-012", [7], False), ("REQ-013", [16], False)]
    assert [(r["line"], r["same_as"]) for r in conv["repeats"]] == [(7, first), (16, second)]
    summary = " ".join(conversion_summary(conv))
    assert "2 requirement(s) the document states in another layout were converted" in summary
    assert "2 statement(s) repeat a requirement the document states elsewhere" in summary and f"line 7 repeats {first}" in summary
    assert "need a look" not in summary and "candidates" not in summary        # a repeat is not a problem with the one that was taken
    report = conversion_report({"id": "SRS-BRK-002"}, conv)
    assert "## Stated more than once" in report and f"| 7 | prose | — | the same words are stated again | {first} |" in report
    assert f"| 16 | paragraph | — | it points back at a requirement stated elsewhere | {second} |" in report
