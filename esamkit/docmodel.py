"""
What a Word document is reduced to before it becomes markdown.

The .docx reader (word_docx.py) and the .doc reader (word_doc.py) both
produce a list of blocks: paragraphs (with their role: title, heading, list
item, caption, plain text), tables and pictures. `to_markdown` writes them
in the markdown conventions the rest of ESAM reads (SE manual §9):

    # <ID> — <name>                          the document title
    | Document | Type | Revision | Subsystem |   the header table
    ## 1. Section                             numbered sections
    - **SW-SRS-BRK-011** The software shall ...  one requirement per list item
    ## TC-BRK-011 — title  /  Verifies: ...   test cases

so a Word document written the way the manual asks goes through the same
deterministic checks as a markdown one.
"""

import re
from dataclasses import dataclass, field

DOC_ID = r"[A-Z]+(?:-[A-Z0-9]+)+?-\d{3}"      # SRS-BRK-001, TC-BRK-011, and four-part requirement ids: SYS-SSDD-SUSP-040
_TITLE = re.compile(rf"^{DOC_ID}\s*[—–-]\s*\S")
# A paragraph that opens with a bold id is a requirement line, bulleted or not.
_LEADING_ID = re.compile(rf"^\*\*(?P<id>{DOC_ID})[:.]?\*\*[\s:.]*(?P<rest>\S.*)$", re.S)
_ATTRIBUTE = re.compile(r"^(Safety|Timing|Verification|Traces to|Basis):\s", re.I)
_CAPTION = re.compile(r"^(Figure|Fig\.|Diagram|Drawing)\s*\d", re.I)
_ORDERED = re.compile(r"^\d+[.)]$")


@dataclass
class Picture:
    name: str                       # file name inside the source, e.g. image1.png
    data: bytes = b""               # empty for a drawing made of Word shapes
    mime: str = ""
    alt: str = ""                   # the author's alt text
    caption: str = ""               # the caption paragraph next to it
    labels: list[str] = field(default_factory=list)   # text inside Word shapes / SmartArt / charts
    cell: tuple[int, int] | None = None               # (row, column) when the picture sits in a table cell
    box: tuple[int, int, int, int] | None = None      # where a drawn shape sits: left, top, right, bottom


def reading_order(items: list) -> list:
    """The values of [(box, value)] top row first and left to right within a
    row, a box being (left, top, right, bottom); values without a box keep
    their order, after the rest."""
    boxed = sorted((x for x in items if x[0]), key=lambda x: (x[0][1], x[0][0]))
    rows: list[list] = []
    for box, value in boxed:
        first = rows[-1][0][0] if rows else None
        if first and box[1] < first[1] + max(1, (first[3] - first[1]) // 2):
            rows[-1].append((box, value))
        else:
            rows.append([(box, value)])
    return [v for row in rows for _, v in sorted(row, key=lambda x: x[0][0])] + [v for b, v in items if not b]


def merge_drawings(pictures: list[Picture]) -> list[Picture]:
    """Shapes drawn next to each other in one paragraph are one diagram:
    neighbouring drawings that are only text become one, read in reading order."""
    out: list[Picture] = []
    run: list[Picture] = []

    def close():
        if len(run) > 1:
            labels = [x for p in reading_order([(p.box, p) for p in run]) for x in p.labels]
            run[0].labels, run[0].box = list(dict.fromkeys(labels)), None
            run[0].alt = run[0].alt or next((p.alt for p in run if p.alt), "")
        out.extend(run[:1])
        run.clear()

    for pic in pictures:
        if pic.data or not pic.labels:
            close()
            out.append(pic)
        else:
            run.append(pic)
    close()
    return out


@dataclass
class Para:
    runs: list[tuple[str, bool]] = field(default_factory=list)   # (text, bold)
    kind: str = "text"              # title | heading | list | caption | text
    level: int = 0                  # heading level 1..9; list depth 0..
    number: str = ""                # automatic number as Word shows it: "1.2", "a)"; "" for a bullet
    pictures: list[Picture] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(t for t, _ in self.runs).strip()


@dataclass
class Table:
    rows: list[list[str]] = field(default_factory=list)
    pictures: list[Picture] = field(default_factory=list)


def _inline(runs: list[tuple[str, bool]]) -> str:
    """Runs as markdown: adjacent runs merged, bold text wrapped in **."""
    merged: list[list] = []
    for text, bold in runs:
        if not text:
            continue
        if merged and merged[-1][1] == bold:
            merged[-1][0] += text
        else:
            merged.append([text, bold])
    out = []
    for text, bold in merged:
        core = text.strip()
        if bold and core:
            lead, trail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()):]
            out.append(f"{lead}**{core}**{trail}")
        else:
            out.append(text)
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()


