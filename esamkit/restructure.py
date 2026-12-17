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
from collections import Counter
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
# Words that make a sentence in running text look like a requirement without saying "shall". Such a sentence
# is only ever offered to the SE as a possible requirement (layout "weak"); it is not converted unasked.
_WEAK = re.compile(r"^(?:(?:When|If|On|In|After|Before|While|During|Upon|Once|Unless)\b[^.;]{0,120}?,\s+)?"
                   r"(?:The|Each|Every|All|Any|A|An|No)\b[^.;]{0,100}?"
                   r"\b(must|is required to|are required to|needs? to|has to|have to|should|is to|are to|will)\b", re.I)
_BULLET = re.compile(r"^\s*(?:[-*+•·▪◦‣○–]|\(?\d{1,3}[.)]|\(?[a-z][.)])\s+")
_CAPS_ID = r"[A-Z][A-Z0-9]*(?:[-_.][A-Z0-9]+)*[-_.]?\d+[a-z]?"                  # REQ-77, BRK_REQ_7: an id, not a word
# The document's id for a statement, written inside it: a tag "[REQ-77]", "(REQ-78)", "(ID: REQ-79)", or a
# label "Req ID: REQ-80". A tag may stand at the start, at the end or in the middle of the sentence.
_LABEL = r"(?i:(?:req(?:uirement)?\.?\s*)?(?:id|identifier|no\.?|ref\.?|#)\s*[:=.]?\s*)"
# An id that says it is a requirement's may be written loosely: "req-88", "REQ 90", "Requirement 7".
_REQ_WORD = r"(?i:(?:[a-z][a-z0-9]*[-_.])*(?:requirement|reqt?|rqm?t?|nfr|hlr|llr)(?:[-_.][a-z0-9]+)*[-_. ]?\d+[a-z]?)"
_IN_TAG = rf"(?:{_CAPS_ID}|{_REQ_WORD})"
_OPEN, _CLOSE = r"[\[({<]", r"[\])}>]"
# One tag may name several ids, "[REQ-96, REQ-97]": the first is the statement's own.
_TAG = rf"{_OPEN}\s*{_LABEL}?(?P<own>{_IN_TAG})(?P<more>(?:\s*[,/;&]\s*{_IN_TAG})*)\s*{_CLOSE}"
_ID_ALONE = re.compile(rf"^\**\s*{_LABEL}?\**\s*(?P<own>{_OWN})\s*:?\**:?$")    # a paragraph that is an id and nothing else
_TAG_FIRST = re.compile(rf"^\s*{_TAG}\s*[:.)—–-]*\s+")
_NOT_ITS_WORDS = r"(?!(?i:shall|must|will|is|are|was|has|have)\b)"       # "REQ-5 shall be replaced": the id is the subject, not a label
_THEN_WORDS = rf"(?:\s*[:.)—–-]+\s+|\s+(?=[A-Z(]))" + _NOT_ITS_WORDS
# "Req ID: X-9 The ...", "Requirement ID BRK-91: The ...", "ID BRK-92 The ...", "Requirement BRK-93: The ..."
_LABEL_FIRST = re.compile(rf"^\s*\**(?i:(?:req(?:uirement)?\.?\s*)?(?:id|identifier|no\.?|#)\s*[:=]?\s*|(?:requirement|req\.?)\s+)"
                          rf"\**(?P<own>{_CAPS_ID})\**{_THEN_WORDS}")
# A number in a tag at the start is the document's number for the statement: "[12345] The ...", "[3.2.1-4] The ...".
# Not "(1) ...", a list item; not at the end, where "[3]" is a reference.
_NUM_FIRST = re.compile(rf"^\s*(?:[\[{{<]\s*{_LABEL}?|\(\s*{_LABEL})(?P<own>\d+(?:[.-]\d+)*[a-z]?)\s*{_CLOSE}\s*[:.)—–-]*\s+")
_BARE_FIRST = re.compile(rf"^\s*\**(?P<own>{_IN_TAG})\**{_THEN_WORDS}")                  # "REQ-81 The ...", "req-81: The ..."
_BARE_LAST = re.compile(rf"\s+[-–—|:]\s*(?P<own>{_IN_TAG})\s*[.;]?\s*$")                # "... the brake - REQ-83"
_TAGS_LAST = re.compile(rf"(?:\s*{_TAG})+\s*[.;]?\s*$")                                # "... the brake. [REQ-94] [REQ-95]"
_TAGS_ONLY = re.compile(rf"^(?:\s*{_TAG}){{2,}}\s*[.;]?\s*$")
_TAG_LAST = re.compile(rf"\s*{_TAG}\s*[.;]?\s*$")
_TAG_ANY = re.compile(_TAG)
_LABELLED = re.compile(rf"(?i:\b(?:req(?:uirement)?\.?\s*)?(?:id|identifier)\s*[:=]\s*)(?P<own>{_CAPS_ID})")
_ID_ONLY = re.compile(rf"^\**\s*(?:{_TAG}|{_LABEL}?(?P<bare>{_IN_TAG}))\s*[.;]?\**$")   # a fragment that is an id and nothing else
# Not a requirement's id: a standard, a bus, a unit ("ISO-26262", "J1939-71", "CAN-2").
# In the middle of a sentence a bracketed id is as often a reference ("the variant (VAR-001)"), so there it
# has to look like a requirement's id, or be labelled ("(ID: X-7)").
_REQ_STEM = re.compile(r"(?:^|[-_.])(?:REQ|REQT|RQ|RQT|RQMT|FR|NFR|HLR|LLR|SRS|SSS|SR|UR|CR|R)(?=[-_.]|\d|$)")
_NOT_AN_ID = re.compile(r"^(?:V|FAM|VAR|SYS|SUB|FN|TC|WBS)[-_ ]|^(?:ISO|IEC|IEEE|MIL|STD|SAE|DO|EN|DIN|RFC|AEC|ECE|FMVSS|STANAG|AUTOSAR|ASIL|SIL|CAN|LIN|USB|RS|J|V|REV|FIG|FIGURE|TABLE|TBD|TBC)"
                        r"[-_. ]?\d", re.I)
