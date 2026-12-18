"""
The recommendation on an incoming document: INGEST or DO NOT INGEST, decided
by rules from what the deterministic checks found, not by a chat model.

The approval task stated the rules and a model applied them, and it misread
them: it refused a test description whose four test cases all MATCHED, once
because other requirements were still untested and once because the DID's
section headings were missing, neither of which the rules count. Now the
model writes the approval request and compares each test case's pass
criteria with its requirement (MATCHES, STRICTER, WEAKER, UNCLEAR); the code
below decides.

The rules (unchanged in substance from the approval task):

  * The ontology check must pass: an error there means the document cannot
    enter the baseline as it stands.
  * A test description (STD): no test case may be WEAKER than a requirement
    it verifies.
  * A requirement document (SRS, SSDD): every requirement must be a single
    testable 'shall', in the right document, with an id of that document,
    stated once.
  * Every type: nothing the review finds may make the baseline or the graph
    wrong once it is in: a name the baseline does not have, a section that
    requirements cite and this revision no longer has, an interface the
    baseline says this document defines and it does not, duplicate ids, an
    empty document.

What does not stop a document, and is listed for the SE as a note: other
requirements still untested, the DID's paragraphs with no heading of their
own (a document may be in developer format), references to documents or
requirements not ingested yet (they link once those are), a failed test in a
test report (the report is a fact), and a software requirement with no
system requirement above it (see ORPHANS_BLOCK). Each review issue has a rule below
(_RULES). An issue with none is listed for the SE to decide and stops the
recommendation, so a new kind of issue is never passed over silently.

A software requirement with no system requirement above it (without_parent)
is a note, not a stop: documents arrive with traces unwritten or written in a
way ESAM does not read, and the SE traces them after the ingest with `traces
suggest` (esamkit/trace_suggestions.py), which needs them in the graph.
ORPHANS_BLOCK = True makes them stop it again.
"""

from __future__ import annotations

import re

INGEST, DO_NOT_INGEST = "INGEST", "DO NOT INGEST"
VERDICTS = ("MATCHES", "STRICTER", "WEAKER", "UNCLEAR")

# A software requirement with no system requirement above it: noted, and traced after the ingest with
# `traces suggest` (crew/traces_admin.py). True makes it stop the ingest.
ORPHANS_BLOCK = False

BLOCKS, NOTE = "blocks", "note"

