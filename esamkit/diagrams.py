"""
Picture diagrams: from a picture to text that can be searched.

A block diagram, a state machine or a wiring sketch carries facts that are
nowhere in the text around it ("the brake ECU sends EBC1 to the cluster").
Search works on text, so every picture in an ingested document is turned
into a figure block:

    > **Picture 2** (`image2.png`). Caption: Figure 3 — CAN topology.
    > Diagram description (gpt-5.1): A block diagram with four ECUs on one bus ...

Where the words come from (ESAM_DIAGRAMS, or `documents.diagrams` in a profile):

  auto   a vision model describes the picture, if one is configured;
         otherwise the local sources below
  local  nothing leaves the machine: SVG text labels, OCR when `tesseract`
         is installed, and text typed inside Word shapes, SmartArt and charts
  off    only the picture's name, caption and alt text

The author's caption and alt text are always kept. A description says which
model wrote it, and the intake review lists every picture for the SE to check.

Descriptions are cached by picture content and model (work/cache/diagrams/).
"""

import hashlib
import io
import json
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from . import llm, office, proc
from .config import Settings, settings as default_settings
from .docmodel import Picture

PROMPT_VERSION = "1"
SYSTEM = ("You read engineering diagrams for a systems-engineering document archive. Your description is stored "
          "as text and searched later, so it must state what the picture shows and nothing else.")
PROMPT = (
    "Describe this picture from a design document so that an engineer can find it by searching.\n"
    "- Say what kind of picture it is (block diagram, state machine, sequence diagram, wiring or bus topology, "
    "flowchart, timing diagram, table, plot, photo, ...).\n"
    "- Name every labelled element exactly as written (component names, identifiers such as SUB-BRK-ECU or "
    "PGN 61441, signal and message names).\n"
    "- State every connection: from which element to which, in which direction, and its label "
    "(message, rate, voltage, protocol).\n"
    "- Copy numbers, units and identifiers verbatim. If something is unreadable, say so; do not guess.\n"
    "- Do not interpret, judge or add anything that is not in the picture.\n"
    "Answer in plain sentences in one paragraph: no headings, no lists, no markdown.")
SVG_PROMPT = PROMPT + "\n\nThe picture is given as SVG source:\n\n"

RASTER = {"image/png", "image/jpeg", "image/gif", "image/webp"}  # accepted by vision endpoints as they are
MAX_SIDE, MAX_BYTES, MAX_SVG_CHARS = 2048, 15 * 1024 * 1024, 120_000
_SNIFF = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"),
          (b"BM", "image/bmp"), (b"II*\x00", "image/tiff"), (b"MM\x00*", "image/tiff"))


def sniff(data: bytes, fallback: str = "") -> str:
    """The picture's type from its first bytes (a file extension can lie)."""
    for magic, mime in _SNIFF:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:2000].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head) or b"<svg" in head[:600]:
        return "image/svg+xml"
    if data[:4] == b"\x01\x00\x00\x00" and data[40:44] == b" EMF":
        return "image/x-emf"
    if data[:4] == b"\xd7\xcd\xc6\x9a":
        return "image/x-wmf"
    return fallback


def svg_text(data: bytes) -> list[str]:
    """The text an SVG shows: <text>/<tspan> labels, and its <title> and <desc>."""
    if b"<!ENTITY" in data[:8192]:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out: list[str] = []
    for el in root.iter():
        name = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
        if name in ("text", "title", "desc"):
            text = " ".join("".join(el.itertext()).split())
            if text and text not in out:
                out.append(text)
    return out


_ocr_memo: dict[str, str | None] = {}       # picture content -> its text, for this process


def ocr(data: bytes, mime: str, s: Settings | None = None) -> str | None:
    """Text read off a raster picture by tesseract; None if it is not
    installed or finds nothing. A picture is read once: the result is kept by
    its content, in memory and (with `s`) in the diagram cache folder."""
    exe = shutil.which("tesseract")
    if exe is None or mime not in (RASTER | {"image/bmp", "image/tiff"}):
        return None
    key = hashlib.sha256(data).hexdigest()[:40]
    if key in _ocr_memo:
        return _ocr_memo[key]
    cache = (s.diagram_cache_dir / f"ocr_{key}.json") if s is not None else None
    if cache is not None and cache.exists():
        try:
            _ocr_memo[key] = json.loads(cache.read_text())["text"]
            return _ocr_memo[key]
        except (ValueError, OSError, KeyError):
            pass
    words = _ocr_memo[key] = _ocr(exe, data, mime)
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"text": words}))
        except OSError:
            pass
    return words