# A heading that carries the id of the one requirement under it: "### REQ-202 Brake hold", "### [REQ-202]", "### Requirement 12: ..."
_HEADING_ID = re.compile(rf"^\**\s*(?:{_TAG}|(?P<bare>{_IN_TAG}))\**\s*(?:[:.)—–-]*\s+\S|[:.]?$)")
_HEADING_WORD = re.compile(r"^\**(?P<own>(?:Requirement|Req\.?|REQ)\s*(?:No\.?\s*|#\s*)?\d+[a-z]?)\b")
_WORD_ID = re.compile(r"^(?P<lead>\s*(?:[-*]\s+)?\**)(?P<own>(?:Requirement|Req\.?|REQ)\s*(?:No\.?\s*|#\s*)?\d+[a-z]?)\**\s*[:.)—–-]+\s+(?P<text>\S.*)$")
_ATTR_NAMES = {"verification": "Verification", "traces_to": "Traces to", "safety": "Safety", "timing": "Timing", "basis": "Basis"}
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
    layout: str                 # table | numbered | heading | list | prose | weak (see find)
    own_id: str = ""            # the document's own id for it
    attrs: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)
    id: str = ""                # the ESAM id it is drafted under
    repeats: list = field(default_factory=list)     # where else the document states it: [{"line", "layout"}] (unique)

    def drafted(self) -> list[str]:
        attrs = [f"{k}: {v}" for k, v in self.attrs.items() if v]
        if self.own_id:
            attrs.append(f"Original id: {self.own_id}")
        return [f"- **{self.id}** {self.text}"] + (["  " + " | ".join(attrs)] if attrs else [])


def _plain(text: str) -> str:
    """Text as it is compared: emphasis marks dropped, whitespace as single spaces, and no bullet glyph
    a PDF left at its start."""
    return " ".join(re.sub(r"[*_`]|^[\s\ue000-\uf8ff•·▪◦‣○]+", "", text).split())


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


def _compound(text: str) -> list[str]:
    n = sum(bool(_MODAL.search(part)) for part in _SENTENCE_END.split(text))
    return [f"holds {n} requirement sentences: it may be more than one requirement"] if n > 1 else []


def _modal_flag(body: str) -> list[str]:
    word = (_MODAL.search(body) or [""])[0].lower()
    return ([] if word == "shall" else [f"says '{word}', not 'shall'"] if word else ["no 'shall'"]) + _compound(body)


def _attributes_below(lines: list[str], i: int) -> tuple[dict, int]:
    """The attribute paragraphs that follow a statement ("Verification: Test", "Parent: SYS-SSDD-SUSP-040"),
    as the statement's attributes, and the line after the last of them."""
    attrs: dict = {}
    while True:
        k = i
        while k < len(lines) and not lines[k].strip():
            k += 1
        got = trace.read_attributes(lines[k]) if k < len(lines) and k - i <= 1 else None
        if got is None or not trace._plausible(got) or trace.requirement_line(lines[k]):
            return attrs, i
        for key, value in got.items():
            if key == "traces_to":                              # only ids ESAM can follow
                value = list(dict.fromkeys(x for v in value for x in trace._ID.findall(v)))
            if key in _ATTR_NAMES and value:
                attrs[_ATTR_NAMES[key]] = ", ".join(value) if isinstance(value, list) else value
        i = k + 1


def _own(token: str) -> str:
    """The token, if it can be a document's own id for a requirement: not an id ESAM follows (a parent, another
    document), not a standard or a bus."""
    token = (token or "").strip("[](){}<> ").rstrip(".:")
    return "" if not token or trace._ID.fullmatch(token) or _NOT_AN_ID.match(token) else token


def _reqish(token: str) -> bool:
    """Does the id say it is a requirement's: REQ-12, BRK_REQ_7, req-88, "REQ 90", HLR-3."""
    return bool(_REQ_STEM.search(token.upper().replace(" ", "-")) or re.fullmatch(_REQ_WORD, token))


def _heading_id(title: str) -> str:
    """The number or id a heading carries, which is the id of the one requirement under it."""
    if m := _NUMBERED_HEADING.match(title):
        return m["n"].rstrip(".")
    if m := _HEADING_WORD.match(title):
        return m["own"]
    if m := _HEADING_ID.match(title):                         # "Phase2 Overview" and "CAN-FD2 Bus" are not ids
        own = _own(m["own"] or m["bare"])
        return own if own and (_reqish(own) or re.search(r"[-_.]\d+[a-z]?$", own)) else ""
    return ""