# (rule, what an issue says). First match wins. The text after "X: " is matched, X being the id it is about.
_RULES: list[tuple[str, str, str]] = [
    # Requirement documents (SRS, SSDD)
    (BLOCKS, r"holds \w+ requirements only, but|states \w+ requirements, but", "a requirement is in the wrong document"),
    (BLOCKS, r"not a requirement id of this document", "a requirement id is not one of this document's"),
    (BLOCKS, r"requirement id used twice", "a requirement id is used twice"),
    (BLOCKS, r"already specified in", "a requirement is already specified in another document"),
    (BLOCKS, r"no 'shall'", "a requirement is not a 'shall' statement, so it cannot be tested"),
    (BLOCKS, r"another (system|software) requirement\. A trace joins", "a requirement traces to one at its own level"),
    (BLOCKS, r"^no requirement lines", "the SRS states no requirement ESAM can read"),
    (BLOCKS, r"written in another layout .* and are not read as requirements", "requirements are written in a layout ESAM does not read"),
    ("orphan", r"a software requirement sits one level below a system requirement, but none",
     "a software requirement has no system requirement above it (`traces suggest` after the ingest)"),
    (NOTE, r"the id has no \w+- marker", "an id has no level marker (it is read at the document's level)"),
    (NOTE, r"Level: .* is not 'system' or 'software'", "a Level: line has an unknown value (the document type gives the level)"),
    (NOTE, r"traces to \S+, which is not a requirement in this document or the graph", "a trace names a requirement not ingested yet"),
    (NOTE, r"traces to \S+( §\S+)?, but \S+ is not a document in the baseline", "a requirement cites a document not ingested yet"),
    (NOTE, r"Check that this is the document meant", "a requirement cites a document of another part of the vehicle"),
    # Test descriptions (STD)
    (BLOCKS, r"test case id used twice", "a test case id is used twice"),
    (NOTE, r"no Verifies: line", "a test case says nothing it verifies (`tests suggest` after the ingest)"),
    (NOTE, r"cites \S+, which is not a requirement in the graph", "a test case or the text cites a requirement not in the graph"),
    (NOTE, r"no Method: line", "a test case has no Method: line"),
    (NOTE, r"no Pass criteria: line", "a test case has no Pass criteria: line, so it cannot be compared with its requirement"),
    # Every type
    (BLOCKS, r"almost no text under its title", "the document is almost empty"),
    (BLOCKS, r"^names \S+, which is not in the vehicle baseline", "the document names a system, subsystem or function the baseline does not have"),
    (BLOCKS, r"was derived from §\S+ of this document, and this revision has no section", "a section that requirements were derived from is gone"),
    (BLOCKS, r"^the baseline says .* as defined in this document, but the text does not mention it", "an interface the baseline says this document defines is not in it"),
    (NOTE, r"^no section headings", "the document has no section headings (it cannot be cited by section)"),
    (NOTE, r"^refers to \S+, which is not a document in the baseline", "the document refers to a document not ingested yet"),
    (NOTE, r"^the baseline has no interface from or to", "the baseline has no interface for the ICD's owner yet"),
    # Test reports (STR)
    (BLOCKS, r"^no test results found", "the test report states no result ESAM can read"),
    (NOTE, r"reports a result for \S+, which no test description", "a result is reported for a test case no STD defines"),
    (NOTE, r"reported with more than one result", "a test case is reported with more than one result"),
]
_COMPILED = [(rule, re.compile(pattern), what) for rule, pattern, what in _RULES]
_ABOUT = re.compile(r"^([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+):\s+")


def classify(issue: str) -> tuple[str, str]:
    """(rule, what) for one review issue: rule is "blocks", "note", "orphan" or "unknown"."""
    text = _ABOUT.sub("", issue, count=1)
    for rule, pattern, what in _COMPILED:
        if pattern.search(text):
            return rule, what
    return "unknown", "an issue ESAM has no rule for"


_TC = re.compile(r"\b(TC-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b")
_VERDICT = re.compile(r"\b(" + "|".join(VERDICTS) + r")\b")


def verdicts_from(text: str, test_cases: list[str]) -> dict[str, str]:
    """Each test case's verdict, read from the model's review: the verdict word on the
    line (or table row) that names the test case. A test case named with two different
    verdicts gets the weakest; one with none is UNCLEAR."""
    order = {v: i for i, v in enumerate(("WEAKER", "UNCLEAR", "MATCHES", "STRICTER"))}
    found: dict[str, set[str]] = {}
    for line in (text or "").splitlines():
        cases = [t for t in _TC.findall(line) if t in test_cases]
        words = _VERDICT.findall(line.upper())
        if len(set(cases)) == 1 and words:
            found.setdefault(cases[0], set()).update(words)
    return {t: min(found.get(t) or {"UNCLEAR"}, key=order.__getitem__) for t in test_cases}


