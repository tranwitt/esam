"""
Restructure: put the requirements a document already states into the form ESAM reads.

ESAM reads a requirement only when it is written

    - **SW-SRS-BRK-010** The software shall ...
      Verification: T | Traces to: SYS-SSDD-SUSP-040

A document that states its requirements another way (a requirements table,
numbered paragraphs, "REQ-012: The software shall ...", or plain sentences)
is ingested as text, but gives the graph no requirements: nothing to trace,
nothing for a test to verify. This module drafts those lines from the
document, for an SE to review and approve:

    python -m crew.main restructure SRS-PWR-001                 # a document in the baseline
    python -m crew.main restructure work/inbox/SRS-PWR-001.doc   # or a file
    python -m crew.main restructure SRS-PWR-001 --choose         # accept or leave out each one

It extracts; it does not write requirements. No model is used.

  * Every drafted requirement is the document's own sentence, word for word.
  * Nothing in the document is changed or removed. The drafted lines are
    inserted after the paragraph or table they come from, so they sit under
    the document's own section. (The revision in the header is the one line
    that is updated.) `check()` proves both before anything is written.
  * The document's own id for a requirement is kept on the line
    (`Original id: REQ-012`).
  * A requirement gets the level of its document: software in an SRS, system
    in an SSDD. Ids are SW-SRS-<code>-NNN / SYS-SSDD-<code>-NNN.

The result is a candidate: a new revision in work/drafts/, with a report that
sets each drafted line beside its source. It enters the baseline only through
`review` and the SE's `approve`.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import traceability as trace
from .config import Settings, settings as default_settings

# What makes a sentence a requirement. In running text only "shall" does: "must" and "will" there are
# usually description ("what the system must do"). They count where the document itself marks the
# statement as a requirement: its own id, or a requirements table.
_SHALL = re.compile(r"\bshall\b", re.I)
_MODAL = re.compile(r"\b(shall|must|will|is required to|are required to)\b", re.I)
# A document's own id for a requirement: REQ-012, BRK_REQ_7, [SRS-12], R3.2-4 ...
_OWN = r"\[?[A-Z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)*[-_.]?\d+[a-z]?\]?"
_NUMBER = r"\d+(?:\.\d+){1,5}\.?"                                    # a paragraph number: 3.2.1
_ID_LINE = re.compile(rf"^(?P<lead>\s*(?:[-*]\s+)?\**)(?P<own>{_OWN}|{_NUMBER})\**\s*[:.)—–-]*\s+(?P<text>\S.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(?P<title>.+?)\s*$")
_NUMBERED_HEADING = re.compile(rf"^(?P<n>{_NUMBER})\s+\S")
_SENTENCE_END = re.compile(r"(?<=[.;])\s+(?=[A-Z(\[])")
_TABLE_ID = {"id", "req id", "req. id", "req", "req no", "req no.", "req #", "requirement id", "requirement no", "requirement no.",
             "requirement number", "no", "no.", "number", "#", "identifier", "ref", "ref."}
_TABLE_TEXT = {"requirement", "requirements", "requirement text", "text", "description", "statement", "shall statement",
               "requirement statement"}
_TABLE_VERIFY = {"verification", "method", "verification method", "verif.", "v&v", "qualification method", "qual. method"}
_TABLE_TRACE = {"traces to", "trace", "traceability", "parent", "parent requirement", "derived from", "source"}
_TABLE_SAFETY = {"safety", "criticality", "swci"}
_METHODS = {"test": "T", "t": "T", "analysis": "A", "a": "A", "inspection": "I", "i": "I", "demonstration": "D", "d": "D",
            "demo": "D", "review": "I"}
MAX_REQUIREMENTS = 99990        # ids run 010-99999


class RestructureError(RuntimeError):
    """Nothing was written; the message says why."""


@dataclass
class Statement:
    """One requirement the document states, where it is, and (once numbered) its drafted line."""
    text: str                   # the document's words
    line: int                   # the 1-based line it starts on
    after: int                  # the 0-based line the drafted line is inserted after
    section: str
    layout: str                 # table | numbered | prose
    own_id: str = ""            # the document's own id for it
    attrs: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)
    id: str = ""                # the ESAM id it is drafted under

    def drafted(self) -> list[str]:
        attrs = [f"{k}: {v}" for k, v in self.attrs.items() if v]
        if self.own_id:
            attrs.append(f"Original id: {self.own_id}")
        return [f"- **{self.id}** {self.text}"] + (["  " + " | ".join(attrs)] if attrs else [])


def _plain(text: str) -> str:
    """Text as it is compared: emphasis marks dropped, whitespace as single spaces."""
    return " ".join(re.sub(r"[*_`]", "", text).split())


def _cells(line: str) -> list[str] | None:
    s = line.strip()
    if not s.startswith("|"):
        return None
    return [c.strip() for c in s.strip("|").split("|")]


def _is_rule(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells)


def _method(value: str) -> str:
    letters = [_METHODS.get(w.lower()) for w in re.split(r"[,/&\s]+|\band\b", value.strip()) if w]
    return ", ".join(dict.fromkeys(x for x in letters if x)) if letters and all(letters) else value.strip()


def find(text: str) -> list[Statement]:
    """The requirement statements of a document that are not already in ESAM's form, in document order."""
    lines = text.split("\n")
    found: list[Statement] = []
    section, i = "", 0

    def modal_flag(body: str) -> list[str]:
        word = (_MODAL.search(body) or [""])[0].lower()
        return [] if word == "shall" else [f"says '{word}', not 'shall'"] if word else ["no 'shall'"]

    while i < len(lines):
        line = lines[i]
        if m := _HEADING.match(line):
            section = m["title"].strip()
            i += 1
        elif not line.strip() or line.lstrip().startswith(">"):
            i += 1
        elif trace.requirement_line(line):                          # ESAM reads it already: leave it and its attribute lines
            i += 1
            while i < len(lines) and ((lines[i].startswith(("  ", "\t")) and lines[i].strip())
                                      or trace.read_attributes(lines[i]) is not None
                                      or (not lines[i].strip() and i + 1 < len(lines) and lines[i + 1].strip()
                                          and trace.read_attributes(lines[i + 1]) is not None)):
                i += 1
        elif _cells(line) is not None:                              # a table
            start = i
            while i < len(lines) and _cells(lines[i]) is not None:
                i += 1
            found += _from_table(lines, start, i, section)
        else:                                                       # a paragraph or a list item, up to the next blank line
            start = i
            i += 1
            while i < len(lines) and lines[i].strip() and not _HEADING.match(lines[i]) and _cells(lines[i]) is None \
                    and not re.match(r"\s*[-*]\s+", lines[i]) and not lines[i].lstrip().startswith(">"):
                i += 1
            body = " ".join(x.strip() for x in lines[start:i])
            if m := _ID_LINE.match(body):
                if _MODAL.search(m["text"]):
                    own = m["own"].strip("[]").rstrip(".")
                    found.append(Statement(_plain(m["text"]), start + 1, i - 1, section, "numbered", own,
                                           flags=modal_flag(m["text"])))
                continue
            body = re.sub(r"^\s*[-*]\s+", "", body)
            number = (_NUMBERED_HEADING.match(section) or {"n": ""})["n"].rstrip(".")
            sentences = [s for s in _SENTENCE_END.split(body) if _SHALL.search(s)]
            for s in sentences:
                # a numbered heading with one requirement under it gives that requirement its number
                found.append(Statement(_plain(s), start + 1, i - 1, section, "prose",
                                       number if len(sentences) == 1 else "", flags=modal_flag(s)))
    # A statement that an ESAM line of the document already carries, word for word, is done: restructuring twice adds nothing.
    done = {_plain(v.props["text"]) for v in trace.read_requirements(text, "", "", doc_type="srs").vertices}
    found = [st for st in found if st.text not in done]
    seen: dict[str, int] = {}
    for st in found:                                                # one heading number, several paragraphs under it
        if st.layout == "prose" and st.own_id:
            seen[st.own_id] = seen.get(st.own_id, 0) + 1
    for st in found:
        if st.layout == "prose" and seen.get(st.own_id, 0) > 1:
            st.own_id = ""
    return found


