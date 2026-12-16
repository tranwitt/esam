"""
Document readers: every supported file becomes markdown.

The rest of ESAM works on markdown. This module is the one place that knows
about file formats:

    .md .markdown           read as they are
    .txt                    read as it is; when it has numbered headings ("3. Requirements") or opens with the
                            document's id, those are marked as markdown headings (plain_structure)
    .docx .docm             built-in reader (word_docx.py)
    .doc                    LibreOffice when installed, else the built-in reader
                            (word_doc.py); ESAM_DOC_CONVERTER = auto | libreoffice | builtin
    .rtf                    LibreOffice when installed, else text only
    .odt                    LibreOffice (needed)
    .pdf                    its text, by pdftotext (poppler) or the pypdf package, whichever is there; no
                            pictures, no table layout, nothing from a scanned page
    .png .jpg .jpeg .gif .webp .bmp .tif .tiff .svg
                            a picture is a document of one figure

Pictures inside a Word or markdown document become figure blocks in the text
(esamkit/diagrams.py), so a diagram's content can be searched.

The file's first bytes decide how it is read, not its name.

    from esamkit.readers import convert, read_document
    result = convert(path)            # text, how it was read, every picture
    text = read_document(path)        # just the text; pictures not described

    python -m esamkit.readers path/to/file.doc      # print the markdown and the report
"""

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import diagrams as _diagrams, office, proc
from .config import Settings, settings as default_settings
from .docmodel import Picture, to_markdown

TEXT = (".md", ".markdown", ".txt")
WORD = (".docx", ".docm", ".doc", ".rtf", ".odt")
PDF = (".pdf",)
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg")
SUPPORTED = TEXT + WORD + PDF + PICTURES

_MD_IMAGE = re.compile(r"!\[(?P<alt>[^\]]*)\]\(\s*<?(?P<src>[^)\s>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
_ZIP, _OLE, _RTF, _PDF = b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"{\\rtf", b"%PDF"


class UnsupportedDocument(ValueError):
    pass


@dataclass
class Converted:
    text: str                               # markdown
    source_format: str                      # markdown | text | docx | doc | rtf | picture
    converter: str                          # how it was read, in words
    figures: list[dict] = field(default_factory=list)  # one record per picture
    notes: list[str] = field(default_factory=list)        # what was lost or assumed
    changed: bool = True                    # False: `text` is exactly the file's own text
    pictures: list = field(default_factory=list, repr=False)  # the Picture objects, in order

    def report(self) -> dict:
        """What the intake review shows the SE about the conversion."""
        return {"source_format": self.source_format, "converter": self.converter, "notes": self.notes,
                "pictures": [{k: v for k, v in f.items() if k != "bytes"} for f in self.figures]}


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED


def document_files(folder: Path) -> list[Path]:
    """The documents directly in a folder (not its subfolders, not hidden or
    lock files such as Word's ~$name.docx), sorted by name."""
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and is_supported(p) and not p.name.startswith((".", "~$")))


def kind_of(path: Path, head: bytes) -> str:
    """docx | doc | rtf | odt | pdf | picture | text, from the content first."""
    ext = path.suffix.lower()
    if head.startswith(_PDF):
        return "pdf"
    if ext in PDF:
        raise UnsupportedDocument(f"{path.name} has a PDF extension but is not a PDF file.")
    if head.startswith(_ZIP) and ext == ".odt":
        return "odt"
    if head.startswith(_OLE):
        return "doc"
    if head.startswith(_RTF):
        return "rtf"
    if head.startswith(_ZIP) and ext in WORD:
        return "docx"
    if ext in PICTURES:
        return "picture"
    if ext in TEXT:
        return "text"
    if ext in WORD:
        looks = "an HTML page" if head.lstrip()[:1] == b"<" else "not a Word file"
        raise UnsupportedDocument(f"{path.name} has a Word extension but is {looks}. Open it in Word or "
                                  "LibreOffice and save it as .docx.")
    raise UnsupportedDocument(f"{path.name}: unsupported document type {ext or '(none)'}. "
                              f"Supported: {', '.join(SUPPORTED)}")


class _Figures:
    """Numbers the pictures of one document and collects their records."""

    def __init__(self, s: Settings, describe: bool):
        self.s, self.mode, self.records, self.pictures = s, (None if describe else "off"), [], []

    def read_ahead(self, blocks: list) -> None:
        """Read the pictures of the blocks several at a time, before the text is written."""
        from .docmodel import Para, Table
        pictures = [p for b in blocks if isinstance(b, (Para, Table)) for p in b.pictures]
        _diagrams.read_ahead(pictures, self.s, self.mode)

    def __call__(self, pic: Picture, n: int) -> str:
        text, info = _diagrams.figure_block(pic, n, self.s, self.mode)
        self.records.append(info)
        self.pictures.append(pic)
        return text


