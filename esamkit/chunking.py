"""
Chunking: cutting documents into pieces small enough to search.

Why chunk? An embedding is one vector for its whole input. One vector for a
40-page ICD is about everything, so it is close to nothing in particular.
Models also cut off long input without saying so (BGE: 512 tokens, roughly
2,000 characters).

Why overlap? A sentence that straddles a cut would belong to neither chunk.
Repeating a little text on both sides keeps it whole in one of them.

This chunker breaks on paragraph, sentence or word boundaries, never
mid-word, and keeps the nearest heading with each chunk, so "Transmission
rate is 100 ms" still says which section it came from.
"""

import re

from .docmodel import FRONT_MATTER

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def _split_long(text: str, size: int) -> list[str]:
    """Split one oversized paragraph at sentence, then word, boundaries."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if len(current) + len(sentence) + 1 <= size:
            current = f"{current} {sentence}".strip()
            continue
        if current:
            pieces.append(current)
        # A single sentence longer than `size`: fall back to word boundaries.
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > 0 else size
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        current = sentence
    if current:
        pieces.append(current)
    return pieces


_TABLE_SEP = re.compile(r"^\|(\s*:?-{3,}:?\s*\|)+\s*$")
_CAPTION = re.compile(r"^\W{0,3}(table|tab\.)\s*[\w.\-]+", re.I)


def _is_table(para: str) -> bool:
    lines = para.splitlines()
    return len(lines) >= 2 and all(ln.lstrip().startswith("|") for ln in lines) and bool(_TABLE_SEP.match(lines[1].strip()))


def _cells(row: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", row.strip().strip("|"))]   # "a\|b" is one cell


def _split_table(table: str, size: int, caption: str) -> list[str]:
    """A table longer than `size`, cut between rows only.

    Each piece after the first starts again with the caption (marked
    "continued") and the header rows, so a lone row still says which table and
    column each number belongs to. Header rows are the markdown header, its
    separator and any sub-header rows under it. A single row longer than `size`
    is kept whole.
    """
    lines = table.splitlines()
    head = lines[:2]
    first = _cells(lines[0])[0] if _cells(lines[0]) else ""
    for row in lines[2:5]:
        c = _cells(row)
        if any(ch.isdigit() for ch in row) or (c and c[0] not in ("", first)):
            break
        head.append(row)
    body = lines[len(head):]
    again = (f"{caption} (continued)\n\n" if caption else "") + "\n".join(head)
    pieces, current = [], "\n".join(head)
    for row in body:
        if current != "\n".join(head) and current != again and len(current) + 1 + len(row) > size:
            pieces.append(current)
            current = again
        current += "\n" + row
    pieces.append(current)
    return pieces


def has_own_title(text: str) -> bool:
    """True when the markdown names its own document: its only '#' heading is
    also its first, as in "# SRS-BRK-001 — Brake ECU SRS" followed by '##' sections."""
    headings = [(len(m.group(1)), m.group(2).strip()) for line in text.splitlines() if (m := _HEADING.match(line))]
    levels = [level for level, _ in headings]
    # "# CERTIFICATE" or "# Abstract" names a page, not the document.
    return (bool(levels) and levels[0] == 1 and levels.count(1) == 1
            and not FRONT_MATTER.match(headings[0][1]))


def chunk_markdown(text: str, size: int = 600, overlap: int = 80, title: str | None = None) -> list[str]:
    """Return chunks of at most ~`size` characters, each prefixed with its
    section heading, with ~`overlap` characters repeated between neighbours."""
    # 1. Walk the document, remembering the current heading for each paragraph.
    #    A chunk's label is "document title › section", so a chunk from
    #    "2. Task set" still says which document it belongs to.
    #    `title` is the document's name from outside the text. It is used only
    #    when the text does not name itself (see has_own_title).
    blocks: list[tuple[str, str, str]] = []  # (heading, paragraph, kind: text | table | table+)
    supplied = title.strip() if title and not has_own_title(text) else ""
    title, heading = supplied, supplied
    top = ""                                  # the current '#' section, with a supplied title
    previous = ""                             # the paragraph before, for a table's caption
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        m = _HEADING.match(para.splitlines()[0])
        if m:
            name = m.group(2).strip()
            if supplied:
                if len(m.group(1)) == 1:      # "# Abstract" -> a top-level section
                    top = name
                    heading = f"{supplied} › {name}"
                else:                         # "## 2.1 ..." under it
                    heading = " › ".join(x for x in (supplied, top, name) if x)
            elif len(m.group(1)) == 1:        # "# Title" -> document title
                title = heading = name
            else:                             # "## Section" and deeper
                heading = f"{title} › {name}" if title else name
            rest = "\n".join(para.splitlines()[1:]).strip()
            if not rest:
                continue
            para = rest
        if _is_table(para):
            caption = previous if _CAPTION.match(previous) and len(previous) < 200 else ""
            if caption and blocks and blocks[-1][1] == caption and blocks[-1][0] == heading:
                blocks.pop()                  # the caption travels with its table, not alone before it
            pieces = _split_table(para, size, caption) if len(para) > size else [para]
            if caption:
                pieces[0] = f"{caption}\n\n{pieces[0]}"
            blocks += [(heading, piece, "table" if i == 0 else "table+") for i, piece in enumerate(pieces)]
        else:
            blocks += [(heading, piece, "text") for piece in (_split_long(para, size) if len(para) > size else [para])]
        previous = para

    # 2. Pack paragraphs into chunks. Start a new one when the section changes
    #    or the size limit would be passed. A continued table piece always
    #    starts its own chunk, and table rows are never part of an overlap.
    chunks: list[str] = []
    cur_heading, cur_body, cur_kind = None, "", "text"
    for h, para, kind in blocks:
        if cur_body and (kind == "table+" or h != cur_heading or len(cur_body) + len(para) + 2 > size):
            chunks.append(_render(cur_heading, cur_body))
            # Overlap: carry the tail of the previous chunk (whole words only)
            # into the next one — but only within the same section.
            tail = cur_body[-overlap:] if h == cur_heading and cur_kind == "text" and kind != "table+" else ""
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail
            cur_body = f"…{tail}\n\n{para}" if tail else para
        else:
            cur_body = f"{cur_body}\n\n{para}" if cur_body else para
        cur_heading, cur_kind = h, kind
    if cur_body:
        chunks.append(_render(cur_heading, cur_body))
    # 3. Nothing leaves here far over the size. A table row is kept whole up to a point, but a "row" can be a
    #    whole document laid out in one table cell, and an embedding model refuses a text beyond its limit.
    limit = max(4 * size, 2000)
    return [piece for chunk in chunks for piece in (_cut(chunk, size) if len(chunk) > limit else [chunk])]


def _cut(chunk: str, size: int) -> list[str]:
    """An oversized chunk as pieces of about `size`, each under the chunk's heading."""
    label, _, body = chunk.partition("\n") if chunk.startswith("[") else ("", "", chunk)
    label = label if len(label) <= 300 else label[:299] + "…]"
    return [f"{label}\n{piece}" if label else piece for piece in _split_long(" ".join(body.split()), size) if piece]


def _render(heading: str | None, body: str) -> str:
    return f"[{heading}]\n{body}" if heading else body