def _a_sentence(text: str) -> bool:
    """Words before its 'shall' and a few in all: "Shall Statement", a table heading, is not a requirement."""
    words = _plain(text).split()
    said = (_MODAL.search(_plain(text)) or [""])[0]
    return len(words) >= 4 and not _MODAL.match(words[0]) and not (said.istitle() and not _plain(text).isupper())


def _id_only(fragment: str) -> str:
    """The id, when the fragment is an id and nothing else ("[REQ-77]", "ID: REQ-12", "REQ-77.")."""
    m = _ID_ONLY.match(fragment.strip())
    return _own(m["own"] or m["bare"]) if m else ""


def original_id_in(statement: str) -> tuple[str, list[str]]:
    """The original id a requirement statement carries, for a requirement that is already written in ESAM's
    form and has no `Original id:` line: (the id or "", notes). Stricter than for a statement that is being
    converted, because this one has an id already: only a tag or label that names a requirement counts,
    "[REQ-12]", "(BRK-REQ-7)", "(ID: X-9)", "Req ID: X-9". "(GW-1)" at the end of a sentence is a thing
    the requirement speaks of."""
    own, _, notes = _id_within(statement, strict=True)
    return own, notes


def _stem(own: str) -> str:
    return re.sub(r"[-_. ]?\d+[a-z]?$", "", own)


def _families(text: str) -> frozenset:
    """The ids a document tags its requirements with, though the ids do not say they are a requirement's.
    Each is written as a tag in one place only, and its stem is one the document uses for ids elsewhere
    ("IF-012: ..." at the start of a paragraph, an id column, "[IF-3] ...") or one that three such tags share
    ("(GW-1)", "(GW-2)", "(GW-3)"). "(ECU-1)" written once, or again and again, is a thing the document speaks of."""
    seen = Counter(x for m in _TAG_ANY.finditer(text) if (x := _own(m["own"])))
    once = [x for x, n in seen.items() if n == 1 and not _reqish(x)]
    stems = Counter(_stem(x) for x in once)
    used = set()                                                # stems of ids that stand where only an id can
    for line in text.split("\n"):
        cells = _cells(line)
        if cells is not None:
            own = _own(_plain(cells[0])) if cells and re.fullmatch(_OWN, _plain(cells[0])) else ""
        elif m := _ID_ALONE.match(line.strip()) or _TAG_FIRST.match(line):
            own = _own(m["own"])
        elif (m := _ID_LINE.match(line)) and _MODAL.search(m["text"]) and not _is_subject(line, m):
            own = _own(m["own"])
        else:
            own = ""
        if own and _stem(own) and not _stem(own)[0].isdigit():
            used.add(_stem(own))
    return frozenset(x for x in once if stems[_stem(x)] >= 3 or _stem(x) in used)


def _id_within(sentence: str, strict: bool = False, known: frozenset = frozenset()) -> tuple[str, str, list[str]]:
    """The document's own id written inside a statement: (the id or "", the statement's words, flags).
    It may be a tag "[REQ-77]", "(REQ-78)", "<REQ-79>", "[req 80]", "[REQ-81, REQ-82]", a label "Req ID: X-9",
    "Requirement ID X-9:", "ID X-9", a number in a tag at the start "[12345]", or, when it says it is a
    requirement's, the bare id at the start "REQ-83 The ..." or after a dash at the end "... - REQ-84".
    One at the start or the end is taken off the words; one in the middle stays, so that the words remain
    the document's, word for word. With several ids, the first is the statement's own.
    At the end of a statement a tag is as often a thing it speaks of ("... report to the unit (ECU-1)."), so
    there it must look like a requirement's id, be labelled, or be one of `known`: the ids the document tags
    its statements with (_families).
    `strict` (a requirement already in ESAM's form): a bare number in a tag needs three characters."""
    words = sentence
    labelled = lambda m: m.re is _LABEL_FIRST or bool(re.match(rf"\s*{_OPEN}?\s*{_LABEL}", m[0]))  # noqa: E731

    def sure(m, at_start: bool = False) -> bool:
        if not m or not _own(m["own"]):
            return False
        if m.re in (_BARE_FIRST, _BARE_LAST):
            return _reqish(m["own"])
        if m.re is _NUM_FIRST:
            return not strict or labelled(m) or len(m["own"]) >= 3
        return at_start or labelled(m) or _reqish(m["own"]) or _own(m["own"]) in known

    def ids_of(m) -> list[str]:
        more = m["more"] if "more" in m.re.groupindex and m["more"] else ""
        return [x for x in [_own(m["own"])] + [_own(t) for t in re.findall(_IN_TAG, more)] if x]

    first = _TAG_FIRST.match(words) or _NUM_FIRST.match(words) or _LABEL_FIRST.match(words) or _BARE_FIRST.match(words)
    last = _TAG_LAST.search(words) or _BARE_LAST.search(words)
    first = first if sure(first, True) else None
    last = last if sure(last) and not (first and last.start() < first.end()) else None
    middle = sorted((m for m in list(_TAG_ANY.finditer(words)) + list(_LABELLED.finditer(words))
                     if _own(m["own"]) and (labelled(m) or _reqish(m["own"]))
                     and not (first and m.start() < first.end()) and not (last and m.start() >= last.start())), key=lambda m: m.start())
    found = ([first] if first else []) + middle + ([last] if last else [])
    ids = list(dict.fromkeys(x for m in found for x in ids_of(m)))
    if not ids:
        return "", words, []
    own = ids[0]
    if first:
        words = words[first.end():]
    elif last and len(found) == 1:
        words = words[:last.start()].rstrip()
    elif last and (run := _TAGS_LAST.search(words)) and found[0].start() >= run.start():   # "... [REQ-94] [REQ-95]"
        words = words[:run.start()].rstrip()
    flags = [f"names other ids too ({', '.join(ids[1:])}): {own}, the first, was taken as its own"] if ids[1:] else []
    if not first and found[0] is last and not labelled(last) and not _reqish(own):
        flags.append(f"its id ({own}) does not say it is a requirement's: taken because the document uses such ids for other statements")
    return own, words, flags