def _from_table(lines: list[str], start: int, end: int, section: str) -> list[Statement]:
    rows = [(n, _cells(lines[n])) for n in range(start, end)]
    rows = [(n, c) for n, c in rows if not _is_rule(c)]
    if len(rows) < 2:
        return []
    head = [re.sub(r"[*_`]", "", c).strip().lower() for c in rows[0][1]]
    col = lambda names: next((k for k, h in enumerate(head) if h in names), None)  # noqa: E731
    text_col, id_col = col(_TABLE_TEXT), col(_TABLE_ID)
    if text_col is None:
        return []
    body = [(n, c) for n, c in rows[1:] if text_col < len(c) and c[text_col].strip()]
    if id_col is None and not all(_MODAL.search(c[text_col]) for _, c in body):
        return []                                                   # a table with a Description column, not a requirements table
    out = []
    for n, c in body:
        cell = lambda k: _plain(c[k]) if k is not None and k < len(c) else ""  # noqa: E731
        text = cell(text_col)
        if id_col is None and not _MODAL.search(text):
            continue
        attrs = {}
        if v := cell(col(_TABLE_SAFETY)):
            attrs["Safety"] = v
        if v := cell(col(_TABLE_VERIFY)):
            attrs["Verification"] = _method(v)
        if (v := cell(col(_TABLE_TRACE))) and trace._ID.search(v):  # only ids ESAM can follow; others stay in the table
            attrs["Traces to"] = ", ".join(dict.fromkeys(trace._ID.findall(v)))
        word = (_MODAL.search(text) or [""])[0].lower()
        out.append(Statement(text, n + 1, end - 1, section, "table", cell(id_col).strip("[]"), attrs,
                             [] if word == "shall" else [f"says '{word}', not 'shall'"] if word else ["no 'shall'"]))
    return out


