"""
The standards library: real clause text ESAM can cite, look up and check.

    data/standards/library.yaml       catalogue: each standard's source, date,
                                       distribution, SHA-256 of the source PDF,
                                       and the tables encoded as data
    data/standards/<ID>.md            the clause text, one '## <clause> <title>'
                                       heading per clause

Only public US Government documents are held as text. A copyrighted
standard (ISO/IEC/IEEE 29148) is listed by name with the terms ESAM uses
from it, never its text.

A citation is '<standard> <clause>', e.g. 'MIL-STD-882E 4.4.2',
'MIL-STD-882E B.2.2.5a' (item a of B.2.2.5), 'MIL-STD-882E Table V',
'DI-IPSC-81433A 3.7'. `resolve` says whether a citation exists; it never
guesses a near miss.

    python -m esamkit.standards                       # the catalogue
    python -m esamkit.standards show "MIL-STD-882E 4.4.2"
    python -m esamkit.standards search "safety critical"
    python -m esamkit.standards extract-882e docs/MIL-STD-882E.pdf   # rebuild the .md from the PDF
    python -m esamkit.standards extract-did docs/DI-IPSC-81435.pdf   # the same for a MIL-STD-498 DID (1994 form)

The DIDs say what each document type must contain: SRS (DI-IPSC-81433A), SDD (-81435),
SSDD (-81432), IRS and IDD (-81434, -81436: what the programme calls an ICD), STP (-81438),
STD (-81439), STR (-81440). `for_document_type` names them; `outline_check` compares a
document's headings with the paragraphs its DID gives it (the inbox review reports that).
"""

import argparse
import hashlib
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import yaml

from .config import PROJECT_ROOT

LIBRARY_DIR = PROJECT_ROOT / "data" / "standards"
_CID = r"(?:[A-Z]\.)?\d+(?:\.(?:\d+|x|y))*"       # 3.7, B.2.2.5, I.10.1, 4.x.y.1 (x, y: "one per test, per case")
_HEADING = re.compile(rf"^## (?P<cid>{_CID}) (?P<title>.+)$")
_CITE = re.compile(rf"^(?P<std>[A-Z][A-Z0-9/-]*[A-Z0-9])\s+(?:(?P<table>Table\s+[A-Z0-9-]+)|(?P<cid>{_CID})(?P<item>[a-z])?)$")