def _plain(runs: list[tuple[str, bool]]) -> str:
    return re.sub(r"\s+", " ", "".join(t for t, _ in runs)).strip()


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().replace("|", "\\|")


# Pages before the body that a style can mark as Title or Heading but that never name the document.
FRONT_MATTER = re.compile(
    r"^(certificate|declaration|approval|approval page|acknowledge?ments?|dedication|abstract|preface|"
    r"foreword|summary|executive summary|(table of )?contents|list of (figures|tables|abbreviations|symbols)|"
    r"abbreviations|nomenclature|glossary)\W*$", re.I)
_SECTION_NUMBER = re.compile(r"^(\d{1,3}(?:\.\d{1,3})*)\.?\s+\S")     # "2.1 Participants", not "17917 NAME"
_CHAPTER = re.compile(r"^(chapter|part|appendix|appendices|annex)(\s+[\w.-]+)?\W*$", re.I)
BACK_MATTER = re.compile(r"^(references|bibliography|works cited|index)\W*$", re.I)
_BOILERPLATE = re.compile(r"\b(university|faculty|college|department|institute|school of|submitted|fulfil+ment|"
                          r"requirements? for|degree|supervis\w*|prepared by)\b", re.I)
_RUNNING_HEAD = re.compile(r"^running head\b", re.I)
LONGEST_HEADING = 25                     # words; more than that is body text in a heading style


def _all_bold(p: "Para") -> bool:
    return any(t.strip() for t, _ in p.runs) and all(bold for t, bold in p.runs if t.strip())


def _words(text: str) -> int:
    return len(text.split())