def _table_rows(blocks: list) -> int:
    from .docmodel import Table
    return sum(len(b.rows) for b in blocks if isinstance(b, Table))


def _word(data: bytes, kind: str, s: Settings, figures: _Figures) -> tuple[str, str, list[str]]:
    from .word_doc import DocError, parse_doc
    from .word_docx import DocxError, parse_docx

    notes: list[str] = []
    if kind == "odt":
        try:
            blocks, more = parse_docx(office.convert(data, ".odt", "docx", s))
        except (RuntimeError, DocxError) as e:
            raise UnsupportedDocument(f"an .odt file is read through LibreOffice, and that did not work: {e}. "
                                      "Save it as .docx.") from None
        return to_markdown(blocks, figures), "LibreOffice (.odt to .docx), then the built-in .docx reader", notes + more
    try:
        if kind == "docx":
            blocks, more = parse_docx(data)
            how = "built-in .docx reader"
        elif kind == "doc":
            if s.doc_converter == "libreoffice" and office.stalled():
                raise UnsupportedDocument(f"ESAM_DOC_CONVERTER=libreoffice, but LibreOffice is no longer used in this run: "
                                          f"{office.stalled()}")
            if s.doc_converter == "libreoffice" and office.soffice(s) is None:
                raise UnsupportedDocument("ESAM_DOC_CONVERTER=libreoffice but LibreOffice (soffice) is not installed; "
                                          "set ESAM_SOFFICE to its path, or use ESAM_DOC_CONVERTER=auto")
            blocks = None
            if office.stalled():
                notes.append(f"LibreOffice was not used: {office.stalled()}")
            if office.soffice(s) is not None:
                try:
                    blocks, more = parse_docx(office.convert(data, ".doc", "docx", s))
                    how = "LibreOffice (.doc to .docx), then the built-in .docx reader"
                except (RuntimeError, DocxError) as e:
                    if s.doc_converter == "libreoffice":
                        raise UnsupportedDocument(f"LibreOffice could not convert the .doc: {e}") from None
                    notes.append(f"LibreOffice could not convert it ({e}); the built-in .doc reader was used")
            if blocks is not None:
                # LibreOffice can drop a table (its rows become one line of text). The built-in reader takes
                # tables straight from the file, so compare: fewer rows after LibreOffice means some were lost.
                proc.say("checking the conversion against the built-in .doc reader")
                try:
                    own_blocks, own_more = parse_doc(data)
                except DocError:
                    own_blocks = None
                have, want = _table_rows(blocks), _table_rows(own_blocks or [])
                if have < want:
                    lost = f"LibreOffice's conversion lost table rows ({have} of the {want} in the file)"
                    if s.doc_converter == "libreoffice":
                        notes.append(f"{lost}: check every table against the original, or use ESAM_DOC_CONVERTER=auto")
                    else:
                        notes.append(f"{lost}; the built-in .doc reader was used instead")
                        blocks, more, how = own_blocks, own_more, "built-in .doc reader"
            if blocks is None:
                proc.say("reading with the built-in .doc reader")
                blocks, more = parse_doc(data)
                how = "built-in .doc reader"
        else:                                                   # rtf
            if office.soffice(s) is not None:
                try:
                    blocks, more = parse_docx(office.convert(data, ".rtf", "docx", s))
                    return to_markdown(blocks, figures), "LibreOffice (.rtf to .docx), then the built-in .docx reader", more
                except (RuntimeError, DocxError) as e:
                    notes.append(f"LibreOffice could not convert it ({e})")
            # Text only, so read it as a .txt is: its title (the line with the document's id) and numbered
            # headings marked, or the header is not found and the document has no id.
            text, marked = _rtf_structure(rtf_text(data))
            return text, "built-in RTF text reader" + ("; its title and numbered headings marked as headings" if marked
                                                        else ""), notes + [
                "RTF read as text only: pictures are not read, and a table keeps only the text of its cells (no "
                "merged cells or formatting). Install LibreOffice for a full conversion"]
    except (DocError, DocxError) as e:
        raise UnsupportedDocument(str(e)) from None
    figures.read_ahead(blocks)
    return to_markdown(blocks, figures), how, notes + more