def number(statements: list[Statement], document: str, doc_type: str, taken: set[str] = frozenset(), rules: dict | None = None,
           before: dict | None = None) -> None:
    """Give each statement its ESAM id: the level of the document type, the code of the document
    (SRS-BRK-001 -> BRK), numbers from 010. An own id already in ESAM's form keeps its number.
    `before` (ids_before) is what the previous revision's statements were numbered: a statement with
    the same own id, or else the same words, keeps its id, and an id that revision used is not given
    to a different statement."""
    rules = rules or trace.classification_rules()
    level = trace.level_of_document(doc_type, rules)
    if level is None:
        raise RestructureError(f"{document} ({doc_type.upper()}): requirements are stated in an SRS (software) or an SSDD "
                               "(system), so there is nothing to restructure in this document type")
    if len(statements) > MAX_REQUIREMENTS:
        raise RestructureError(f"{len(statements)} requirement statements were found, more than the {MAX_REQUIREMENTS} ids one "
                               "document has. Split the document into parts, or leave some out with --choose")
    code = document.split("-")[1] if document.count("-") >= 2 else document
    form = trace.id_for(f"{rules['stated_in'][level].upper()}-{code}-000", level, rules)[:-3]       # "SW-SRS-BRK-"
    used = set(taken)
    for st in statements:                                           # own ids that are already ESAM ids of this document
        own = trace.id_for(st.own_id, level, rules) if st.own_id else ""
        if own.startswith(form) and trace._REQUIREMENT.match(own) and own not in used:
            st.id = own
            used.add(own)
    before = before or {"own": {}, "text": {}, "ids": set()}
    for by, key in (("own", lambda st: st.own_id), ("text", lambda st: _plain(st.text))):
        for st in statements:                                       # the same statement as in the previous revision
            was = before[by].get(key(st)) if not st.id and key(st) else None
            if was and was.startswith(form) and was not in used:
                st.id = was
                used.add(was)
    used |= set(before["ids"])                                      # a retired id is not reused for something else
    todo = [st for st in statements if not st.id]
    free = [n for n in range(10, MAX_REQUIREMENTS + 10) if f"{form}{n:03d}" not in used]
    tens = [n for n in free if n % 10 == 0]                         # 010, 020, ... while they fit: room to add between
    numbers = tens if len(tens) >= len(todo) else free
    if len(numbers) < len(todo):
        raise RestructureError(f"no free id left under {form}NNN ({len(free)} are free, {len(todo)} are needed)")
    for st, n in zip(todo, numbers):
        st.id = f"{form}{n:03d}"


def next_revision(revision: str) -> str:
    """The revision after this one: A -> B, Z -> AA, 3 -> 4, 1.2 -> 1.3; anything else gets '-R1'."""
    r = (revision or "").strip()
    if re.fullmatch(r"[A-Y]", r):
        return chr(ord(r) + 1)
    if r == "Z":
        return "AA"
    if m := re.fullmatch(r"(.*?)(\d+)", r):
        return f"{m[1]}{int(m[2]) + 1}"
    return f"{r}-R1" if r else "A"


