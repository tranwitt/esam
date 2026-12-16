"""Writes requirements_loose.doc, .docx, .rtf, .odt, .pdf and .txt: an SRS whose requirements are stated every
way but ESAM's.
Run it where python-docx and LibreOffice are installed:  python tests/fixtures/word/make_loose_requirements.py"""

import subprocess
import tempfile
from pathlib import Path

from docx import Document

HERE = Path(__file__).parent


def build(path: Path) -> None:
    d = Document()
    d.add_heading("SRS-BRK-002 Brake ECU software requirements, increment 2", 0)
    d.add_paragraph("Revision: A")
    d.add_heading("1. Scope", 1)
    d.add_paragraph("This document states the software requirements of increment 2. The supplier shall deliver a build "
                    "every month. The harness must be shielded.")
    d.add_heading("3. Requirements", 1)
    d.add_paragraph("REQ-012: The software shall release the brake on throttle.")
    d.add_paragraph("Verification: Test")
    d.add_paragraph("Parent: SYS-SSDD-SUSP-040")
    d.add_paragraph("BRK-REQ-13").runs[0].bold = True
    d.add_paragraph("The software shall dim the lamp. The software shall then confirm it.")
    d.add_paragraph("The software shall beep twice. [REQ-77]")
    d.add_paragraph("Requirement 14: The software shall chirp.")
    d.add_paragraph("The software shall log every fault.", style="List Bullet")
    d.add_paragraph("The software shall time-stamp every fault.", style="List Bullet")
    d.add_heading("3.2.1 Brake hold", 2)
    d.add_paragraph("The software shall hold the brake on a slope.")
    d.add_heading("3.3 Tables", 2)
    t = d.add_table(rows=3, cols=3)
    for r, row in enumerate([("Identifier", "Shall Statement", "Verif."),
                             ("R-1", "The software shall start in 2 s.", "Test"),
                             ("R-2", "The software must stop in 1 s.", "Analysis")]):
        for c, value in enumerate(row):
            t.cell(r, c).text = value
    d.add_paragraph("")
    t = d.add_table(rows=3, cols=2)
    for r, row in enumerate([("ID", "BRK-9"), ("Requirement", "The software shall latch the fault."), ("Verification", "Inspection")]):
        for c, value in enumerate(row):
            t.cell(r, c).text = value
    d.add_paragraph("In normal operation the software shall poll the sensor at 100 Hz. The driver should be seated.")
    d.save(path)


if __name__ == "__main__":
    # the same document in every format ESAM reads through a converter or as text
    with tempfile.TemporaryDirectory() as tmp:
        docx = Path(tmp) / "requirements_loose.docx"
        build(docx)
        for to in ("doc:MS Word 97", "rtf:Rich Text Format", "odt", "pdf", "txt:Text"):
            subprocess.run(["soffice", "--headless", "--convert-to", to, "--outdir", str(HERE), str(docx)], check=True, timeout=120)
        (HERE / "requirements_loose.docx").write_bytes(docx.read_bytes())
    print("wrote", sorted(p.name for p in HERE.glob("requirements_loose.*")))
