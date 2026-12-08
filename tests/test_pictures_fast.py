"""A document with many pictures is read several pictures at a time, and each
different picture once (esamkit.diagrams.read_ahead). The vision model is the
fake endpoint of tests/conftest.py, made slow on purpose."""

import io
import time
from dataclasses import replace

import pytest

import wordfiles as wf
from conftest import chat_answer
from esamkit import diagrams, llm, proc
from esamkit.config import settings
from esamkit.readers import convert

DELAY = 0.25                # seconds the stand-in model takes per picture
DIFFERENT, REPEATS = 12, 6  # 12 different pictures, and one of them 6 more times (a logo on every page)


@pytest.fixture(autouse=True)
def fresh():
    llm._CHAINS.clear()
    diagrams._ocr_memo.clear()


@pytest.fixture()
def big_doc(tmp_path):
    """A .docx with 18 pictures: 12 different ones, then the first one again six times."""
    media = {f"image{i}.png": wf.png(8 + i, 8) for i in range(1, DIFFERENT + 1)}
    order = list(range(1, DIFFERENT + 1)) + [1] * REPEATS
    rels = [f"rId{i}" for i in order]
    body = wf.p("SRS-BIG-001 — A document with many pictures", style="Title") + "".join(
        wf.p(f"Section {n}", style="Heading1") + wf.p(extra=wf.picture(rid)) for n, rid in enumerate(rels, 1))
    path = tmp_path / "SRS-BIG-001.docx"
    path.write_bytes(wf.make_docx(body, media))
    return path


def slow_model(endpoint, fail=False):
    def answer(body):
        time.sleep(DELAY)
        if fail:
            return 500, {"error": {"message": "overloaded"}}
        return 200, chat_answer("A block diagram with one ECU.")
    endpoint.handlers["/chat/completions"] = answer


def vision(tmp_path, url, workers):
    return replace(settings, diagrams="auto", vision_model="gpt-5.1", vision_base_url=url, vision_api_key="k", vision_api="chat",
                   vision_fallbacks=(), chat_fallbacks=(), diagram_cache_dir=tmp_path / f"cache{workers}", llm_timeout=5,
                   picture_workers=workers)


def test_pictures_are_read_several_at_a_time_and_each_different_one_once(tmp_path, endpoint, big_doc):
    slow_model(endpoint)
    said = []
    started = time.monotonic()
    with proc.reporting(said.append):
        fast = convert(big_doc, vision(tmp_path, endpoint.url, 4))
    took = time.monotonic() - started
    assert len(endpoint.calls) == DIFFERENT                                  # the repeated picture is asked about once
    assert took < DIFFERENT * DELAY * 0.75                                   # one by one would take 12 x 0.25 s
    assert len(fast.figures) == DIFFERENT + REPEATS and all(f["read_by"] == ["vision model gpt-5.1"] for f in fast.figures)
    assert said[0] == "reading 12 different pictures (18 in the document), 4 at a time, with the vision model gpt-5.1"
    assert "12 of 12 pictures read" in said[-1] and not any(x.startswith("picture ") for x in said)

    # one at a time gives the same text, in the same order, only slower
    endpoint.calls.clear()
    started = time.monotonic()
    slow = convert(big_doc, vision(tmp_path, endpoint.url, 1))
    assert time.monotonic() - started > DIFFERENT * DELAY * 0.9
    assert slow.text == fast.text and len(endpoint.calls) == DIFFERENT
    assert [f["name"] for f in slow.figures] == [f["name"] for f in fast.figures]

    # read again: every description comes from the cache, no call at all
    endpoint.calls.clear()
    started = time.monotonic()
    again = convert(big_doc, vision(tmp_path, endpoint.url, 4))
    assert again.text == fast.text and endpoint.calls == [] and time.monotonic() - started < 1.0
    assert all(f["read_by"] == ["vision model gpt-5.1 (cached)"] for f in again.figures)


def test_a_model_that_fails_is_asked_once_per_picture_not_twice(tmp_path, endpoint, big_doc):
    slow_model(endpoint, fail=True)
    got = convert(big_doc, vision(tmp_path, endpoint.url, 4))
    assert len(endpoint.calls) == DIFFERENT                                  # not again when the text is written
    assert len(got.figures) == DIFFERENT + REPEATS
    assert all("did not answer" in f["note"] for f in got.figures)           # each picture says why it has no description
    # the failure is not remembered for the next document: the model is asked again
    slow_model(endpoint)
    endpoint.calls.clear()
    assert all(f["read_by"] == ["vision model gpt-5.1"] for f in convert(big_doc, vision(tmp_path, endpoint.url, 4)).figures)
    assert len(endpoint.calls) == DIFFERENT


def test_text_in_pictures_is_read_once_per_picture_and_kept(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(diagrams.shutil, "which", lambda name: "/usr/bin/tesseract" if name == "tesseract" else None)
    monkeypatch.setattr(diagrams, "_ocr", lambda exe, data, mime: calls.append(len(data)) or "EBC1 100 ms")
    s = replace(settings, diagrams="local", vision_model="", diagram_cache_dir=tmp_path / "cache")
    pic = wf.png(20, 20)
    assert diagrams.ocr(pic, "image/png", s) == "EBC1 100 ms" and diagrams.ocr(pic, "image/png", s) == "EBC1 100 ms"
    assert len(calls) == 1                                                   # the second time from memory
    diagrams._ocr_memo.clear()                                               # as in a new process
    assert diagrams.ocr(pic, "image/png", s) == "EBC1 100 ms" and len(calls) == 1          # from the cache folder
    assert diagrams.ocr(wf.png(21, 21), "image/png", s) == "EBC1 100 ms" and len(calls) == 2


def test_few_pictures_or_one_worker_are_read_as_before(tmp_path):
    from esamkit.docmodel import Picture
    s = replace(settings, diagrams="local", vision_model="", diagram_cache_dir=tmp_path / "c", picture_workers=4)
    one = [Picture("a.png", wf.png(), "image/png")]
    assert diagrams.read_ahead(one, s)["workers"] == 1                       # nothing to gain: no pool
    many = [Picture(f"p{i}.png", wf.png(8 + i, 8), "image/png") for i in range(5)]
    assert diagrams.read_ahead(many, replace(s, picture_workers=1)) == {"pictures": 5, "different": 5, "workers": 1, "seconds": 0.0}
    assert diagrams.read_ahead(many, replace(s, diagrams="off"))["different"] == 0