def find(text: str, weak: bool = False) -> list[Statement]:
    """The requirements a document states in a layout ESAM does not read, each once (see find_all, which
    also says what was left out as a repeat)."""
    return find_all(text, weak)[0]


# ── One requirement, stated once ──────────────────────────────────────────────
# Documents repeat their requirements: in a summary and again in the body, in the body and again in a
# compliance or traceability table, in the table of contents, in a sentence that points back ("As stated in
# REQ-1, ..."). Each repeat would become a second requirement with the same words. `unique` keeps one.

_LEADERS = re.compile(r"\s*\.{3,}\s*\d*\s*$|\s*(?:\. ){3,}\.?\s*\d*\s*$")          # "........ 4": an entry of the contents
_POINTS_BACK = re.compile(r"^(?:as (?:stated|required|specified|defined|described|noted|given|set out|shown)?\s*(?:in|by|above|under|per)?"
                          r"|per|see|according to|in accordance with|in line with|following|to (?:meet|satisfy)|recall that|to repeat|again)\b")
_STRENGTH = {"table": 5, "numbered": 5, "heading": 4, "list": 3, "paragraph": 3, "prose": 2, "weak": 1}


def _key(text: str) -> str:
    """A statement's words with what does not change their meaning taken off: case, spacing, quotes and
    dashes of either kind, quotes and punctuation at its ends, contents leaders."""
    t = _LEADERS.sub("", _plain(text)).lower()
    t = t.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "\u00a0": " "}))
    return re.sub(r"\s+", " ", t).strip(" .;:,\"'")


def _shortened(a: str, b: str) -> bool:
    """Is one key the start of the other, as a table that quotes a requirement cuts it short ("The software shall hold…")?"""
    short, long = sorted((a.rstrip(" .…"), b.rstrip(" .…")), key=len)
    return len(short.split()) >= 4 and long.startswith(short)


def _restates(repeat: Statement, first: Statement) -> bool:
    """Does `repeat` only point back at `first`: "As stated in REQ-1, the software shall hold the brake."?
    Its words end with the other's, and what stands before them is a reference, not more of a requirement."""
    a, b = _key(repeat.text), _key(first.text)
    if repeat.own_id or len(b.split()) < 4 or a == b or not a.endswith(b):
        return False
    lead = a[:-len(b)].strip(" ,:")
    return bool(lead) and len(lead.split()) <= 8 and bool(_POINTS_BACK.match(lead))