def decide(ontology: dict, review: dict, verdicts: dict[str, str] | None = None,
           orphans_block: bool | None = None) -> dict:
    """The recommendation, with what stops it and what the SE should still know.

    `ontology`: esamkit.intake.ontology_check(); `review`: esamkit.intake.review_document();
    `verdicts`: test case -> MATCHES | STRICTER | WEAKER | UNCLEAR, for a test description."""
    orphans_block = ORPHANS_BLOCK if orphans_block is None else orphans_block
    blocks: list[str] = []
    notes: list[str] = []
    decide_: list[str] = []                     # for the SE: issues with no rule

    for f in ontology.get("findings") or []:
        if f.get("level") == "error":
            blocks.append(f"ontology: {f.get('message', f)}")
    if not ontology.get("ok", True) and not blocks:
        blocks.append("ontology: the check did not pass")
    for f in ontology.get("findings") or []:
        if f.get("level") != "error":
            notes.append(f"ontology ({f.get('level', 'note')}): {f.get('message', f)}")

    grouped: dict[tuple[str, str], list[str]] = {}
    for issue in review.get("issues") or []:
        rule, what = classify(issue)
        if rule == "orphan":
            rule = BLOCKS if orphans_block else NOTE
        grouped.setdefault((rule, what), []).append(issue)
    for (rule, what), issues in grouped.items():
        ids = [m[1] for i in issues if (m := _ABOUT.match(i))]
        if rule == "unknown":
            decide_ += issues                                   # word for word: no rule says what they mean
        elif ids:
            (blocks if rule == BLOCKS else notes).append(f"{what}: {', '.join(ids[:8])}{' …' if len(ids) > 8 else ''}")
        else:
            (blocks if rule == BLOCKS else notes).extend(issues)   # the issue says what it names

    if review.get("type") == "std":
        cases = [c["id"] for c in review.get("test_cases") or []]
        verdicts = {t: (verdicts or {}).get(t, "UNCLEAR") for t in cases}
        weaker = [t for t, v in verdicts.items() if v == "WEAKER"]
        unclear = [t for t, v in verdicts.items() if v == "UNCLEAR"]
        if weaker:
            blocks.append("a test case's pass criteria are WEAKER than the requirement it verifies: " + ", ".join(weaker))
        if unclear:
            notes.append("the comparison of pass criteria with the requirement is UNCLEAR (the SE compares them): "
                         + ", ".join(unclear))
        if review.get("still_untested"):
            notes.append(f"{len(review['still_untested'])} requirement(s) of the subsystem are still untested after this "
                         "document: " + ", ".join(review["still_untested"][:8]) + (" …" if len(review["still_untested"]) > 8 else ""))
    if review.get("type") == "str" and review.get("requirements_with_a_failed_test"):
        notes.append("the report leaves these requirements with a failed test: "
                     + ", ".join(review["requirements_with_a_failed_test"]))
    missing = [x for spec in review.get("specification") or [] for x in spec.get("not_found") or []]
    if missing:
        notes.append(f"{len(missing)} paragraph(s) of the data item description have no heading of their own (advice, "
                     "not a defect: a document may be in developer format)")

    return {"recommendation": DO_NOT_INGEST if blocks or decide_ else INGEST, "blocks": blocks,
            "se_decides": decide_, "notes": notes, "verdicts": verdicts if review.get("type") == "std" else {}}


def render(decision: dict) -> str:
    """The recommendation section ESAM adds to the approval request."""
    d = decision
    lines = ["## Recommendation", "",
             "Decided by ESAM's rules from the checks above (esamkit/recommendation.py), not by the model."]
    if d["verdicts"]:
        lines += ["", "Pass criteria against requirement, as the reviewer compared them: "
                  + ", ".join(f"{t} {v}" for t, v in d["verdicts"].items()) + "."]
    if d["blocks"]:
        lines += ["", "What stops it:"] + [f"- {x}" for x in d["blocks"]]
    if d["se_decides"]:
        lines += ["", "Issues ESAM has no rule for (the SE decides whether each stops it):"] + [f"- {x}" for x in d["se_decides"]]
    if d["notes"]:
        lines += ["", "For the SE, not stopping it:"] + [f"- {x}" for x in d["notes"]]
    lines += ["", f"RECOMMENDATION: {d['recommendation']}"]
    return "\n".join(lines)


_MODEL_LINE = re.compile(r"^\W*RECOMMENDATION\W*:.*$", re.I | re.M)


_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*?)\n\s*```\s*$", re.S)


def unwrapped(text: str) -> str:
    """A model's answer without the code block (```markdown ... ```) it sometimes puts the whole of it in,
    which would show it as code. A block inside the answer is left alone."""
    text = text or ""
    m = _FENCE.match(text)
    return m[1] if m else text


def without_model_recommendation(text: str) -> str:
    """The model's approval request, unwrapped, with any recommendation line of its own taken out."""
    return re.sub(r"\n{3,}", "\n\n", _MODEL_LINE.sub("", unwrapped(text))).rstrip()