def _tidy_headings(blocks: list) -> list:
    """Repair the structure a .docx shows only by its look, not by its styles.

    - Body text in a Title or Heading style (over 25 words, or a sentence of
      over 12 words ending in a full stop, as in a report whose author used
      Heading 1 for indented text) is text again.
    - A cover-page word (CERTIFICATE, Acknowledgements, ...) in the Title style
      is a section, not the document's name.
    - A short paragraph that is all bold and opens with a section number
      ("2.1 Participants"), or a numbered list item like that, is a heading at
      the number's depth; "CHAPTER TWO" or "APPENDIX" in bold is a top-level
      heading, joined with a bold name on the next line ("METHOD"), and so is
      a bold "REFERENCES", "Acknowledgements" and the like.
    - With no title left, the cover page's title is the bold paragraph before
      the first heading that the document repeats most (the cover, the inner
      title page, the certificate), then the longest; affiliations,
      "submitted in partial fulfillment" and "Running head:" lines are not
      candidates. With no bold line, a plain one that is not a sentence (no
      full stop at the end) will do, as on an APA cover page.
    - A heading whose number has more parts than its style's level ("4.1" in
      Heading 1) takes the number's depth.
    """
    out: list = []
    skip = False
    cover_page = False                    # inside a front-matter page that used the Title style
    for i, b in enumerate(blocks):
        if skip:
            skip = False
            continue
        if not isinstance(b, Para) or not b.text:
            out.append(b)
            continue
        text = _plain(b.runs)
        if b.kind == "heading":
            cover_page = False
        if b.kind in ("title", "heading") and (_words(text) > LONGEST_HEADING or len(text) > 200
                                               or (text.endswith(".") and _words(text) > 12)):
            b.kind, b.level, b.number = "text", 0, ""
        elif b.kind == "title" and FRONT_MATTER.match(text):
            b.kind, b.level, cover_page = "heading", 1, True
        elif b.kind == "title" and cover_page:    # "The project entitled:" on a CERTIFICATE page
            b.kind = "text"
        elif b.kind == "heading" and (m := _SECTION_NUMBER.match(text)):
            b.level = max(b.level, m.group(1).count(".") + 1)    # "4.1 Conclusions" in Heading 1 sits under a chapter
        elif b.kind in ("text", "list") and _all_bold(b) and _words(text) <= 15 and not text.endswith("."):
            numbered = _SECTION_NUMBER.match(text)
            listed = b.kind == "list" and re.fullmatch(r"\d+(?:\.\d+)+\.?", b.number)
            if numbered or listed:              # "2.1 Participants", or a list item numbered 1.1
                b.kind, b.level = "heading", (numbered.group(1) if numbered else b.number.rstrip(".")).count(".") + 1
                if numbered:
                    b.number = ""
            elif FRONT_MATTER.match(text) or BACK_MATTER.match(text):    # "**REFERENCES**"
                b.kind, b.level, b.number = "heading", 1, ""
            elif _CHAPTER.match(text):
                b.kind, b.level, b.number = "heading", 1, ""
                nxt = blocks[i + 1] if i + 1 < len(blocks) else None
                if (isinstance(nxt, Para) and nxt.kind == "text" and _all_bold(nxt) and 0 < _words(nxt.text) <= 8
                        and not _SECTION_NUMBER.match(nxt.text) and not _CHAPTER.match(nxt.text)):
                    b.runs = [(f"{text}: {_plain(nxt.runs)}", True)]
                    skip = True
        out.append(b)

    paras = [b for b in out if isinstance(b, Para) and b.text]
    if any(p.kind == "title" for p in paras):
        return out
    first = next((k for k, p in enumerate(paras) if p.kind == "heading"), len(paras))
    if first < 3 or first == len(paras) or _TITLE.match(paras[0].text):
        return out                       # no cover page, no heading after it, or "<ID> — name" names it
    counts: dict[str, int] = {}
    for p in paras:
        counts[_plain(p.runs).lower()] = counts.get(_plain(p.runs).lower(), 0) + 1
    lines = [p for p in paras[:first]
             if p.kind == "text" and 4 <= _words(p.text) <= 40 and not _BOILERPLATE.search(p.text)
             and not _RUNNING_HEAD.match(p.text) and sum(c.isalpha() for c in p.text) > len(p.text) / 2]
    # Bold lines first; else (an APA cover page has a plain title) lines that are not a sentence.
    cover = [p for p in lines if _all_bold(p)] or [p for p in lines if not p.text.endswith(".")]
    if cover:
        best = max(cover, key=lambda p: (counts[_plain(p.runs).lower()], _words(p.text)))
        best.kind, best.number = "title", ""
    return out


def settle(blocks: list) -> list:
    """Decide what the reader could not know paragraph by paragraph: which
    paragraph is the document title, how heading levels map to markdown, and
    which caption belongs to which picture."""
    blocks = _tidy_headings(blocks)
    paras = [b for b in blocks if isinstance(b, Para) and b.text]
    has_title = any(p.kind == "title" for p in paras)
    top = [p for p in paras if p.kind == "heading" and p.level == 1]
    first = paras[0] if paras else None
    if not has_title and first is not None and _TITLE.match(first.text):
        # No Title style, but the first paragraph reads "<ID> — <name>".
        if not (first.kind == "heading" and first.level == 1 and len(top) == 1):
            first.kind, first.number, has_title = "title", "", True
    if has_title:
        seen = False
        for p in paras:
            if p.kind == "title":
                if seen:                      # a second Title paragraph: a subtitle, not another document
                    p.kind = "text"
                seen = True
            elif p.kind == "heading":
                p.level += 1                  # Title is '#', Heading 1 is '##'
    claimed: set[int] = set()            # a caption belongs to one picture
    for i, b in enumerate(blocks):
        pics = getattr(b, "pictures", None)
        if not pics or pics[-1].caption:
            continue
        for j in (i + 1, i - 1):
            if 0 <= j < len(blocks) and j not in claimed and isinstance(blocks[j], Para) and not blocks[j].pictures:
                near = blocks[j]
                if near.kind == "caption" or (near.kind == "text" and _CAPTION.match(near.text)):
                    pics[-1].caption = near.text
                    claimed.add(j)
                    break
    return blocks