def _ocr(exe: str, data: bytes, mime: str) -> str | None:
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
           "image/bmp": ".bmp", "image/tiff": ".tif"}[mime]
    with tempfile.TemporaryDirectory(prefix="esam-ocr-") as tmp:
        src = Path(tmp) / f"picture{ext}"
        src.write_bytes(data)
        try:
            _, stdout, _ = proc.run([exe, str(src), "stdout", "--psm", "11"], 90, "reading the text in a picture (OCR)")
        except (proc.Timeout, OSError):
            return None
    words = " ".join(stdout.decode("utf-8", "replace").split())
    return words if len(re.sub(r"[^A-Za-z0-9]", "", words)) >= 3 else None


def size_of(data: bytes, mime: str) -> tuple[int, int] | None:
    """(width, height) in pixels from the picture's header, or None for a type that has none (SVG, EMF)."""
    import struct
    try:
        if mime == "image/png":
            return struct.unpack(">II", data[16:24])
        if mime == "image/gif":
            return struct.unpack("<HH", data[6:10])
        if mime == "image/bmp":
            w, h = struct.unpack("<ii", data[18:26])
            return abs(w), abs(h)
        if mime == "image/jpeg":
            i = 2
            while i + 9 < len(data) and data[i] == 0xFF:
                marker, (length,) = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):       # a start-of-frame segment
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + length
    except struct.error:
        pass
    return None


def decorative(data: bytes, mime: str, s: Settings = default_settings) -> str:
    """Why a picture is not worth analysing ('' when it is): too small to hold
    a diagram, a thin line, or one flat colour. Such pictures (icons, bullets,
    rules, spacers) are most of the pictures of a large Word document, and
    each would otherwise cost a model call or an OCR run to learn nothing.
    ESAM_PICTURE_MIN_SIDE=0 switches this off."""
    if s.picture_min_side <= 0:
        return ""
    size = size_of(data, mime)
    if size is None or min(size) <= 0:
        return ""
    w, h = size
    if min(w, h) < s.picture_min_side:
        return f"too small to hold a diagram ({w}×{h} px)"
    if max(w, h) >= 20 * min(w, h):
        return f"a line or border ({w}×{h} px)"
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            grey = img.convert("L")
            grey.thumbnail((256, 256))
            low, high = grey.getextrema()
        if high - low <= 8:
            return f"a blank image, one flat colour ({w}×{h} px)"
    except Exception:           # no Pillow, or a picture it cannot open: analyse it
        pass
    return ""