class Library:
    def __init__(self, directory: Path = LIBRARY_DIR):
        self.dir = directory
        self.catalogue: dict = yaml.safe_load((directory / "library.yaml").read_text())
        self.standards: dict = self.catalogue["standards"]
        self._clauses: dict[str, dict[str, dict]] = {}

    def clauses(self, std: str) -> dict[str, dict]:
        """{clause id: {title, text}} for a standard held as text ({} if held by name only)."""
        if std not in self._clauses:
            f = self.standards.get(std, {}).get("text")
            out: dict[str, dict] = {}
            if f:
                cur = None
                for line in (self.dir / f).read_text().splitlines():
                    if m := _HEADING.match(line):
                        cur = out.setdefault(m["cid"], {"title": m["title"], "lines": []})
                    elif cur is not None and not line.startswith("```"):
                        cur["lines"].append(line)
                for c in out.values():
                    c["text"] = "\n".join(c.pop("lines")).strip()
            self._clauses[std] = out
        return self._clauses[std]

    def resolve(self, citation: str) -> dict:
        """{'ok': bool, 'standard', 'clause', 'title', 'text' | 'reason'} for one citation."""
        m = _CITE.match(citation.strip())
        if not m:
            return {"ok": False, "citation": citation, "reason": "not of the form '<standard> <clause>' or '<standard> Table <n>'"}
        std = m["std"]
        if std not in self.standards:
            return {"ok": False, "citation": citation, "reason": f"{std} is not in the standards library"}
        spec = self.standards[std]
        if not spec.get("text"):
            return {"ok": False, "citation": citation,
                    "reason": f"{std} is held by name only ({spec.get('holding', 'no text')}); cite it without a clause"}
        cl = self.clauses(std)
        if m["table"]:
            label = m["table"].upper().replace("  ", " ")
            hit = next((cid for cid, c in cl.items() if re.search(rf"\b{re.escape(label)}\.", c["text"])), None)
            if not hit:
                return {"ok": False, "citation": citation, "reason": f"{std} has no {m['table']}"}
            return {"ok": True, "citation": citation, "standard": std, "clause": hit, "title": m["table"],
                    "text": cl[hit]["text"]}
        cid = m["cid"]
        if cid not in cl:
            return {"ok": False, "citation": citation, "reason": f"{std} has no clause {cid} in the library"}
        if m["item"] and not re.search(rf"(^|\n)\s*{m['item']}\.\s+\S", cl[cid]["text"]):
            return {"ok": False, "citation": citation, "reason": f"{std} {cid} has no item {m['item']}."}
        return {"ok": True, "citation": citation, "standard": std, "clause": cid, "title": cl[cid]["title"],
                "text": cl[cid]["text"]}

    def search(self, term: str, limit: int = 8) -> list[dict]:
        """Clauses whose title or text contains every word of `term` (case-insensitive)."""
        words = [w for w in term.lower().split() if w]
        out = []
        for std in self.standards:
            for cid, c in self.clauses(std).items():
                hay = f"{c['title']} {c['text']}".lower()
                if words and all(w in hay for w in words):
                    score = sum(hay.count(w) for w in words) + 5 * sum(w in c["title"].lower() for w in words)
                    out.append({"citation": f"{std} {cid}", "title": c["title"], "score": score,
                                "excerpt": _excerpt(c["text"], words[0])})
        return sorted(out, key=lambda r: -r["score"])[:limit]

    # ── MIL-STD-882E 4.4 as data ──

    def swci(self, severity: str, control_category: int) -> str:
        """Table V: severity category × software control category → SwCI."""
        t = self.catalogue["tables"]["MIL-STD-882E Table V"]
        return t["matrix"][int(control_category)][t["severity_columns"].index(severity)]

    def level_of_rigor(self, swci: str) -> str:
        return self.catalogue["tables"]["MIL-STD-882E Table V"]["level_of_rigor"][swci]

    def unmet_lor_risk(self, swci: str) -> str:
        return self.catalogue["tables"]["MIL-STD-882E Table VI"][swci]


def _excerpt(text: str, word: str, n: int = 220) -> str:
    flat = " ".join(text.split())
    i = max(0, flat.lower().find(word) - 60)
    return ("…" if i else "") + flat[i:i + n] + ("…" if i + n < len(flat) else "")


@lru_cache(maxsize=1)
def default_library() -> Library:
    return Library()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ── Building MIL-STD-882E.md from the public PDF ─────────────────────────────

# Parts of the standard held as text: definitions, the general requirements
# (section 4, including Tables I-VI) and Appendix B (software system safety).
_882E_PARTS = [("3.2 Definitions.", "4. GENERAL REQUIREMENTS"),
               ("4.1 General.", "5. DETAILED REQUIREMENTS"),
               ("B.1 Scope.", None)]
_NOISE = re.compile(r"^\s*(Downloaded from https://www\.everyspec\.com|MIL-STD-882E|APPENDIX [A-Z]|\d{1,3})\s*$")
_CLAUSE_START = re.compile(r"^\s*(?P<cid>B\.\d+(?:\.\d+)*|\d+(?:\.\d+)+)\.?\s+(?P<title>[A-Z(][^.]{1,120}?)\.(?:\s+(?P<rest>.*))?$")
_CLAUSE_OPEN = re.compile(r"^\s*(B\.\d+(?:\.\d+)*|\d+(?:\.\d+)+)\.?\s+[A-Z][^.]*$")   # a title that wraps