def unique(found: list[Statement], existing: list[dict] = ()) -> tuple[list[Statement], list[dict]]:
    """(the statements, each requirement once; what was left out as a repeat: {"statement", "of", "why"}).
    `existing`: the requirements the document already has in ESAM's form ({"id", "text", "original_id"}).

    A statement is a repeat, and left out, when
      - it is an entry of the table of contents;
      - the document already has it in ESAM's form: the same words, or the same original id;
      - an earlier statement has the same id of the document's and the same words (or the words cut short);
      - an earlier statement has the same words and they do not both carry an id of their own;
      - it only points back at another statement ("As stated in REQ-1, ...").
    Of two that are the same, the one the document marks more clearly is kept (an id of its own, then a table
    or numbered paragraph over a list item over running text), with the attributes of both; `repeats` on it
    says where else it is stated.

    Kept apart and flagged, for an SE to settle: two statements that carry different ids, whatever their
    words; two with one id and different words; and the same words listed as a requirement in two different
    sections (the front axle's and the rear axle's), which may well be two requirements."""
    out: list[Statement] = []
    dropped: list[dict] = []
    known_text = {_key(e["text"]): e["id"] for e in existing}
    known_id = {str(e["original_id"]).lower(): e["id"] for e in existing if e.get("original_id")}
    numeric = lambda own: own.replace(".", "").replace(" ", "").isdigit()  # noqa: E731  a row or heading number starts again elsewhere

    by_id: dict[str, Statement] = {}            # the first statement under each id of the document's, and each wording
    by_key: dict[str, Statement] = {}
    pointing: list[Statement] = []              # kept statements that begin like a reference ("As stated in ...")
    gone: set[int] = set()

    def index(st: Statement) -> None:
        if st.own_id:
            by_id.setdefault(st.own_id.lower(), st)
        by_key.setdefault(_key(st.text), st)

    def settle(keep: Statement, lose: Statement, why: str) -> None:
        """`lose` repeats `keep`: one requirement, with what either says about it."""
        if id(lose) in kept_ids:                                                # the later one is the better: it takes the place
            gone.add(id(lose))
            kept_ids.discard(id(lose))
            for table in (by_id, by_key):
                for k in [k for k, v in table.items() if v is lose]:
                    table[k] = keep
            out.append(keep)
            kept_ids.add(id(keep))
        for k, v in lose.attrs.items():
            if v and not keep.attrs.get(k):
                keep.attrs[k] = v
        keep.own_id = keep.own_id or lose.own_id
        keep.repeats += [{"line": lose.line, "layout": lose.layout}] + lose.repeats
        dropped.append({"statement": lose, "of": keep, "why": why})
        index(keep)

    def both(a: Statement, b: Statement, say) -> None:
        a.flags.append(say(a, b))
        b.flags.append(say(b, a))
        out.append(b)
        kept_ids.add(id(b))
        index(b)

    kept_ids: set[int] = set()

    for st in found:
        key = _key(st.text)
        if _LEADERS.search(st.text):
            dropped.append({"statement": st, "of": None, "why": "an entry of the table of contents"})
            continue
        if key in known_text or (st.own_id and st.own_id.lower() in known_id):
            dropped.append({"statement": st, "of": known_text.get(key) or known_id[st.own_id.lower()],
                            "why": "already a requirement of this document" if key in known_text
                            else f"already a requirement of this document (original id {st.own_id}), there with other words"})
            continue
        twin = by_id.get(st.own_id.lower()) if st.own_id else None
        if twin is not None:                                                    # one id, twice
            if _key(twin.text) == key or (_shortened(_key(twin.text), key) and not numeric(st.own_id)):
                keep, lose = (twin, st) if len(_key(twin.text)) >= len(key) else (st, twin)      # the full words, not the cut ones
                settle(keep, lose, f"{lose.own_id} is stated again" + ("" if _key(twin.text) == key else ", cut short"))
            elif numeric(st.own_id):
                out.append(st)
                kept_ids.add(id(st))
                index(st)
            else:
                both(twin, st, lambda a, b: f"the document uses {a.own_id} for two different statements (also line {b.line}): check which is meant")
            continue
        same = by_key.get(key)
        if same is not None:                                                    # one wording, twice
            listed = {"list", "paragraph", "table"}
            if same.own_id and st.own_id:
                both(same, st, lambda a, b: f"same wording as {b.own_id} (line {b.line}): one requirement or two?")
            elif (same.section != st.section and {same.layout, st.layout} <= listed
                    and (same.layout == "table") == (st.layout == "table")):
                both(same, st, lambda a, b: f"same wording as line {b.line} ({b.section or 'no section'}): one requirement or two?")
            else:
                better = (bool(st.own_id), _STRENGTH.get(st.layout, 0)) > (bool(same.own_id), _STRENGTH.get(same.layout, 0))
                settle(*((st, same) if better else (same, st)), "the same words are stated again")
            continue
        if not st.own_id and _POINTS_BACK.match(key):                           # "As stated in REQ-1, the software shall ..."
            back = next((k for k in out if id(k) not in gone and _restates(st, k)), None)
            if back is not None:
                settle(back, st, "it points back at a requirement stated elsewhere")
                continue
            pointing.append(st)
        for k in [k for k in pointing if k is not st and _restates(k, st)]:     # the sentence that points came first
            pointing.remove(k)
            gone.add(id(k))
            st.repeats += [{"line": k.line, "layout": k.layout}]
            dropped.append({"statement": k, "of": st, "why": "it points back at a requirement stated elsewhere"})
        out.append(st)
        kept_ids.add(id(st))
        index(st)
    out = sorted((st for st in out if id(st) not in gone), key=lambda st: st.line)     # numbered in the document's order
    return out, dropped