def _markdown(text: str, base: Path, s: Settings, figures: _Figures) -> str:
    """Markdown with a figure block after each picture (`![alt](file.png)`).
    Only files inside the document's own folder are read."""
    root = base.resolve()
    out, n = [], 0
    for para in re.split(r"(\n\s*\n)", text):
        out.append(para)
        for m in _MD_IMAGE.finditer(para):
            src = m["src"]
            if re.match(r"^[a-z][a-z0-9+.-]*:", src, re.I) or src.startswith("//"):
                continue                                         # a URL or a data: link
            target = (root / src).resolve()
            if not target.is_relative_to(root) or not target.is_file() or target.suffix.lower() not in PICTURES:
                continue
            n += 1
            out.append("\n\n" + figures(Picture(src, target.read_bytes(), alt=m["alt"]), n))
    return "".join(out) if n else text


def convert(path: Path, s: Settings = default_settings, diagrams: bool = True, title: str | None = None) -> Converted:
    """Read any supported document as markdown.

    `diagrams=False` keeps each picture's name, caption and alt text but does
    not look at it (no model call, no OCR). `title` names a picture file that
    is a document by itself."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"no such document: {path}")
    data = path.read_bytes()
    kind = kind_of(path, data[:16])
    _diagrams.new_document()
    figures = _Figures(s, diagrams)
    if kind == "text":
        original = data.decode("utf-8-sig", "replace")
        if path.suffix.lower() == ".txt":
            text, marked = plain_structure(original)
            return Converted(text, "text", "read as it is" + ("; its title and numbered headings marked as headings" if marked else ""),
                             [], [], changed=text != original or original.encode() != data)
        text = _markdown(original, path.parent, s, figures)
        return Converted(text, "markdown", "read as it is", figures.records, [],
                         changed=text != original or original.encode() != data, pictures=figures.pictures)
    if kind == "pdf":
        raw, how = _pdf_text(data, s)
        if not raw.strip():
            raise UnsupportedDocument(f"{path.name}: no text could be read from this PDF. A scanned PDF holds pictures of "
                                      "pages, not text; export it from its source as .docx, or run it through OCR first.")
        text, _ = plain_structure(raw)
        notes = ["PDF: only the text was read. Pictures are not looked at, a table loses its layout, and page headers and "
                 "footers stay in the text. A .docx of the same document reads better."]
        if how.startswith("pypdf"):
            notes.append("pdftotext is not installed, so pypdf read it: table cells run together on a line. Install "
                         "poppler-utils for a cleaner reading.")
        return Converted(text, "pdf", how, [], notes)
    if kind == "picture":
        block = figures(Picture(path.name, data), 1)
        return Converted(f"# {title or path.stem}\n\n{block}\n", "picture", "a picture read as a one-figure document",
                         figures.records, [], pictures=figures.pictures)
    text, how, notes = _word(data, kind, s, figures)
    if not text.strip():
        raise UnsupportedDocument(f"{path.name}: no text could be read from this {kind} file")
    if skipped := sum(1 for f in figures.records if f.get("decorative")):
        notes = notes + [f"{skipped} of {len(figures.records)} pictures were not analysed: icons, lines or blank images "
                         "(ESAM_PICTURE_MIN_SIDE=0 analyses every picture)"]
    if over := sum(1 for f in figures.records if "ESAM_PICTURE_MODEL_LIMIT" in (f.get("note") or "")):
        notes = notes + [f"{over} pictures were read locally, not by the vision model: the document is over the limit of "
                         f"{s.picture_model_limit} pictures (ESAM_PICTURE_MODEL_LIMIT)"]
    return Converted(text, kind, how, figures.records, notes, pictures=figures.pictures)


def read_document(path: Path, s: Settings = default_settings, diagrams: bool = False) -> str:
    """The document's text as markdown. A plain .md file comes back exactly
    as `path.read_text()` would give it."""
    path = Path(path)
    if path.suffix.lower() in (".md", ".markdown") and not diagrams:
        text = path.read_text()
        if "![" not in text:
            return text
    return convert(path, s, diagrams).text


# ── Plain text and PDF ───────────────────────────────────────────────────────

_DOC_ID = re.compile(r"\b(?:ICD|SRS|SDD|SSDD|STD|STP|STR)-[A-Z0-9]+-\d{3}\b")
_NUMBERED = re.compile(r"^(?P<n>\d{1,2}(?:\.\d{1,3}){0,5})\.?\s+(?P<title>[A-Z][^.!?:;|]{1,70})$")
_HEADING_WORDS = re.compile(r"\b(shall|must|will|should|is|are)\b", re.I)
_DOTS = re.compile(r"^\s*[•·▪◦‣○]\s+")


def _rtf_structure(text: str) -> tuple[str, bool]:
    """RTF read as text: its tables (rows of ' | '-separated cells, from rtf_text) as markdown tables, the rest
    through plain_structure. A table is held aside while the rest is marked, which would split its rows."""
    held: list[str] = []
    out: list[str] = []
    rows: list[str] = []

    def table() -> None:
        if not rows:
            return
        cells = [[c.strip() for c in r.rstrip().rstrip("|").split(" | ")] for r in rows]
        n = max(map(len, cells))
        lines = ["| " + " | ".join(c + [""] * (n - len(c))) + " |" for c in cells]
        held.append("\n".join([lines[0], "|" + "---|" * n, *lines[1:]]))
        out.append(f"ESAM-RTF-TABLE-{len(held) - 1}")
        rows.clear()

    for line in text.split("\n"):
        if line.rstrip().endswith("|") and " | " in line:
            rows.append(line)
        else:
            table()
            out.append(line)
    table()
    marked_text, marked = plain_structure("\n".join(out))
    for i, t in enumerate(held):
        marked_text = marked_text.replace(f"ESAM-RTF-TABLE-{i}", "\n" + t + "\n", 1)
    return re.sub(r"\n{3,}", "\n\n", marked_text), marked or bool(held)


def plain_structure(text: str) -> tuple[str, bool]:
    """Plain text with the structure it shows marked as markdown, so the rest of ESAM sees a title and
    sections: (the text, whether anything was marked). A first line that carries the document's id becomes
    the title; a line that is a section number and a short title ("3. Requirements", "3.2.1 Brake hold")
    becomes a heading; a line per paragraph becomes paragraphs; "•" becomes a list item. Text that already
    has markdown headings, or shows none of this, comes back as it is."""
    text = text.replace("\f", "\n\n")
    lines = text.splitlines()
    if any(re.match(r"^#{1,6}\s+\S", ln) for ln in lines):
        return text, False
    filled = [k for k, ln in enumerate(lines) if ln.strip()]
    if not filled:
        return text, False
    heading = lambda ln: (m := _NUMBERED.match(ln.strip())) and len(m["title"].split()) <= 9 \
        and not _HEADING_WORDS.search(m["title"]) and m  # noqa: E731
    title = filled[0] if _DOC_ID.search(lines[filled[0]]) and len(lines[filled[0]]) <= 200 else None
    if title is None and not any(heading(lines[k]) for k in filled):
        return text, False
    # one line per paragraph (an export from a word processor), or paragraphs set apart by blank lines?
    per_line = (len(lines) - len(filled)) < 0.15 * len(filled)
    if title is not None:                                    # a title wrapped onto a second line
        more = next((k for k in (title + 1, title + 2) if k < len(lines) and lines[k].strip()), None)
        if more is not None and lines[more].lstrip()[:1].islower() and not lines[title].rstrip().endswith((".", ":")):
            lines[title:more + 1] = [lines[title].rstrip() + " " + lines[more].strip(), ""]
    # Where blank lines set paragraphs apart, a block may still hold several: a line that ends a sentence, or is
    # short and not carried on in lower case, ends its paragraph (text taken from a PDF comes like this).
    width = sorted(len(ln) for ln in lines if ln.strip())[int(0.9 * (len([ln for ln in lines if ln.strip()]) - 1))]
    ends = lambda ln, nxt: ln.rstrip().endswith((".", ";", ":", "!", "?", "]", ")")) \
        or (len(ln.strip()) < 0.6 * width and not nxt.lstrip()[:1].islower())  # noqa: E731
    carried = lambda ln, nxt: nxt.lstrip()[:1].islower() and not ln.rstrip().endswith((".", ";", ":", "!", "?"))  # noqa: E731
    out = []
    for k, ln in enumerate(lines):
        if k == title:
            out += [f"# {ln.strip()}", ""]
        elif m := heading(ln):
            out += ["", "#" * min(6, m["n"].count(".") + 2) + " " + ln.strip(), ""]
        elif ln.strip():
            out.append(_DOTS.sub("- ", ln) if _DOTS.match(ln) else ln)
            if not _DOTS.match(ln) and k + 1 < len(lines) and lines[k + 1].strip() and (ends(ln, lines[k + 1]) if not per_line
                                                                                           else not carried(ln, lines[k + 1])):
                out.append("")
        else:
            out.append("")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n") + "\n", True


def _pdf_text(data: bytes, s: Settings) -> tuple[str, str]:
    """A PDF's text and how it was read. pdftotext (poppler) when it is installed, else the pypdf package."""
    import shutil
    import tempfile
    if exe := shutil.which("pdftotext"):
        with tempfile.TemporaryDirectory(prefix="esam-pdf-") as tmp:
            src = Path(tmp) / "input.pdf"
            src.write_bytes(data)
            try:
                code, out, err = proc.run([exe, "-enc", "UTF-8", "-nopgbrk", str(src), "-"], s.soffice_timeout, "reading the PDF")
            except (proc.Timeout, OSError) as e:
                raise UnsupportedDocument(f"pdftotext could not read the PDF: {e}") from None
            if code == 0:
                return out.decode("utf-8", "replace"), "pdftotext (text only)"
            raise UnsupportedDocument(f"pdftotext could not read the PDF: {err.decode('utf-8', 'replace').strip()[:200]}")
    try:
        import io

        from pypdf import PdfReader
    except ImportError:
        raise UnsupportedDocument("reading a PDF needs pdftotext (the poppler-utils package) or the Python package pypdf; "
                                  "neither is installed. Or export the document as .docx.") from None
    try:
        return "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages), "pypdf (text only)"
    except Exception as e:
        raise UnsupportedDocument(f"pypdf could not read the PDF: {type(e).__name__}: {e}") from None