def _with_revision(lines: list[str], old: str, new: str) -> int | None:
    """Write the new revision into the document's header; returns the line changed, or None if the
    header does not state the old one in a place that can be found."""
    from .intake import _HEADER_LABELS, _HEADER_LINES
    labels = _HEADER_LABELS["revision"]
    head = lines[:_HEADER_LINES]
    for i, line in enumerate(head):
        cells = _cells(line)
        if cells is None:
            if (m := re.match(r"^(\s*(?:[-*]\s+)?\**[A-Za-z. ]+?\**\s*[:\t]\s*\**\s*)(\S.*?)(\**\s*)$", line)) \
                    and re.sub(r"[*:]", "", m[1]).strip().lower().lstrip("-* ") in labels and _plain(m[2]) == old:
                lines[i] = f"{m[1]}{new}{m[3]}"
                return i
            continue
        low = [_plain(c).lower() for c in cells]
        if len(cells) == 2 and low[0] in labels and _plain(cells[1]) == old:                 # | Revision | A |
            lines[i] = line.replace(cells[1], new, 1) if line.count(cells[1]) == 1 else f"| {cells[0]} | {new} |"
            return i
        k = next((k for k, c in enumerate(low) if c in labels), None)
        if k is not None and len(cells) > 2:                                                 # a row of labels: the value row follows
            for j in range(i + 1, min(i + 3, len(head))):
                row = _cells(lines[j])
                if row and not _is_rule(row) and k < len(row) and _plain(row[k]) == old:
                    row[k] = new
                    lines[j] = "| " + " | ".join(row) + " |"
                    return j
    return None


def build(text: str, statements: list[Statement], old_revision: str = "", new_revision: str = "") -> tuple[str, int | None]:
    """The document with each statement's drafted line inserted after the paragraph or table it comes
    from. Returns (text, the header line that now holds the new revision or None)."""
    lines = text.split("\n")
    changed = _with_revision(lines, old_revision, new_revision) if old_revision and new_revision else None
    after: dict[int, list[Statement]] = {}
    for st in statements:
        after.setdefault(st.after, []).append(st)
    out = []
    for i, line in enumerate(lines):
        out.append(line)
        if i in after:
            out.append("")
            for st in after[i]:
                out += st.drafted()
            if i + 1 < len(lines) and lines[i + 1].strip():
                out.append("")
    return "\n".join(out), changed


def check(original: str, restructured: str, statements: list[Statement], revision_line: int | None = None) -> list[str]:
    """Proof that the restructured document only adds the drafted lines:
      1. with those lines taken out again, it is the original (but for the revision in the header);
      2. the text of every drafted requirement is in the original, word for word.
    Returns what is wrong; an empty list means both hold."""
    problems = []
    drafted = {x for st in statements for x in st.drafted()}
    kept = [x for x in restructured.split("\n") if x not in drafted]
    back, want = [], original.split("\n")
    for k, x in enumerate(kept):                                    # the blank lines put around the drafted blocks
        if x == "" and (len(back) >= len(want) or want[len(back)] != ""):
            continue
        back.append(x)
    if len(back) != len(want) or any(a != b for k, (a, b) in enumerate(zip(back, want)) if k != revision_line):
        problems.append("the restructured document is not the original plus the drafted lines")
    whole = _plain(original)
    problems += [f"{st.id}: its text is not in the document word for word" for st in statements if st.text not in whole]
    from collections import Counter
    problems += [f"{i}: drafted twice" for i, n in sorted(Counter(st.id for st in statements).items()) if n > 1]
    problems += [f"{st.id}: not a requirement id" for st in statements if not trace._REQUIREMENT.match(st.id)]
    return problems