def _for_vision(data: bytes, mime: str, s: Settings) -> tuple[bytes, str] | None:
    """The picture in a form a vision endpoint accepts (PNG/JPEG/GIF/WebP, not
    huge), or None if it cannot be made so on this machine."""
    if mime in ("image/x-emf", "image/x-wmf"):
        try:
            data, mime = office.convert(data, ".emf" if mime.endswith("emf") else ".wmf", "png", s), "image/png"
        except RuntimeError:
            return None
    try:
        from PIL import Image
    except ImportError:
        return (data, mime) if mime in RASTER and len(data) <= MAX_BYTES else None
    try:
        with Image.open(io.BytesIO(data)) as img:
            if mime in RASTER and max(img.size) <= MAX_SIDE and len(data) <= MAX_BYTES:
                return data, mime
            img = img.convert("RGBA" if "A" in img.getbands() or img.mode == "P" else "RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return buf.getvalue(), "image/png"
    except Exception:
        return (data, mime) if mime in RASTER and len(data) <= MAX_BYTES else None


def _one_line(text: str) -> str:
    """Text as one plain paragraph, so it cannot start a heading, list item or
    table inside a document. Identifiers are left as they are."""
    lines = [re.sub(r"^\s*(?:[#>]+|[-*+]|\d+[.)])\s+", "", ln) for ln in text.splitlines()]
    text = " ".join(lines).replace("**", "").replace("`", "").replace("|", "/")
    return " ".join(text.split())


def _cache_file(data: bytes, model: str, s: Settings) -> Path:
    key = hashlib.sha256(data + b"\0" + model.encode() + b"\0" + PROMPT_VERSION.encode()).hexdigest()[:40]
    return s.diagram_cache_dir / f"{key}.json"


# What the model said about each picture read ahead (read_ahead): the picture is not asked about again when
# the text is written, and neither is one the model failed on. Emptied for each document.
_asked: dict[str, dict] = {}
_read_ahead = [False]                        # were this document's pictures read ahead?


def new_document() -> None:
    """Forget the answers remembered for the previous document (the disk cache keeps the good ones)."""
    _asked.clear()
    _read_ahead[0] = False


def describe(data: bytes, mime: str, s: Settings = default_settings, quiet: bool = False) -> dict:
    """Ask the vision model. Returns {description, model, cached} or {error}.
    Never raises: the picture is ingested with whatever else is known."""
    routes = llm.vision_routes(s)
    if not routes:
        return {"error": "no vision model is configured"}
    model = routes[0].model
    cache = _cache_file(data, model, s)
    if cache.name in _asked:
        return _asked[cache.name]
    if cache.exists():
        try:
            return {**json.loads(cache.read_text()), "cached": True}
        except (ValueError, OSError):
            pass
    got = _describe(data, mime, s, routes, model, cache, quiet)
    if quiet:                                   # read ahead: keep the answer for when the text is written
        _asked[cache.name] = got
    return got


def _describe(data: bytes, mime: str, s: Settings, routes: list, model: str, cache: Path, quiet: bool) -> dict:
    if not quiet:
        proc.say(f"asking the vision model {model} to describe a picture (up to {s.llm_timeout:.0f} s per endpoint)")
    try:
        if mime == "image/svg+xml":
            source = data.decode("utf-8", "replace")
            if len(source) > MAX_SVG_CHARS:
                return {"error": f"the SVG is larger than {MAX_SVG_CHARS} characters"}
            text = llm.complete(SYSTEM, SVG_PROMPT + source, routes=routes, s=s)
        else:
            ready = _for_vision(data, mime, s)
            if ready is None:
                return {"error": f"a {mime or 'picture of unknown type'} cannot be sent to the model from this machine"}
            text = llm.complete(SYSTEM, PROMPT, images=[(ready[1], ready[0])], routes=routes, s=s)
    except Exception as e:
        return {"error": f"the vision model did not answer ({type(e).__name__}: {str(e)[:200]})"}
    out = {"description": _one_line(text), "model": model,
           "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out, indent=1))
    except OSError:
        pass
    return {**out, "cached": False}


def read_ahead(pictures: list[Picture], s: Settings = default_settings, mode: str | None = None) -> dict:
    """Read the pictures of a document before its text is written, several at a
    time (ESAM_PICTURE_WORKERS, default 4), and each different picture once.
    figure_block then finds every result in the cache.

    The slow part of a picture is waiting: for the vision model, or for the OCR
    program. Waiting for several at once costs nothing, so a document with a
    hundred pictures takes about a quarter of the time.

    Pictures that cannot hold a diagram (see decorative) are left out, and with
    ESAM_PICTURE_MODEL_LIMIT only the largest go to the model. Returns
    {"pictures", "different", "decorative", "workers", "to_model", "seconds"}."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    mode = (mode or s.diagrams or "auto").lower()
    todo: dict[str, Picture] = {}
    skipped = 0
    for pic in pictures:
        if pic.data and mode != "off":
            if decorative(pic.data, sniff(pic.data, pic.mime), s):
                skipped += 1
            else:
                todo.setdefault(hashlib.sha256(pic.data).hexdigest(), pic)
    workers = max(1, min(int(s.picture_workers), len(todo) or 1))
    out = {"pictures": len(pictures), "different": len(todo), "decorative": skipped, "workers": workers,
           "to_model": 0, "seconds": 0.0}
    routes = llm.vision_routes(s) if mode == "auto" else []
    use_model = bool(routes)
    if skipped:
        proc.say(f"{skipped} of {len(pictures)} pictures are icons, lines or blank images and are not analysed")
    if use_model:
        # The largest pictures go to the model when there is a limit; the others are read locally.
        limit = s.picture_model_limit if s.picture_model_limit > 0 else len(todo)
        area = lambda p: (lambda z: z[0] * z[1] if z else 1 << 40)(size_of(p.data, sniff(p.data, p.mime)))  # noqa: E731
        ranked = sorted(todo.values(), key=area, reverse=True)
        out["to_model"] = min(limit, len(ranked))
        for pic in ranked[limit:]:
            _asked[_cache_file(pic.data, routes[0].model, s).name] = {
                "error": f"not sent to the model: over the limit of {limit} pictures per document (ESAM_PICTURE_MODEL_LIMIT)"}
        if len(ranked) > limit:
            proc.say(f"{limit} of {len(ranked)} pictures go to the vision model (the largest); the others are read locally")
    if len(todo) < 2 or workers < 2:
        return out
    proc.say(f"reading {len(todo)} different pictures ({len(pictures)} in the document), {workers} at a time"
             + (f", with the vision model {routes[0].model}" if use_model else ", locally"))
    done, started = [0], time.monotonic()

    def read(pic: Picture) -> None:
        mime = sniff(pic.data, pic.mime)
        got = describe(pic.data, mime, s, quiet=True) if use_model else None
        if not (got and got.get("description")) and mime != "image/svg+xml":
            ocr(pic.data, mime, s)
        done[0] += 1
        if done[0] % (10 if len(todo) <= 200 else 50) == 0 or done[0] == len(todo):
            proc.say(f"{done[0]} of {len(todo)} pictures read ({time.monotonic() - started:.0f} s)")

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="esam-picture") as pool:
        list(pool.map(read, todo.values()))
    _read_ahead[0] = True
    out["seconds"] = round(time.monotonic() - started, 1)
    return out


def figure_block(pic: Picture, n: int, s: Settings = default_settings, mode: str | None = None) -> tuple[str, dict]:
    """(the markdown block that stands for the picture, a record of how it was read)."""
    mode = (mode or s.diagrams or "auto").lower()
    mime = sniff(pic.data, pic.mime) if pic.data else ""
    head = f"> **Picture {n}** (`{pic.name}`)."
    if pic.caption:
        head += f" Caption: {_one_line(pic.caption)}."
    if pic.alt and pic.alt.strip() != pic.caption.strip():
        head += f" Alt text: {_one_line(pic.alt)}."
    lines = [head]
    info = {"n": n, "name": pic.name, "type": mime or ("word drawing" if pic.labels else ""), "caption": pic.caption,
            "bytes": len(pic.data), "read_by": [], "note": ""}
    labels = list(pic.labels)
    if labels:
        info["read_by"].append("text in the drawing")
    why_not = decorative(pic.data, mime, s) if pic.data and mode != "off" and not labels else ""
    if why_not:
        lines.append(f"> Not analysed: {why_not}.")
        info.update(note=why_not, decorative=True)
    elif pic.data and mode != "off":
        if not _read_ahead[0]:                  # read ahead: its progress was already reported
            proc.say(f"picture {n} ({pic.name}, {len(pic.data) // 1024 or 1} KB)")
        got = describe(pic.data, mime, s) if mode == "auto" and llm.vision_routes(s) else None
        if got and got.get("description"):
            lines.append(f"> Diagram description ({got['model']}): {got['description']}")
            info["read_by"].append(f"vision model {got['model']}" + (" (cached)" if got.get("cached") else ""))
            info["description"] = got["description"]
        else:
            if got:
                info["note"] = got["error"]
            if mime == "image/svg+xml":
                found = svg_text(pic.data)
                if found:
                    labels += [x for x in found if x not in labels]
                    info["read_by"].append("SVG text")
            else:
                words = ocr(pic.data, mime, s)
                if words:
                    lines.append(f"> Text in the picture (OCR): {_one_line(words)}")
                    info["read_by"].append("OCR (tesseract)")
    if labels and mode != "off" or pic.labels:
        lines.append("> Text in the picture: " + "; ".join(_one_line(x) for x in labels[:150]).rstrip(".") + ".")
    if pic.data and mode != "off" and not info["read_by"] and not why_not:
        why = info["note"] or ("no vision model is configured and no text could be read locally"
                               if mode == "auto" else "no text could be read locally")
        lines.append(f"> Not described: {why}.")
        info["note"] = why
    info["chars"] = sum(len(x) for x in lines[1:])
    return "\n".join(lines), info