# ── RTF, text only ───────────────────────────────────────────────────────────

_RTF_TOKEN = re.compile(r"\\([a-z]{1,32})(-?\d{1,10})?[ ]?|\\'([0-9a-f]{2})|\\([^a-z])|([{}])|[\r\n]+|(.)", re.I | re.S)
_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer", "headerl", "headerr",
             "footerl", "footerr", "footnote", "themedata", "colorschememapping", "latentstyles", "datastore",
             "generator", "listtable", "listoverridetable", "rsidtbl", "xmlnstbl", "fldinst", "filetbl", "revtbl",
             "mmathPr", "pgdsctbl", "wgrffmtfilter", "nonshppict", "shpinst", "panose", "falt", "bkmkstart", "bkmkend"}
_RTF_CHARS = {"par": "\n", "sect": "\n", "page": "\n", "line": "\n", "row": "\n", "cell": " | ", "tab": " ",
              "emdash": "\u2014", "endash": "\u2013", "lquote": "\u2018", "rquote": "\u2019", "ldblquote": "\u201c",
              "rdblquote": "\u201d", "bullet": "\u2022", "emspace": " ", "enspace": " "}


def rtf_text(data: bytes) -> str:
    """The plain text of an RTF file: control words dropped, special
    characters and \\'hh / \\uN escapes decoded, tables as ' | ' separated lines."""
    src = data.decode("latin-1")
    out: list[str] = []
    stack: list[tuple[bool, int]] = []
    skip, uc, pending = False, 1, 0          # in a skipped group; \ucN; bytes to drop after a \u
    for m in _RTF_TOKEN.finditer(src):
        word, arg, hexchar, symbol, brace, char = m.groups()
        if brace == "{":
            stack.append((skip, uc))
        elif brace == "}":
            if stack:
                skip, uc = stack.pop()
        elif symbol:
            if symbol == "*":
                skip = True                  # {\*\destination ...}: optional, ignore it
            elif not skip:
                if pending:
                    pending -= 1
                else:
                    out.append({"~": " ", "_": "-", "-": ""}.get(symbol, symbol if symbol in "\\{}" else ""))
        elif word:
            if word in _RTF_SKIP:
                skip = True
            elif skip:
                pass
            elif word == "uc":
                uc = int(arg or 1)
            elif word == "u" and arg:
                code = int(arg)
                out.append(chr(code + 65536 if code < 0 else code))
                pending = uc
            elif word in _RTF_CHARS:
                out.append(_RTF_CHARS[word])
        elif hexchar:
            if pending:
                pending -= 1
            elif not skip:
                out.append(bytes([int(hexchar, 16)]).decode("cp1252", "replace"))
        elif char and not skip:
            if pending:
                pending -= 1
            else:
                out.append(char)
    text = "".join(out).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return "\n".join(" ".join(line.split()) for line in text.split("\n"))


def main() -> None:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Show a document as ESAM reads it (markdown), and how it was read.")
    ap.add_argument("file")
    ap.add_argument("--no-diagrams", action="store_true", help="do not describe pictures (no model call, no OCR)")
    args = ap.parse_args()
    try:
        res = convert(Path(args.file), diagrams=not args.no_diagrams)
    except (UnsupportedDocument, FileNotFoundError) as e:
        sys.exit(str(e))
    print(res.text)
    print("─" * 78, file=sys.stderr)
    print(json.dumps(res.report(), indent=1, ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main()