def find_all(text: str, weak: bool = False) -> tuple[list[Statement], list[dict]]:
    """The requirement statements of a document that are not already in ESAM's form, in document order.
    `layout` says how each was found, which is also how sure it is that it is a requirement:

        table     a row of a requirements table (with or without a heading row), or a small table per requirement
        numbered  a paragraph that carries the document's own id or number: at its start ("REQ-012: ...",
                  "3.2.1 ...", "Requirement 12: ..."), at its end ("... [REQ-77]"), or alone on the line above
        heading   the one 'shall' sentence under a numbered heading ("### 3.2.1 Brake hold")
        list      a 'shall' sentence that is a list item, in a section whose heading (or a heading above it)
                  speaks of requirements
        paragraph a 'shall' sentence of a paragraph, in such a section
        prose     a 'shall' sentence anywhere else: often a design rule or an explanation
        weak      (only with weak=True) a sentence in running text that says must, should, is required to,
                  needs to ... : it may be a requirement; an SE has to say so
    """
    lines = text.split("\n")
    found: list[Statement] = []
    known = _families(text)
    within = lambda x: _id_within(x, known=known)  # noqa: E731
    section, i = "", 0
    under: list[int] = []                                           # for each statement found, which heading it is under
    headings = 0
    path: dict[int, str] = {}                                       # heading level -> its title, for the headings above here
    stated = lambda: any("requirement" in t.lower() for t in path.values())  # noqa: E731

    def paragraph_end(k: int) -> int:
        k += 1
        while k < len(lines) and lines[k].strip() and not _HEADING.match(lines[k]) and _cells(lines[k]) is None \
                and not _BULLET.match(lines[k]) and not lines[k].lstrip().startswith(">"):
            k += 1
        return k

    def blank_from(k: int) -> int:
        while k < len(lines) and not lines[k].strip():
            k += 1
        return k

    def ids_stand_below(k: int) -> bool:
        """Line k is an id alone, under a statement with none. Is it that statement's? Yes when the run of
        statement, id, statement, id ... from here ends on an id; when it ends on a statement, the ids stand above."""
        while True:
            n = blank_from(k + 1)
            if n >= len(lines) or _HEADING.match(lines[n]) or _cells(lines[n]) is not None or trace.requirement_line(lines[n]) \
                    or _id_only(lines[n]):
                return True
            end = paragraph_end(n)
            below = _BULLET.sub("", " ".join(x.strip() for x in lines[n:end]))
            if not _MODAL.search(below) or _ID_LINE.match(below) or within(below)[0]:
                return True
            k = blank_from(end)
            if k >= len(lines) or not _id_only(lines[k]):
                return False

    def identified(own: str, body: str, start: int, end: int) -> int:
        """A statement the document marks with its own id; its attribute paragraphs come with it."""
        attrs, after = _attributes_below(lines, end)
        found.append(Statement(_plain(body), start + 1, after - 1, section, "numbered", own.strip("[]").rstrip(".:"), attrs,
                               _modal_flag(body)))
        return after

    while i < len(lines):
        line = lines[i]
        under += [headings] * (len(found) - len(under))
        if m := _HEADING.match(line):
            section, headings = m["title"].strip(), headings + 1
            path = {k: t for k, t in path.items() if k < len(m[1]) and k > 1} | {len(m[1]): section}   # not the title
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
            found += _from_table(lines, start, i, section, known)
        else:                                                       # a paragraph or a list item, up to the next blank line
            start, item = i, bool(_BULLET.match(line))
            i = paragraph_end(i)
            body = " ".join(x.strip() for x in lines[start:i])
            m = _WORD_ID.match(body) or _ID_LINE.match(body)                        # "REQ-012: ...", "Requirement 12: ..."
            if m and _is_subject(body, m):                                          # "ECU-1 shall hold ...": not an id, its subject
                m = None
            if m:
                if _MODAL.search(m["text"]):
                    i = identified(m["own"], m["text"], start, i)
                continue
            if m := _ID_ALONE.match(body):                                          # the id on a line of its own, the text below
                k = i
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and k - i <= 1 and not _HEADING.match(lines[k]) and _cells(lines[k]) is None \
                        and not trace.requirement_line(lines[k]):
                    end = paragraph_end(k)
                    below = _BULLET.sub("", " ".join(x.strip() for x in lines[k:end]))
                    if _MODAL.search(below) and not _ID_LINE.match(below):
                        i = identified(m["own"], below, start, end)
                continue
            body = _BULLET.sub("", body)
            number = _heading_id(section)
            # Sentence by sentence. A fragment that is only an id ("... shall beep. [REQ-77]") is the id of the sentence before it.
            parts: list[list] = []
            for x in _SENTENCE_END.split(body):
                if (only := _id_only(x)) and parts and not parts[-1][1] and (
                        _reqish(only) or only in known or re.match(rf"^\**\s*{_OPEN}?\s*{_LABEL}\S", x.strip())):
                    parts[-1][1] = only
                elif _TAGS_ONLY.match(x) and parts and not parts[-1][1]:    # "... shall beep. [REQ-94] [REQ-95]"
                    parts[-1][0] += " " + x.strip()
                elif x.strip():
                    parts.append([x, ""])
            # One id for a paragraph of several sentences, at its start or its end: it is the paragraph's.
            with_id = [n for n, (x, tag) in enumerate(parts) if tag or within(x)[0]]
            if len(parts) > 1 and len(with_id) == 1 and with_id[0] in (0, len(parts) - 1):
                n = with_id[0]
                x, tag = parts[n]
                own, words, flags = within(x)
                at_start = n == 0 and not tag and words != x and x.endswith(words)
                at_end = n == len(parts) - 1 and (bool(tag) or (words != x and x.startswith(words)))
                own = own or tag
                named = _reqish(own) or bool(re.search(rf"{_LABEL}{re.escape(own)}", body))
                if not flags and (at_start or (at_end and named)):
                    said = [k for k, (y, _) in enumerate(parts) if _MODAL.search(words if k == n else y)]
                    if len(said) > 1:                           # several 'shall' sentences under one id: one requirement
                        i = identified(own, " ".join(words if k == n else y for k, (y, _) in enumerate(parts)).strip(), start, i)
                        continue
                    if len(said) == 1 and said[0] != n and words.strip():   # the id is on another sentence than the 'shall'
                        parts[n] = [words, ""]
                        parts[said[0]][1] = own
            made: list[Statement] = []
            unmarked = sum(1 for x, tag in parts if _SHALL.search(x) and _a_sentence(x) and not tag and not within(x)[0])
            for x, tag in parts:
                own, words, flags = within(x)
                own = own or tag
                if own and _MODAL.search(words):                # the document gives it an id of its own
                    made.append(Statement(_plain(words), start + 1, i - 1, section, "numbered", own, flags=_modal_flag(words) + flags))
                elif _SHALL.search(x) and _a_sentence(x):
                    # a numbered heading with one requirement under it gives that requirement its number
                    made.append(Statement(_plain(x), start + 1, i - 1, section, ("list" if item else "paragraph") if stated() else "prose",
                                          number if unmarked == 1 else "", flags=_modal_flag(x)))
                elif weak and (w := _WEAK.match(x.strip())) and len(x.split()) >= 4:
                    made.append(Statement(_plain(x), start + 1, i - 1, section, "weak",
                                          flags=[f"says '{w[1].lower()}', not 'shall': a requirement only if you say so"]))
            marked = [st for st in made if st.layout != "weak"]
            if len(marked) == 1:
                st, k = marked[0], i
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if st.layout != "numbered" and k < len(lines) and k - i <= 1 and (below := _id_only(lines[k])) \
                        and (re.match(rf"^\**\s*{_LABEL}\S", lines[k].strip())          # "ID: REQ-12" on the line below
                             or ((_reqish(below) or re.match(rf"^\**\s*{_OPEN}", lines[k].strip()))
                                 and ids_stand_below(k))):                              # "[REQ-12]" below each statement
                    st.layout, st.own_id, i = "numbered", below, k + 1
                if st.layout == "numbered":                     # its attribute paragraphs come with it
                    st.attrs, i = _attributes_below(lines, i)
                    st.after = i - 1
            found += made
    under += [headings] * (len(found) - len(under))
    stated = Counter(h for h, st in zip(under, found) if st.layout != "weak")       # counted once: a document has thousands
    alone = {h for h, n in stated.items() if n == 1}
    for h, st in zip(under, found):                                 # the heading's number is the id of the one statement under it
        if st.layout in ("prose", "list", "paragraph") and st.own_id:
            if h in alone:
                st.layout = "heading"
            else:
                st.own_id = ""
    existing = [{"id": v.props["id"], "text": v.props["text"], "original_id": v.props.get("original_id")}
                for v in trace.read_requirements(text, "", "", doc_type="srs").vertices]
    exact = {_plain(e["text"]) for e in existing}                   # the source of a line already in ESAM's form: not a repeat, the same statement
    return unique([st for st in found if st.text not in exact], existing)