def report(document: str, statements: list[Statement], left_out: list[Statement], result: dict) -> str:
    """The side-by-side for the SE: each drafted line, its source, and what to look at."""
    esc = lambda s: str(s).replace("|", "\\|")  # noqa: E731
    out = [f"# Restructure report: {document}", "",
           f"{len(statements)} requirement(s) drafted from the document's own statements; {len(left_out)} left out by the SE. "
           "The wording is the document's, unchanged. Nothing in the document was changed or removed"
           + (f" (the header now says revision {result['revision']})" if result.get("revision_written") else "") + ".", "",
           "| Drafted id | Original id | Line | Section | Found as | Look at | Text |", "|---|---|---|---|---|---|---|"]
    out += [f"| {st.id} | {esc(st.own_id) or '—'} | {st.line} | {esc(st.section) or '—'} | {st.layout} | "
            f"{esc('; '.join(st.flags)) or '—'} | {esc(st.text)} |" for st in statements]
    if left_out:
        out += ["", "## Left out", ""] + [f"- line {st.line}: {st.text}" for st in left_out]
    out += ["", "## What the review will ask next", ""]
    if result["level"] == "software":
        need = [st.id for st in statements if "Traces to" not in st.attrs]
        out.append(f"- {len(need)} software requirement(s) name no system requirement. Add `Traces to: SYS-SSDD-…` to each "
                   "(or name them from the SSDD), or the review reports them as having no parent.")
    out.append(f"- {sum(1 for st in statements if 'Verification' not in st.attrs)} requirement(s) state no verification method.")
    if flagged := [st for st in statements if st.flags]:
        out.append(f"- {len(flagged)} statement(s) do not say 'shall' (see the Look at column): confirm they are requirements.")
    out += ["", "## Next", "", f"    python -m crew.main review {result['draft']}", "",
            "The review checks the candidate like any delivered document; only `approve` puts it in the baseline."]
    return "\n".join(out) + "\n"


def ids_before(previous: str, entry: dict, rules: dict | None = None) -> dict:
    """From the previous revision of a document (its text as ingested): which ESAM id each statement had,
    by the document's own id for it ("own": REQ-012 -> SW-SRS-BRK-070) and by its words ("text"), and
    every requirement id that revision used ("ids")."""
    rules = rules or trace.classification_rules()
    doc_type = (entry.get("type") or entry["id"].split("-")[0]).lower()
    out = {"own": {}, "text": {}, "ids": set()}
    if not previous or trace.level_of_document(doc_type, rules) is None:
        return out
    for v in trace.read_requirements(previous, entry["id"], entry.get("attached_to", ""), rules, doc_type).vertices:
        out["ids"].add(v.props["id"])
        out["text"].setdefault(_plain(v.props["text"]), v.props["id"])
        if v.props.get("original_id"):
            out["own"].setdefault(v.props["original_id"], v.props["id"])
    return out


def restructure(text: str, entry: dict, taken: set[str] = frozenset(), choose=None, revision: str | None = None,
                rules: dict | None = None, before: dict | None = None) -> dict:
    """Draft the requirement lines for a document. `entry` is its baseline entry (id, type, revision).
    `choose(statement) -> bool` lets an SE leave statements out. Nothing is written.

    Returns {"document", "type", "level", "statements", "left_out", "already": requirements already in
    ESAM's form, "text": the candidate, "revision", "revision_written", "problems": from check()}."""
    rules = rules or trace.classification_rules()
    doc_type = (entry.get("type") or entry["id"].split("-")[0]).lower()
    already = [v.props["id"] for v in trace.read_requirements(text, entry["id"], entry.get("attached_to", ""), rules, doc_type).vertices] \
        if trace.level_of_document(doc_type, rules) else []
    found = find(text)
    if trace.level_of_document(doc_type, rules) is None and found:
        number(found, entry["id"], doc_type, taken, rules)             # raises: says why this type has none
    kept = [st for st in found if choose is None or choose(st)]
    left = [st for st in found if st not in kept]
    number(kept, entry["id"], doc_type, set(taken) | set(already), rules, before) if kept else None
    new_rev = revision or next_revision(entry.get("revision", ""))
    out, changed = build(text, kept, entry.get("revision", ""), new_rev) if kept else (text, None)
    return {"document": entry["id"], "type": doc_type, "level": trace.level_of_document(doc_type, rules), "statements": kept,
            "left_out": left, "already": already, "text": out, "revision": new_rev, "revision_written": changed is not None,
            "problems": check(text, out, kept, changed) if kept else []}


