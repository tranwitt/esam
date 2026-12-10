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
    assert diagrams.read_ahead(many, replace(s, picture_workers=1)) == {
        "pictures": 5, "different": 5, "decorative": 0, "workers": 1, "to_model": 0, "seconds": 0.0}
    assert diagrams.read_ahead(many, replace(s, diagrams="off"))["different"] == 0


# ── very large documents: pictures that cannot hold a diagram, and a limit on model calls ──

def _png(w, h, draw=True):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), "white")
    if draw:
        ImageDraw.Draw(im).rectangle([w // 8, h // 8, w - w // 8, h - h // 8], outline="black", width=max(1, min(w, h) // 40))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_icons_lines_and_blank_images_are_recognised_from_the_picture_itself():
    pytest.importorskip("PIL")
    s = replace(settings, picture_min_side=32)
    assert diagrams.decorative(_png(600, 400), "image/png", s) == ""                       # a diagram
    assert diagrams.decorative(_png(24, 24), "image/png", s) == "too small to hold a diagram (24×24 px)"
    assert diagrams.decorative(_png(900, 40, draw=False), "image/png", s) == "a line or border (900×40 px)"
    assert diagrams.decorative(_png(600, 400, draw=False), "image/png", s) == "a blank image, one flat colour (600×400 px)"
    assert diagrams.decorative(_png(24, 24), "image/png", replace(s, picture_min_side=0)) == ""       # switched off
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><text>PDU</text></svg>'
    assert diagrams.decorative(svg, "image/svg+xml", s) == ""                               # no pixel size: analysed
    # sizes come from the header, for each raster type
    from PIL import Image
    for fmt, mime in (("PNG", "image/png"), ("JPEG", "image/jpeg"), ("GIF", "image/gif"), ("BMP", "image/bmp")):
        buf = io.BytesIO()
        Image.new("RGB", (123, 45), "white").save(buf, fmt)
        assert diagrams.size_of(buf.getvalue(), mime) == (123, 45), fmt
    assert diagrams.size_of(b"junk", "image/png") is None


def test_a_large_document_sends_only_real_pictures_to_the_model(tmp_path, endpoint):
    pytest.importorskip("PIL")
    slow_model(endpoint)
    media = {f"image{i}.png": _png(300 + i, 200) for i in range(1, 7)}                      # 6 diagrams
    media.update({f"image{i}.png": _png(16 + i, 16) for i in range(7, 37)})                # 30 icons
    media.update({f"image{i}.png": _png(800, 3 + i % 2, draw=False) for i in range(37, 43)})   # 6 rules
    body = wf.p("SRS-BIG-002 — Mostly decoration", style="Title") + "".join(
        wf.p(extra=wf.picture(f"rId{i}")) for i in range(1, 43))
    path = tmp_path / "SRS-BIG-002.docx"
    path.write_bytes(wf.make_docx(body, media))
    said = []
    with proc.reporting(said.append):
        got = convert(path, replace(vision(tmp_path, endpoint.url, 4), picture_min_side=32))
    assert len(endpoint.calls) == 6                                                         # not 42
    assert said[0] == "36 of 42 pictures are icons, lines or blank images and are not analysed"
    assert sum(1 for f in got.figures if f.get("decorative")) == 36
    assert "> Not analysed: too small to hold a diagram (23×16 px)." in got.text
    assert any(n.startswith("36 of 42 pictures were not analysed") for n in got.notes)
    # the approval request does not list them one by one
    from esamkit.intake import conversion_attention
    lines = conversion_attention({"from": path.name, **got.report()})
    assert len(lines) == 2 + 6 and not any("too small" in x for x in lines)


def test_a_limit_sends_the_largest_pictures_to_the_model_and_reads_the_rest_locally(tmp_path, endpoint):
    pytest.importorskip("PIL")
    slow_model(endpoint)
    media = {f"image{i}.png": _png(100 * i, 80 * i) for i in range(1, 9)}                   # 8 pictures, growing
    body = wf.p("SRS-BIG-003 — Eight figures", style="Title") + "".join(wf.p(extra=wf.picture(f"rId{i}")) for i in range(1, 9))
    path = tmp_path / "SRS-BIG-003.docx"
    path.write_bytes(wf.make_docx(body, media))
    said = []
    with proc.reporting(said.append):
        got = convert(path, replace(vision(tmp_path, endpoint.url, 4), picture_min_side=32, picture_model_limit=3))
    assert len(endpoint.calls) == 3
    by_model = [f["name"] for f in got.figures if f["read_by"] == ["vision model gpt-5.1"]]
    assert by_model == ["image6.png", "image7.png", "image8.png"]                           # the three largest
    assert "3 of 8 pictures go to the vision model (the largest); the others are read locally" in said
    assert any("5 pictures were read locally, not by the vision model" in n for n in got.notes)


def test_many_pictures_are_summarised_for_the_reviewer():
    from esamkit.intake import _ranges, conversion_attention
    assert _ranges([1, 2, 3, 7, 9, 10]) == "1-3, 7, 9-10" and _ranges([]) == "" and _ranges([5]) == "5"
    pictures = [{"n": n, "name": f"image{n}.png", "read_by": ["vision model gpt-5.1"] if n % 3 else [], "note": ""} for n in range(1, 31)]
    lines = conversion_attention({"from": "big.doc", "converter": "built-in .doc reader", "notes": [], "pictures": pictures})
    assert len(lines) == 3
    assert lines[1].startswith("20 pictures were described by a model (pictures 1-2, 4-5, 7-8,")
    assert lines[2].startswith("10 pictures were NOT described") and "3, 6, 9, 12" in lines[2]