def _is_subject(body: str, m) -> bool:
    """`m` read an id at the start of `body`. Is it the subject of the sentence instead ("ECU-1 shall hold the
    brake", "REQ-5 shall be superseded")? Yes when the verb follows it directly, with nothing to set it apart."""
    return not re.search(r"[:.)\]—–-]", body[m.end("own"):m.start("text")]) and bool(re.match(r"(?i)(?:shall|must|will|is|are)\b", m["text"]))


def _row_statement(text: str, own: str, n: int, end: int, section: str, attrs: dict, known: frozenset = frozenset()) -> Statement:
    flags: list[str] = []
    if not own.strip("[] "):                                      # no id cell: the id may be written in the requirement itself
        if (m := _ID_LINE.match(text)) and _own(m["own"]) and _MODAL.search(m["text"]) and not _is_subject(text, m):
            own, text = _own(m["own"]), m["text"]
        else:
            own, text, flags = _id_within(text, known=known)
    return Statement(text, n + 1, end - 1, section, "table", own.strip("[]"), attrs, _modal_flag(text) + flags)


def _table_attrs(get) -> dict:
    """`get(names) -> the cell under (or beside) one of these labels`, as an attribute line's parts."""
    attrs = {}
    if v := get(_TABLE_SAFETY):
        attrs["Safety"] = v
    if v := get(_TABLE_VERIFY):
        attrs["Verification"] = _method(v)
    if (v := get(_TABLE_TRACE)) and trace._ID.search(v):          # only ids ESAM can follow; others stay in the table
        attrs["Traces to"] = ", ".join(dict.fromkeys(trace._ID.findall(v)))
    return attrs