def extract_882e(pdf: Path) -> str:
    txt = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True, text=True).stdout
    lines = txt.splitlines()
    body: list[str] = []
    for start, end in _882E_PARTS:
        i = next(k for k, ln in enumerate(lines) if ln.strip().startswith(start) and "...." not in ln)
        j = next((k for k in range(i + 1, len(lines)) if end and lines[k].strip().startswith(end)), len(lines))
        body += [ln for ln in lines[i:j] if not _NOISE.match(ln)]
    out, cur, k = [], None, 0
    while k < len(body):
        ln = body[k]
        k += 1
        if _CLAUSE_OPEN.match(ln) and k < len(body) and "." in body[k]:
            joined = ln.rstrip() + " " + body[k].strip()
            if _CLAUSE_START.match(joined):
                ln, k = joined, k + 1
        m = _CLAUSE_START.match(ln)
        if m:
            if cur:
                out.append(cur)
            cur = {"cid": m["cid"], "title": m["title"].strip(), "lines": [m["rest"] or ""]}
        elif cur:
            cur["lines"].append(ln)
    out.append(cur)
    parts = []
    for c in out:
        text = "\n".join(c["lines"]).strip("\n")
        text = re.sub(r"\n{3,}", "\n\n", text)
        parts.append(f"## {c['cid']} {c['title']}\n\n```text\n{_dedent(text)}\n```\n")
    return "\n".join(parts)


def _dedent(text: str) -> str:
    lines = text.splitlines()
    pad = min((len(ln) - len(ln.lstrip()) for ln in lines[1:] if ln.strip()), default=0)
    return "\n".join([lines[0].strip()] + [ln[pad:] for ln in lines[1:]]) if lines else ""


# ── Building a MIL-STD-498 DID's .md from its public PDF ─────────────────────

# The 1994 DIDs are DD Form 1664 sheets: page 1 is the form (blocks 3, 7 and the start of 10.1),
# the following pages finish 10.1, give 10.2, and then the paragraphs the document must have.
# Held as: I.3 (description/purpose), I.7 (application/interrelationship), I.10.1 (general
# instructions), I.10.2 (content requirements), then the document's own paragraphs under the
# numbers the DID gives them (1, 1.1, ..., 3.x, 4.x.y.1, ...).
_DID_HEADING = re.compile(r"^(?P<cid>\d+(?:\.(?:\d+|x|y))*)\.?\s+(?P<title>[A-Z(].*?[a-z)])\.(?:\s+(?P<rest>.*))?$")
_DID_PAGE_HEAD = re.compile(r"^.*\(PDF version\)\s+DI-[A-Z]+-\d+\s*$")


def _between(lines: list[str], start: str, end: str) -> list[str]:
    i = next(k for k, ln in enumerate(lines) if ln.strip().startswith(start))
    j = next(k for k in range(i + 1, len(lines)) if lines[k].strip().startswith(end))
    return lines[i + 1:j]


def _block(lines: list[str]) -> str:
    """Lines as one fenced block: common indent removed, blank runs collapsed, trailing space dropped."""
    lines = [ln.rstrip() for ln in lines]
    pad = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()), default=0)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(ln[pad:] for ln in lines)).strip("\n")
    return f"```text\n{text}\n```\n"


def did_facts(pdf: Path) -> dict:
    """What the form's own blocks say: number, title, approval date, AMSC number, distribution, pages."""
    pages = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True, text=True).stdout.split("\f")
    first = pages[0].splitlines()
    k = next(i for i, ln in enumerate(first) if "2. IDENTIFICATION NUMBER" in ln)
    title, number = re.split(r"\s{2,}", first[k + 1].strip())[:2]
    k = next(i for i, ln in enumerate(first) if "4. APPROVAL DATE" in ln)
    yymmdd = next(m[0] for ln in first[k + 1:k + 4] if (m := re.search(r"\b\d{6}\b", ln)))
    k = next(i for i, ln in enumerate(first) if "9b. AMSC NUMBER" in ln)
    amsc = re.search(r"\bN\d{4}\b", " ".join(first[k:k + 3]))[0]
    k = next(i for i, ln in enumerate(first) if "11. DISTRIBUTION STATEMENT" in ln)
    return {"number": number, "title": title, "date": f"19{yymmdd[:2]}-{yymmdd[2:4]}-{yymmdd[4:]}", "amsc": amsc,
            "limitation": re.split(r"\s{2,}", first[next(i for i, ln in enumerate(first) if "8. APPROVAL LIMITATION" in ln) + 1].strip())[0],
            "distribution": first[k + 1].strip(), "pages": len([p for p in pages if p.strip()])}


