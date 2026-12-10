"""Word documents whose header is laid out the way authors lay it out in Word,
not as ESAM's own four-column table (tests/test_inbox_word.py):

    python tests/fixtures/word/make_headers.py tests/fixtures/word
    soffice --headless --convert-to 'doc:MS Word 97' --outdir tests/fixtures/word/_hdr tests/fixtures/word/_hdr/*.docx
    (then name each .doc header_<layout>_<ID>.doc, as below, and delete _hdr/)

    STP-BRK-001.doc   a title block: one label and its value per table row; the id is only in the table
    STR-BRK-001.doc   "Label: value" lines under a bold "<ID>: <name>" first line (no Title style)
    ICD-ENG-001.doc   the id after the name in the title, and a row of labels: Doc No. | Rev | Attached to
"""
import sys
from pathlib import Path

from docx import Document


def title_block(path: Path) -> None:
    d = Document()
    d.add_paragraph("Brake Control ECU Software Test Plan", style="Title")
    t = d.add_table(rows=0, cols=2)
    for label, value in (("Document", "STP-BRK-001"), ("Document type", "Software Test Plan"), ("Revision", "B"),
                         ("Subsystem", "SUB-BRK-ECU"), ("Author", "A. Engineer")):
        row = t.add_row().cells
        row[0].text, row[1].text = label, value
    d.add_heading("1. Scope", level=1)
    d.add_paragraph("How the Brake Control ECU software is qualified.")
    d.add_heading("3. Test environment", level=1)
    d.add_paragraph("A hardware-in-the-loop rig with four wheel-speed simulators.")
    d.add_heading("4. Planned tests", level=1)
    d.add_paragraph("Slip regulation (SW-SRS-BRK-010, SW-SRS-BRK-011) is tested on the rig; "
                    "status reporting (SW-SRS-BRK-030) on a bus analyser.")
    d.save(path)


def label_lines(path: Path) -> None:
    d = Document()
    d.add_paragraph().add_run("STR-BRK-001: Brake Control ECU Software Test Report").bold = True
    for line in ("Document No: STR-BRK-001", "Rev: A", "Subsystem: SUB-BRK-ECU", "Date: 2026-12-01"):
        d.add_paragraph(line)
    d.add_heading("1. Scope", level=1)
    d.add_paragraph("Results of qualification testing of the Brake Control ECU software, build 3.")
    d.add_heading("4. Results", level=1)
    t = d.add_table(rows=1, cols=3)
    for cell, text in zip(t.rows[0].cells, ("Test case", "Result", "Note")):
        cell.text = text
    for case, result, note in (("TC-BRK-010", "Pass", ""), ("TC-BRK-011", "Failed", "pressure released after 31 ms")):
        row = t.add_row().cells
        row[0].text, row[1].text, row[2].text = case, result, note
    d.save(path)


def id_after_name(path: Path) -> None:
    d = Document()
    d.add_paragraph("Engine Control Module Interface Control Document (ICD-ENG-001)", style="Title")
    t = d.add_table(rows=2, cols=3)
    for cell, text in zip(t.rows[0].cells, ("Doc No.", "Rev", "Attached to")):
        cell.text = text
    for cell, text in zip(t.rows[1].cells, ("ICD-ENG-001", "A", "SUB-ENG-ECM")):
        cell.text = text
    d.add_heading("1. Scope", level=1)
    d.add_paragraph("The messages the Engine Control Module (SUB-ENG-ECM) exchanges over the J1939 backbone (SUB-J1939-BB).")
    d.add_heading("2. Received", level=1)
    d.add_paragraph("EBC1 (PGN 61441) from SUB-BRK-ECU, used for traction control.")
    d.save(path)


if __name__ == "__main__":
    out = Path(sys.argv[1]) / "_hdr"
    out.mkdir(parents=True, exist_ok=True)
    title_block(out / "STP-BRK-001.docx")
    label_lines(out / "STR-BRK-001.docx")
    id_after_name(out / "ICD-ENG-001.docx")
