"""Reading a document never hangs on an outside program (esamkit/proc.py).

LibreOffice is started through a launcher; when it stalls, ending the launcher
alone leaves the real program running with the output pipes open. Here a
stand-in `soffice` does exactly that, and the readers must still come back in
time, with the built-in reader's text and a note saying what happened."""

import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from esamkit import office, proc
from esamkit.config import PROJECT_ROOT, settings
from esamkit.readers import UnsupportedDocument, convert

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in program is a shell script")
WORD = PROJECT_ROOT / "tests" / "fixtures" / "word"


@pytest.fixture()
def stalled_office(tmp_path):
    """A `soffice` that never finishes: it starts a child that keeps its output open, and waits."""
    marker = tmp_path / "child.pid"
    exe = tmp_path / "soffice"
    exe.write_text(f"#!/bin/sh\nsleep 300 &\necho $! > {marker}\nwait\n")
    exe.chmod(0o755)
    office._stalled.clear()
    yield replace(settings, soffice_path=str(exe), soffice_timeout=1.5, doc_converter="auto", diagrams="local", vision_model=""), marker
    office._stalled.clear()


def alive(pid: int) -> bool:
    """Is the process still running? (One that was ended but not yet collected by its parent does not count.)"""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def test_a_stalled_libreoffice_does_not_hang_the_review(stalled_office):
    s, marker = stalled_office
    said = []
    started = time.monotonic()
    with proc.reporting(said.append):
        got = convert(WORD / "STD-BRK-001.doc", s)
    assert time.monotonic() - started < 10                                  # the limit is 1.5 s, not for ever
    assert got.converter == "built-in .doc reader" and "TC-BRK-011" in got.text         # the document is still read
    assert any("did not finish within 2 s and was ended" in n and "built-in .doc reader was used" in n for n in got.notes)
    assert said[0] == "LibreOffice converting .doc to docx (limit 2 s)" and "reading with the built-in .doc reader" in said
    assert not alive(int(marker.read_text()))                               # nothing is left running behind it

    # the next file does not wait for LibreOffice again
    started = time.monotonic()
    again = convert(WORD / "SRS-PWR-001.doc", s)
    assert time.monotonic() - started < 1.0 and again.converter == "built-in .doc reader"
    assert any("LibreOffice was not used" in n and "ESAM_SOFFICE_TIMEOUT" in n for n in again.notes)


def test_told_to_use_libreoffice_only_it_fails_with_the_reason_instead_of_hanging(stalled_office):
    s, _ = stalled_office
    started = time.monotonic()
    with pytest.raises(UnsupportedDocument, match="did not finish within 2 s"):
        convert(WORD / "STD-BRK-001.doc", replace(s, doc_converter="libreoffice"))
    assert time.monotonic() - started < 10
    with pytest.raises(UnsupportedDocument, match="no longer used in this run"):
        convert(WORD / "STD-BRK-001.doc", replace(s, doc_converter="libreoffice"))


def test_run_returns_output_and_ends_a_program_that_overruns(tmp_path):
    code, out, err = proc.run([sys.executable, "-c", "import sys; print('hello'); print('oops', file=sys.stderr); sys.exit(3)"], 20)
    assert (code, out.strip(), err.strip()) == (3, b"hello", b"oops")
    started = time.monotonic()
    with pytest.raises(proc.Timeout, match="did not finish within 1 s"):
        proc.run(["sh", "-c", "sleep 300 & wait"], 1)
    assert time.monotonic() - started < 8
    with pytest.raises(OSError):
        proc.run([str(tmp_path / "no-such-program")], 5)


def test_a_program_waiting_for_input_gets_none(tmp_path):
    # a program that asks a question (a password, "recover this document?") reads end-of-file at once
    code, out, _ = proc.run([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"], 20)
    assert code == 0 and out.strip() == b"''"


def test_progress_is_silent_unless_someone_listens():
    proc.say("nobody hears this")
    heard = []
    with proc.reporting(heard.append):
        proc.say("step 1")
    proc.say("nor this")
    assert heard == ["step 1"]


@pytest.mark.skipif(not (shutil.which("soffice") or shutil.which("libreoffice")), reason="LibreOffice is not installed")
def test_the_real_libreoffice_still_converts():
    office._stalled.clear()
    got = convert(WORD / "STD-BRK-001.doc", replace(settings, doc_converter="auto", diagrams="local", vision_model=""))
    assert got.converter.startswith("LibreOffice") and "TC-BRK-011" in got.text