def extract_did(pdf: Path) -> str:
    """The clause text of one MIL-STD-498 DID (DD Form 1664, 1994), one '## <clause> <title>' per paragraph."""
    pages = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True, text=True).stdout.split("\f")
    first = pages[0].splitlines()
    general = _between(first, "10.1 General instructions.", "11. DISTRIBUTION STATEMENT")
    general = [ln for ln in general if "(Continued on Page" not in ln]
    rest = [ln for page in pages[1:] for ln in page.splitlines()
            if not _DID_PAGE_HEAD.match(ln) and "10.1 General Instructions (continued)" not in ln
            and not re.fullmatch(r"\s*\d+/\d+\s*", ln)]
    cut = next(k for k, ln in enumerate(rest) if ln.startswith("10.2 Content requirements."))
    body = next(k for k in range(cut, len(rest)) if re.match(r"^1\.\s+Scope\.", rest[k]))
    out = [("I.3", "Description/purpose", _between(first, "3. DESCRIPTION/PURPOSE", "4. APPROVAL DATE")),
           ("I.7", "Application/interrelationship", _between(first, "7. APPLICATION/INTERRELATIONSHIP", "8. APPROVAL LIMITATION")),
           ("I.10.1", "General instructions", general + [""] + rest[:cut]),
           ("I.10.2", "Content requirements", [rest[cut][len("10.2 Content requirements."):].strip()] + rest[cut + 1:body])]
    seen, cur = set(), None
    for k in range(body, len(rest)):
        ln = rest[k]
        m = _DID_HEADING.match(ln)
        # a paragraph starts after a blank line, at the margin, with a number not used before
        if m and m["cid"] not in seen and (k == body or not rest[k - 1].strip()):
            seen.add(m["cid"])
            cur = (m["cid"], m["title"].strip(), [m["rest"] or ""])
            out.append(cur)
        else:
            cur[2].append(ln)
    return "\n".join(f"## {cid} {title}\n\n{_block(lines)}" for cid, title, lines in out)


def did_text(pdf: Path) -> str:
    """The whole .md for one DID: a header saying where the text came from, then its clauses."""
    f = did_facts(pdf)
    num, short = f["number"], re.search(r"\((\w+)\)$", f["title"])[1]
    title = f["title"][:-len(short) - 2].title().strip() + f" ({short})"
    return (f"# {num} — Data Item Description: {title}\n\n"
            f"> Source: {num}, DD Form 1664, approval date {f['date']} (block 4 as printed), AMSC {f['amsc']}, Office of\n"
            f"> Primary Responsibility EC. One of the MIL-STD-498 data item descriptions.\n"
            f"> {f['distribution']}\n"
            f"> Extracted by `python -m esamkit.standards extract-did docs/{num}.pdf` from the PDF version (it has a\n"
            f"> text layer; SHA-256 in library.yaml). Wording and layout are as extracted.\n"
            f"> Numbering: the form's own blocks are held as I.3 (description/purpose), I.7 (application/\n"
            f"> interrelationship), I.10.1 (general instructions) and I.10.2 (content requirements). The paragraphs the\n"
            f"> {short} must have keep the numbers the DID gives them, so \"{num} 2\" is the {short} paragraph\n"
            f"> *Referenced documents*; x and y stand for \"one per item\" as in the DID (3.x, 4.x.y).\n"
            f"> This is the 1994 issue. {num}A (15 Dec 1999) superseded it and is not held here.\n\n"
            + extract_did(pdf))


# ── A document's headings against the outline its DID gives ──────────────────

_GENERIC = {"csci", "system", "subsystem", "software", "wide", "design", "of", "the", "and", "to", "be", "a"}


def _stems(title: str) -> set[str]:
    words = [w for w in re.findall(r"[a-z]+", title.lower())]
    return {w[:6] for w in words if w not in _GENERIC} or {w[:6] for w in words}


