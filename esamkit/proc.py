"""
Run an outside program (LibreOffice, tesseract) so that it can never hang ESAM.

subprocess.run with a timeout is not enough for a program that starts another
one: LibreOffice's `soffice` is a launcher, and when it is killed the real
program can live on holding the output pipes, which leaves the caller waiting
(on Windows, for ever). So here the program gets no terminal input, writes to
files instead of pipes, runs in its own process group, and on a timeout the
whole group is ended.

`say()` reports what a long step is doing, to whoever asked with `reporting()`
(the crew's commands print it); nobody asked = silence.
"""

import contextlib
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path

_listeners: list = []


def say(text: str) -> None:
    """Report progress of a step that can take long."""
    for fn in _listeners[-1:]:
        fn(text)


@contextlib.contextmanager
def reporting(fn):
    """While the block runs, `say()` calls `fn(text)`."""
    _listeners.append(fn)
    try:
        yield
    finally:
        _listeners.remove(fn)


class Timeout(RuntimeError):
    """The program did not finish in time and was ended."""


def _end(proc: subprocess.Popen) -> None:
    """End the program and everything it started."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=20, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def run(cmd: list[str], timeout: float, what: str = "") -> tuple[int, bytes, bytes]:
    """Run `cmd` for at most `timeout` seconds: (exit code, stdout, stderr).
    Raises Timeout when it does not finish (it is ended first), OSError when it
    cannot be started. With `what`, a step that runs long is reported every 15 s."""
    with tempfile.TemporaryDirectory(prefix="esam-run-") as tmp:
        out_path, err_path = Path(tmp) / "out", Path(tmp) / "err"
        with open(out_path, "wb") as out, open(err_path, "wb") as err:
            group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                     else {"start_new_session": True})
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, **group)
            started = told = time.monotonic()
            try:
                while proc.poll() is None:
                    now = time.monotonic()
                    if now - started > timeout:
                        raise Timeout(f"did not finish within {timeout:.0f} s")
                    if what and now - told >= 15:
                        say(f"{what}: still working after {now - started:.0f} s (limit {timeout:.0f} s)")
                        told = now
                    time.sleep(0.05)
            except BaseException:               # the timeout, or Ctrl-C: leave nothing running
                _end(proc)
                raise
        return proc.returncode, out_path.read_bytes(), err_path.read_bytes()