def _from_table(lines: list[str], start: int, end: int, section: str, known: frozenset = frozenset()) -> list[Statement]:
    rows = [(n, _cells(lines[n])) for n in range(start, end)]
    rows = [(n, c) for n, c in rows if not _is_rule(c)]
    if not rows:
        return []
    label = lambda c: re.sub(r"[*_`:]", "", c).strip().lower()  # noqa: E731
    plain = lambda c, k: _plain(c[k]) if k is not None and k < len(c) else ""  # noqa: E731

    # One small table per requirement: labels down the first column ("ID | BRK-9", "Requirement | The ... shall ...").
    if all(len(c) == 2 for _, c in rows):
        beside = {label(c[0]): _plain(c[1]) for _, c in rows}
        get = lambda names: next((v for k, v in beside.items() if k in names), "")  # noqa: E731
        text = get(_TABLE_TEXT)
        if text and _MODAL.search(text) and len(beside) == len(rows) and not (set(beside) - _TABLE_TEXT - _TABLE_ID
                                                                               - _TABLE_VERIFY - _TABLE_TRACE - _TABLE_SAFETY
                                                                               and not get(_TABLE_ID)):
            return [_row_statement(text, get(_TABLE_ID), rows[0][0], end, section, _table_attrs(get), known)]

    head = [label(c) for c in rows[0][1]]
    col = lambda names: next((k for k, h in enumerate(head) if h in names), None)  # noqa: E731
    text_col, id_col = col(_TABLE_TEXT), col(_TABLE_ID)
    if text_col is not None:
        body = [(n, c) for n, c in rows[1:] if text_col < len(c) and c[text_col].strip()]
        if id_col is None and body:                             # a column of ids under a heading ESAM does not know ("Tag", "Key")
            id_col = next((k for k in range(min(len(c) for _, c in body)) if k != text_col
                           and all(re.fullmatch(_OWN, _plain(c[k])) and _own(_plain(c[k])) for _, c in body)), None)
            if id_col is not None and not all(_MODAL.search(c[text_col]) for _, c in body):
                return []
        if id_col is None and not all(_MODAL.search(c[text_col]) for _, c in body):
            return []                                               # a table with a Description column, not a requirements table
        return [_row_statement(plain(c, text_col), plain(c, id_col), n, end, section,
                               _table_attrs(lambda names: plain(c, col(names))), known)
                for n, c in body if id_col is not None or _MODAL.search(plain(c, text_col))]

    # No heading row: a table every row of which is "its own id | a requirement sentence".
    width = min(len(c) for _, c in rows)
    is_id = lambda v: bool(re.fullmatch(rf"{_OWN}|{_NUMBER}", _plain(v)))  # noqa: E731
    id_col = next((k for k in range(width) if all(is_id(c[k]) for _, c in rows)), None)
    text_col = next((k for k in range(width) if k != id_col and all(_MODAL.search(c[k]) for _, c in rows)), None)
    if id_col is None or text_col is None:
        return []
    return [_row_statement(plain(c, text_col), plain(c, id_col), n, end, section, {}, known) for n, c in rows]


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
    for st in statements:                                           # ... and ESAM ids of another document
        if st.id or not trace._REQUIREMENT.match(st.own_id or ""):
            continue
        other, st.own_id = st.own_id, ""
        if trace.level_above(level, rules) and trace.level_of_id(other, rules) == trace.level_above(level, rules):
            traced = [x for x in (st.attrs.get("Traces to") or "").split(", ") if x]
            st.attrs["Traces to"] = ", ".join(dict.fromkeys(traced + [other]))
            st.flags.append(f"is marked with {other}, a requirement of the level above: taken as the one it traces to, not as its own id")
        else:
            st.flags.append(f"is marked with {other}, which is another document's requirement id: not taken as its own id")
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
    out += repeats_section(result.get("repeats") or [])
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


def repeats_section(repeats: list[dict]) -> list[str]:
    """For a report: the statements that were not drafted because the document states them elsewhere."""
    if not repeats:
        return []
    esc = lambda s: str(s).replace("|", "\\|")  # noqa: E731
    return ["", "## Stated more than once", "",
            f"{len(repeats)} statement(s) repeat a requirement the document states elsewhere (a summary, a table that lists "
            "the requirements again, the contents, a sentence that points back). Each requirement was taken once; these "
            "were not made into a second one. If one of them is a requirement of its own, give it its own wording or id.", "",
            "| Line | Found as | Original id | Why it was not taken | The requirement it repeats | Text |", "|---|---|---|---|---|---|"] + [
            f"| {x['line']} | {x['found_as']} | {esc(x['original_id']) or '—'} | {esc(x['why'])} | {esc(x['same_as']) or '—'} | {esc(x['text'])} |"
            for x in repeats[:500]] + ([f"", f"… and {len(repeats) - 500} more."] if len(repeats) > 500 else [])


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
                rules: dict | None = None, before: dict | None = None, weak: bool = False) -> dict:
    """Draft the requirement lines for a document. `entry` is its baseline entry (id, type, revision).
    `choose(statement) -> bool` lets an SE leave statements out. `weak` also finds sentences that only
    look like requirements (find). Nothing is written.

    Returns {"document", "type", "level", "statements", "left_out", "repeats": statements left out because
    they state a requirement the document states elsewhere (unique), "already": requirements already in
    ESAM's form, "text": the candidate, "revision", "revision_written", "problems": from check()}."""
    rules = rules or trace.classification_rules()
    doc_type = (entry.get("type") or entry["id"].split("-")[0]).lower()
    already = [v.props["id"] for v in trace.read_requirements(text, entry["id"], entry.get("attached_to", ""), rules, doc_type).vertices] \
        if trace.level_of_document(doc_type, rules) else []
    found, repeats = find_all(text, weak)
    if trace.level_of_document(doc_type, rules) is None and found:
        number(found, entry["id"], doc_type, taken, rules)             # raises: says why this type has none
    kept = [st for st in found if choose is None or choose(st)]
    left = [st for st in found if st not in kept]
    number(kept, entry["id"], doc_type, set(taken) | set(already), rules, before) if kept else None
    new_rev = revision or next_revision(entry.get("revision", ""))
    out, changed = build(text, kept, entry.get("revision", ""), new_rev) if kept else (text, None)
    stated_again = [{"line": d["statement"].line, "section": d["statement"].section, "text": d["statement"].text,
                     "original_id": d["statement"].own_id, "found_as": d["statement"].layout, "why": d["why"],
                     "same_as": d["of"] if isinstance(d["of"], str) else (d["of"].id or f"line {d['of'].line}") if d["of"] else "",
                     "same_as_line": d["of"].line if isinstance(d["of"], Statement) else None} for d in repeats]
    return {"document": entry["id"], "type": doc_type, "level": trace.level_of_document(doc_type, rules), "statements": kept,
            "left_out": left, "already": already, "repeats": stated_again, "text": out, "revision": new_rev, "revision_written": changed is not None,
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