def outline_check(headings: list[str], std: str, lib: "Library | None" = None) -> dict:
    """The top-level paragraphs `std` (a DID) gives a document, and which of the document's headings
    is named like each. A comparison of words ESAM defines itself, not a rule of the DID: a document in
    developer format may cover a paragraph under another name, so nothing here is an error.
    {"standard", "sections": [{"clause", "title", "heading" (or None)}], "not_found": ["<std> <clause> <title>"]}"""
    lib = lib or default_library()
    have = [(h, _stems(h)) for h in headings]
    sections = []
    for cid, c in lib.clauses(std).items():
        if not cid.isdigit():
            continue
        want = _stems(c["title"])
        sections.append({"clause": f"{std} {cid}", "title": c["title"],
                         "heading": next((h for h, stems in have if want <= stems), None)})
    return {"standard": std, "sections": sections,
            "not_found": [f"{x['clause']} {x['title']}" for x in sections if not x["heading"]]}


def for_document_type(doc_type: str, lib: "Library | None" = None) -> list[str]:
    """The standards in the library that specify the content of documents of this type."""
    lib = lib or default_library()
    return [sid for sid, s in lib.standards.items() if s.get("document_type") == doc_type and s.get("text")]


def main() -> None:
    ap = argparse.ArgumentParser(description="ESAM standards library")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    s = sub.add_parser("show"); s.add_argument("citation")
    q = sub.add_parser("search"); q.add_argument("term")
    x = sub.add_parser("extract-882e"); x.add_argument("pdf", type=Path)
    d = sub.add_parser("extract-did"); d.add_argument("pdf", type=Path)
    args = ap.parse_args()
    lib = default_library()
    if args.cmd == "show":
        r = lib.resolve(args.citation)
        print(f"{r['standard']} {r['clause']} {r['title']}\n\n{r['text']}" if r["ok"] else f"✗ {r['reason']}")
        sys.exit(0 if r["ok"] else 1)
    if args.cmd == "search":
        for r in lib.search(args.term):
            print(f"{r['citation']:<28} {r['title']}\n    {r['excerpt']}")
        return
    if args.cmd == "extract-882e":
        want = lib.standards["MIL-STD-882E"]["source"]["sha256"]
        got = sha256(args.pdf)
        if got != want:
            sys.exit(f"{args.pdf} has SHA-256 {got}; the library was built from {want}")
        (LIBRARY_DIR / lib.standards["MIL-STD-882E"]["text"]).write_text(
            "# MIL-STD-882E — System Safety (extract)\n\n" + _882E_HEADER + extract_882e(args.pdf))
        print(f"wrote {LIBRARY_DIR / lib.standards['MIL-STD-882E']['text']}")
        return
    if args.cmd == "extract-did":
        num = did_facts(args.pdf)["number"]
        want = lib.standards.get(num, {}).get("source", {}).get("sha256")
        if not want:
            sys.exit(f"{num} is not in data/standards/library.yaml: add its entry (source, sha256) first")
        if (got := sha256(args.pdf)) != want:
            sys.exit(f"{args.pdf} has SHA-256 {got}; the library was built from {want}")
        (LIBRARY_DIR / lib.standards[num]["text"]).write_text(did_text(args.pdf))
        print(f"wrote {LIBRARY_DIR / lib.standards[num]['text']}")
        return
    for sid, s in lib.standards.items():
        held = f"{len(lib.clauses(sid))} clauses" if s.get("text") else s.get("holding", "by name only")
        print(f"{sid:<22} {s['title'][:52]:<52} {str(s.get('date', '')):<11} {held}")


_882E_HEADER = """> Source: MIL-STD-882E, 11 May 2012, Department of Defense Standard Practice, System Safety.
> A public US Government work (freely available; this copy's cover carries no distribution statement).
> Extracted by `python -m esamkit.standards extract-882e` from the public PDF (SHA-256 in
> library.yaml): section 3.2 (definitions), section 4 (general requirements, Tables I–VI) and
> Appendix B (software system safety). Layout text as extracted; tables keep their columns.
> Not included: section 5 tasks, Appendix A, and Change 1 (27 Sep 2023).

"""


if __name__ == "__main__":
    main()