def to_markdown(blocks: list, figure=None) -> str:
    """Markdown for the blocks. `figure(picture, n)` returns the text that
    stands for the n-th picture (see esamkit/diagrams.py); None leaves
    pictures out."""
    out: list[str] = []              # markdown blocks, joined by a blank line
    last = ""                        # what the previous block was: "req", "list" or ""
    n = 0

    def add_pictures(pictures):
        nonlocal n, last
        for pic in pictures:
            n += 1
            if figure is not None:
                text = figure(pic, n)
                if text:
                    out.append(text)
                    last = ""

    for b in settle(blocks):
        if isinstance(b, Table):
            cells = [list(row) for row in b.rows]
            if figure is not None:                      # say in the cell which picture stood there
                for k, pic in enumerate(b.pictures, 1):
                    if pic.cell and pic.cell[0] < len(cells) and pic.cell[1] < len(cells[pic.cell[0]]):
                        r, c = pic.cell
                        cells[r][c] = f"{cells[r][c]} (Picture {n + k}, below)".strip()
            rows = [[_cell(c) for c in row] for row in cells if any(c.strip() for c in row)]
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
                lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                out.append("\n".join(lines))
                last = ""
            add_pictures(b.pictures)
            continue
        text = _plain(b.runs) if b.kind in ("title", "heading") else _inline(b.runs)
        if not text:
            add_pictures(b.pictures)
            continue
        if b.kind == "title":
            out.append(f"# {text}")
            last = ""
        elif b.kind == "heading":
            number = f"{b.number} " if b.number and not text.startswith(b.number) else ""
            out.append(f"{'#' * min(max(b.level, 1), 6)} {number}{text}")
            last = ""
        else:
            lines = [ln.strip() for ln in "".join(t for t, _ in b.runs).split("\n")]
            multi = len([ln for ln in lines if ln]) > 1
            body = "\n".join(ln for ln in (_inline_lines(b.runs) if multi else [text]) if ln)
            m = _LEADING_ID.match(body)
            if b.kind == "list" or m:
                if m:
                    item, kind = f"- **{m['id']}** {m['rest'].strip()}", "req"
                elif b.number and _ORDERED.match(b.number):
                    item, kind = f"{b.number[:-1]}. {body}", "list"
                else:
                    item, kind = f"- {b.number + ' ' if b.number else ''}{body}", "list"
                item = item.replace("\n", "\n  ")            # continuation lines stay inside the item
                indent = "  " * b.level if kind == "list" else ""
                item = indent + item.replace("\n", "\n" + indent)
                if last == kind and out:
                    out[-1] += "\n" + item                   # a tight list, as in the markdown corpus
                else:
                    out.append(item)
                last = kind
            elif last == "req" and _ATTRIBUTE.match(body) and "\n" not in body:
                out[-1] += "\n  " + body                     # the attribute line under a requirement (§9.4)
            else:
                out.append(body)
                last = ""
        add_pictures(b.pictures)
    return "\n\n".join(out).strip() + "\n"


def _inline_lines(runs: list[tuple[str, bool]]) -> list[str]:
    """A paragraph with line breaks, one markdown line per Word line."""
    lines: list[list[tuple[str, bool]]] = [[]]
    for text, bold in runs:
        parts = text.split("\n")
        lines[-1].append((parts[0], bold))
        for part in parts[1:]:
            lines.append([(part, bold)])
    return [_inline(line) for line in lines]