def source_of(target: str, s: Settings = default_settings) -> tuple[str, dict, Path]:
    """(markdown, baseline entry, where it was read from) for a document id in the baseline, or a file."""
    from .baseline import load_baseline
    from .intake import read_header
    from .readers import convert, is_supported
    path = Path(target)
    if path.exists() and path.is_file():
        if not is_supported(path):
            raise RestructureError(f"{path.name}: not a document format ESAM reads")
        text = convert(path, s, diagrams=False).text
        entry = read_header(text)
        if not entry.get("id"):
            raise RestructureError(f"{path.name} does not say what it is (no '<ID> — <name>' title or Document field)")
        return text, entry, path
    artifacts = {v.props["id"]: v.props for v in load_baseline(s.baseline_yaml).vertices if v.label == "DesignArtifact"}
    if target not in artifacts:
        raise RestructureError(f"{target}: not a file, and not a document in the baseline ({s.baseline_yaml.name})")
    a = artifacts[target]
    path = s.documents_dir / a["file"]
    if not path.exists():
        raise RestructureError(f"{target}: its file {path} is missing")
    return path.read_text(), {"id": a["id"], "name": a.get("name", ""), "type": a.get("type", ""), "revision": str(a.get("revision", "")),
                              "attached_to": a.get("subsystem", "")}, path


def taken_ids(s: Settings = default_settings, but: str = "") -> set[str]:
    """Every requirement id the baseline's documents already use, except those of document `but`."""
    from .baseline import load_baseline
    got = trace.extract(load_baseline(s.baseline_yaml), s.documents_dir)
    return {v.props["id"] for v in got.vertices if v.label == "Requirement" and v.props.get("source_artifact") != but}


def run(target: str, s: Settings = default_settings, drafts: Path | None = None, choose=None, revision: str | None = None,
        dry_run: bool = False) -> dict:
    """The command: find, draft, check, and (unless `dry_run`) write the candidate and its report to
    `drafts`/<ID>_restructured/. Returns restructure()'s result plus "draft", "report" and "from"."""
    text, entry, path = source_of(target, s)
    res = restructure(text, entry, taken_ids(s, entry["id"]), choose, revision)
    res["from"] = str(path)
    if res["problems"]:
        raise RestructureError("the draft failed its own check, so nothing was written: " + "; ".join(res["problems"]))
    if not res["statements"]:
        return res
    folder = (drafts or Path("work") / "drafts") / f"{entry['id']}_restructured"
    res["draft"], res["report"] = str(folder / f"{entry['id']}.md"), str(folder / "restructure_report.md")
    if not dry_run:
        folder.mkdir(parents=True, exist_ok=True)
        Path(res["draft"]).write_text(res["text"])
        Path(res["report"]).write_text(report(entry["id"], res["statements"], res["left_out"], res))
    return res


def describe(res: dict, dry_run: bool = False) -> str:
    """What the command prints."""
    doc, kept = res["document"], res["statements"]
    if not kept:
        have = f" It already has {len(res['already'])} in ESAM's form." if res["already"] else ""
        none = "every statement was left out" if res["left_out"] else "no requirement statement ('... shall ...') was found outside ESAM's form"
        return f"{doc}: nothing to restructure: {none}.{have}"
    width = max(len(st.id) for st in kept)
    lines = [f"{doc} ({res['type'].upper()}, {res['level']} requirements): {len(kept)} requirement(s) drafted from the document's "
             f"own statements" + (f"; {len(res['left_out'])} left out" if res["left_out"] else "")
             + (f"; {len(res['already'])} were already in ESAM's form" if res["already"] else "") + ".", ""]
    for st in kept:
        src = f"line {st.line}, {st.layout}" + (f", was {st.own_id}" if st.own_id else "")
        lines.append(f"  {st.id:<{width}}  {st.text[:92]}{'…' if len(st.text) > 92 else ''}")
        lines.append(f"  {'':<{width}}  └ {src}" + (f"  ⚠ {'; '.join(st.flags)}" if st.flags else ""))
    lines += ["", "Checked: every drafted line is the document's own wording, and nothing in the document was changed or removed"
              + (f" (the header now says revision {res['revision']})." if res["revision_written"] else ".")]
    if not res["revision_written"]:
        lines.append(f"The header's revision could not be updated: pass it at review with --set revision={res['revision']}")
    if dry_run:
        lines.append("Dry run: nothing was written.")
    else:
        lines += [f"Candidate: {res['draft']}", f"Report:    {res['report']}", "",
                  "It is a candidate, not in the baseline. To have it reviewed, then approve it yourself:",
                  f"  python -m crew.main review {res['draft']}"
                  + ("" if res["revision_written"] else f" --set revision={res['revision']}")]
    return "\n".join(lines)
