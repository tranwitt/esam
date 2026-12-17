"""
Document intake: from "a document arrived" to "it is in the baseline and verified".

Pipeline A of the crew calls these steps through its tools. Every step is
deterministic: the agents explain the results, they do not decide them.

  receive                            convert a Word file or picture to markdown, once
  A1 read_header + ontology_check    what the document says it is; does the ontology allow it
  A2 review_document                 what it contains, compared with the graph
     ── an SE approves or rejects ──
  A3 ingest                          copy it in, add the baseline line, embed, reload the graph
  A4 verify_ingestion + health_diff  is it stored and findable; what the health report gained or lost

The baseline line is appended to the YAML as text, so the file's comments and
layout survive, and `undo` removes exactly that line. The file as delivered is
kept in data/documents/originals/.
"""

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .baseline import load_baseline
from .config import Settings, settings as default_settings
from .embedders.base import Embedder
from .graphstores.base import GraphStore
from .ingest import ingest_file, make_chunks
from .diagram_baseline import DiagramBaselineError
from .ontology import Ontology, check_baseline, default_ontology, find_node, part_sets
from .readers import PICTURES, convert
from .traceability import (_DOC_REF, _ID, LEVELS, classification_rules, flow_links, id_for, id_parts, level_above,
                           level_of_document, load_traceability, read_requirements, read_test_cases, shall_subject, stated_in,
                           without_parent)
from .vectorstores.base import VectorStore

_TITLE = re.compile(r"^#\s+(?P<id>[A-Z]+-[A-Z0-9]+-\d{3})\s*(?:[—–:-]\s*|\s+)(?P<name>.+?)\s*$")     # "# SRS-BRK-001 — name"; ":" or a space also separate
_SECTION = re.compile(r"^#{2,3}\s+(?P<title>.+?)\s*$")


_OWNER_COLUMNS = ("subsystem", "system", "variant", "vehicle", "attached to", "attached_to")
_REQ_ID = re.compile(r"^((SYS|SW)-)?(SRS|SSDD)-[A-Z0-9]+-(?:0[1-9]\d|[1-9]\d{2,4})$")  # a requirement id
ORIGINALS = "originals"


def diagram_baseline_mode(s: Settings = default_settings, override: str | None = None) -> str:
    from .diagram_baseline import mode_of
    return mode_of(s, override)


def baseline_proposal(pictures: list, s: Settings, document: str) -> dict:
    from .diagram_baseline import for_document
    return for_document(pictures, s, document)


def apply_baseline_proposal(proposal: dict, baseline_yaml: Path) -> dict:
    from .diagram_baseline import apply
    return apply(proposal, baseline_yaml)


def revert_baseline_additions(record: dict | None, baseline_yaml: Path) -> dict:
    from .diagram_baseline import revert
    return revert(record, baseline_yaml)  # originals/: Word and picture files as delivered


# ── Before A1: whatever arrived becomes markdown ─────────────────────────────

def receive(path: Path, incoming: Path, s: Settings = default_settings, overrides: dict | None = None,
            diagram_baseline: str | None = None, convert_requirements: bool | None = None,
            convert_candidates: bool | None = None) -> dict:
    """Read an arriving file and put its markdown in `incoming/<ID>.md`. A file
    that was not markdown is also kept as it came, in `incoming/original/`.
    `overrides` are fields the SE supplies (id, name, type, revision,
    attached_to) for what the document does not state; a picture needs at least id.

    With `diagram_baseline` "propose" or "apply", the systems and subsystems the
    pictures show that the baseline lacks are returned as "baseline_proposal" and
    saved as `incoming/baseline_proposal.json`. Nothing is changed here.

    Requirements the document states in a layout ESAM does not read (a table, numbered
    paragraphs, its own ids) are converted to ESAM's form (`convert_stated_requirements`)
    unless `convert_requirements` is False or ESAM_CONVERT_REQUIREMENTS=0; what was done
    is returned as "requirement_conversion" and the review is of the converted text.

    Returns {"entry", "document", "original", "conversion", "diagram_baseline", "baseline_proposal",
    "requirement_conversion"}; entry has no "id" when the document does not say what it is."""
    overrides = overrides or {}
    title = None
    if path.suffix.lower() in PICTURES and overrides.get("id"):
        title = f"{overrides['id']} — {overrides.get('name') or path.stem}"
    conv = convert(path, s, diagrams=True, title=title)
    entry = {**read_header(conv.text), **overrides}
    mode = diagram_baseline_mode(s, diagram_baseline)
    out = {"entry": entry, "document": None, "original": None, "conversion": None,
           "diagram_baseline": mode, "baseline_proposal": None, "requirement_conversion": None}
    if not entry.get("id"):
        return out
    entry["file"] = f"{entry['id']}.md"
    incoming.mkdir(parents=True, exist_ok=True)
    if conv.changed:
        (incoming / entry["file"]).write_text(conv.text)
        (incoming / "original").mkdir(exist_ok=True)
        shutil.copy2(path, incoming / "original" / path.name)
        out["original"] = f"{incoming.name}/original/{path.name}"
        out["conversion"] = {"from": path.name, **conv.report()}
    else:
        shutil.copy2(path, incoming / entry["file"])
    out["document"] = f"{incoming.name}/{entry['file']}"
    if s.convert_requirements if convert_requirements is None else convert_requirements:
        out["requirement_conversion"] = convert_stated_requirements(
            incoming, entry, s, s.convert_candidates if convert_candidates is None else convert_candidates)
        if (out["requirement_conversion"] or {}).get("converted") and not out["original"]:
            out["original"] = out["requirement_conversion"]["as_received"]     # markdown in: kept as it came, like a Word file
    if mode != "off" and conv.pictures:
        out["baseline_proposal"] = baseline_proposal(conv.pictures, s, entry["id"])
        (incoming / "baseline_proposal.json").write_text(json.dumps(out["baseline_proposal"], indent=1, ensure_ascii=False))
    return out


AS_RECEIVED = "as_received"


def convert_stated_requirements(incoming: Path, entry: dict, s: Settings = default_settings,
                                convert_candidates: bool = False) -> dict | None:
    """Requirements the staged document states but ESAM would not read are written in ESAM's form, so
    that they reach the graph. Converted: a row of a requirements table (with or without a heading row,
    or one small table per requirement); a paragraph that carries the document's own id or number, at
    its start, at its end or on the line above; the 'shall' sentence under a numbered heading; and, in
    a section whose heading speaks of requirements, any 'shall' sentence, list item or paragraph.
    Attribute paragraphs below a statement ("Verification: Test", "Parent: ...") go with it.

    The same pass looks for anything else that reads like a requirement: a 'shall' sentence outside a
    requirements section, and sentences that say must, should, is required to, needs to. These are
    candidates: many are design rules or explanation. With `convert_candidates` (the default,
    ESAM_CONVERT_CANDIDATES) they are converted too, each marked "candidate" and flagged for the SE to
    check; without it they are listed ("left_as_text", each with why) and stay text. Deterministic and word for word (esamkit/restructure.py): each
    converted line is inserted after the statement it comes from, nothing is changed or removed, and
    the result is checked to be the document plus those lines. Ids continue from the previous revision
    when there is one, so a requirement keeps its id from revision to revision.

    A 'shall' sentence outside a requirements section is converted only when the document states its
    requirements no other way.

    The staged file `incoming/<ID>.md` becomes the converted text; the text as it came is kept in
    `incoming/as_received/`, and `incoming/requirement_conversion.md` lists every converted line
    beside its source for the SE.

    A document type that states no requirements under the ontology (an ICD, an SDD, a test document) is
    not converted, whatever its layout: there is no requirement id of that type to give. The statements
    it marks as requirements are listed all the same ("states_requirements": False).

    Returns None when there is nothing to say, else
    {"converted": [...], "left_as_text": [...], "already", "as_received", "report",
    "not_converted": why, if it was not}."""
    from . import restructure as rs
    from .traceability import classification_rules, level_of_document
    rules = classification_rules()
    dtype = (entry.get("type") or entry["id"].split("-")[0]).lower()
    staged = incoming / entry["file"]
    text = staged.read_text()
    out = {"converted": [], "left_as_text": [], "repeats": [], "already": 0, "as_received": None, "report": None, "not_converted": "",
           "states_requirements": level_of_document(dtype, rules) is not None, "type": dtype}
    if not out["states_requirements"]:
        # An ICD, an SDD, a test document: the ontology has no requirements of theirs, so there is no id to
        # give one and nothing is converted. What the document marks as a requirement is still found and
        # listed, so the SE sees that it holds such statements (and can move them to an SRS or SSDD).
        try:
            marked = [st for st in rs.find(text) if st.layout != "prose" or st.own_id]
        except Exception:
            return None
        if not marked:
            return None
        why = f"a document of type {dtype} states no requirements under the ontology"
        out["left_as_text"] = [{"line": st.line, "section": st.section, "text": st.text, "original_id": st.own_id, "why": why}
                               for st in marked]
        out["report"] = f"{incoming.name}/requirement_conversion.md"
        (incoming / "requirement_conversion.md").write_text(conversion_report(entry, out))
        return out
    try:
        previous = s.documents_dir / entry["file"]
        before = rs.ids_before(previous.read_text() if previous.exists() else "", entry, rules)
        readable = read_requirements(text, entry["id"], entry.get("attached_to", ""), rules, dtype).vertices
        structured = bool(readable) or any(st.layout != "prose" for st in rs.find(text))
        res = rs.restructure(text, entry, rs.taken_ids(s, entry["id"]), revision=entry.get("revision") or None,
                             rules=rules, before=before, weak=True,
                             choose=lambda st: convert_candidates or st.layout not in ("prose", "weak")
                             or (st.layout == "prose" and not structured))
    except Exception as e:                       # too many statements, no free id, a baseline that can't be read
        out["not_converted"] = f"{type(e).__name__}: {e}"
        return out
    out["already"] = len(res["already"])
    out["repeats"] = res["repeats"]                     # stated elsewhere in the document too: taken once
    out["left_as_text"] = [{"line": st.line, "section": st.section, "text": st.text,
                            "why": "says 'shall', outside a requirements section" if st.layout == "prose" else st.flags[0]}
                           for st in res["left_out"]]
    if not res["statements"]:
        return out
    if res["problems"]:                          # the proof failed: review the document as it came, and say so
        out["not_converted"] = "the converted text failed its own check (" + "; ".join(res["problems"][:3]) + ")"
        return out
    (incoming / AS_RECEIVED).mkdir(exist_ok=True)
    (incoming / AS_RECEIVED / entry["file"]).write_text(text)
    staged.write_text(res["text"])
    out["as_received"] = f"{incoming.name}/{AS_RECEIVED}/{entry['file']}"
    out["report"] = f"{incoming.name}/requirement_conversion.md"
    candidate = lambda st: st.layout == "weak" or (st.layout == "prose" and structured)  # noqa: E731
    out["converted"] = [{"id": st.id, "original_id": st.own_id, "line": st.line, "section": st.section, "found_as": st.layout,
                         "text": st.text, "attributes": dict(st.attrs), "candidate": candidate(st), "also_at": [r["line"] for r in st.repeats],
                         "look_at": list(st.flags) + (["a candidate: it says 'shall' outside a requirements section; check it is "
                                                       "a requirement"] if st.layout == "prose" and structured else []),
                         "id_kept_from_previous_revision": st.id in before["ids"]} for st in res["statements"]]
    (incoming / "requirement_conversion.md").write_text(conversion_report(entry, out))
    return out


def conversion_summary(conv: dict | None, document: str = "") -> list[str]:
    """What the conversion did, in a few lines, for the terminal, the approval request and the Cockpit."""
    if not conv:
        return []
    if conv["not_converted"]:
        return [f"Requirements in another layout were NOT converted: {conv['not_converted']}. The review is of the document "
                "as it came; `python -m crew.main restructure` can still be tried on it."]
    done, left = conv["converted"], conv.get("left_as_text") or []
    if conv.get("states_requirements") is False:
        own = sum(bool(x.get("original_id")) for x in left)
        return [f"{len(left)} statement(s) in this document read like requirements ({own} with an id of their own), "
                f"e.g. line {left[0]['line']}: \"{left[0]['text'][:80]}{'…' if len(left[0]['text']) > 80 else ''}\". None were "
                f"converted: a document of type {conv['type']} states no requirements under the ontology (an SRS or an SSDD "
                f"does), so they stay text that can be searched, not requirements in the graph. Listed in {conv['report']}."]
    shall = sum("'shall'" in x["why"] and "not 'shall'" not in x["why"] for x in left)
    aside = ([f"{len(left)} more sentence(s) read like requirements and were left as text for you to judge "
              f"({shall} with 'shall' outside a requirements section, {len(left) - shall} with must, should or the like); "
              f"e.g. line {left[0]['line']}: \"{left[0]['text'][:80]}{'…' if len(left[0]['text']) > 80 else ''}\". "
              "They are listed in the conversion report. Candidates were not converted (--no-convert-candidates or "
              "ESAM_CONVERT_CANDIDATES=0); to pick some: python -m crew.main restructure <file> --choose"] if left else [])
    if not done:
        return aside
    names = {"table": "a table", "numbered": "paragraphs with their own id", "heading": "numbered headings", "list": "list items",
             "paragraph": "paragraphs in a requirements section", "prose": "running text", "weak": "sentences that do not say 'shall'"}
    kinds = {}
    for c in done:
        kinds[c["found_as"]] = kinds.get(c["found_as"], 0) + 1
    kept = sum(c["id_kept_from_previous_revision"] for c in done)
    flagged = [c for c in done if c["look_at"]]
    lines = [f"{len(done)} requirement(s) the document states in another layout were converted to ESAM's form so they are "
             f"read ({', '.join(f'{n} from {names.get(k, k)}' for k, n in kinds.items())}); "
             f"{conv['already']} already readable as written.",
             "The wording is the document's own, word for word; each converted line was added after its source and nothing "
             "was changed or removed. Ids were given by ESAM"
             + (f" ({kept} kept from the previous revision)" if kept else "")
             + "; the document's own ids are kept on 'Original id:' lines."]
    lines += [f"  {c['id']}  ← {c['original_id'] or 'line ' + str(c['line'])}: {c['text'][:90]}{'…' if len(c['text']) > 90 else ''}"
              for c in done[:6]]
    if len(done) > 6:
        lines.append(f"  … and {len(done) - 6} more")
    cands = [c for c in done if c.get("candidate")]
    if cands:
        lines.append(f"{len(cands)} of them are candidates: sentences that read like requirements but that the document does "
                     f"not mark as one ({', '.join(c['id'] for c in cands[:8])}{' …' if len(cands) > 8 else ''}), e.g. "
                     f"{cands[0]['id']}: \"{cands[0]['text'][:80]}{'…' if len(cands[0]['text']) > 80 else ''}\". Many such "
                     "sentences are design rules or explanation: check each before approving. To leave candidates as text: "
                     "review <file> --no-convert-candidates")
    flagged = [c for c in flagged if not c.get("candidate")]
    if flagged:
        lines.append(f"{len(flagged)} of {'the others' if cands else 'them'} need a look (e.g. {flagged[0]['id']}: {'; '.join(flagged[0]['look_at'])}): "
                     "check them before approving.")
    if again := conv.get("repeats") or []:
        lines.append(f"{len(again)} statement(s) repeat a requirement the document states elsewhere (a summary, a table that lists "
                     f"them again, the contents) and were not converted a second time, e.g. line {again[0]['line']}"
                     + (f" repeats {again[0]['same_as']}" if again[0]["same_as"] else "") + ". They are listed in the conversion report.")
    lines += aside
    lines.append(f"Every converted line beside its source: {conv['report']}. The document as it came: {conv['as_received']}. "
                 "To review it exactly as written instead: review --no-convert.")
    return lines


def rs_repeats(repeats: list[dict]) -> list[str]:
    from .restructure import repeats_section
    return repeats_section(repeats)


def conversion_report(entry: dict, conv: dict) -> str:
    esc = lambda x: str(x).replace("|", "\\|")  # noqa: E731
    done = conv["converted"]
    if conv.get("states_requirements") is False:
        left = conv["left_as_text"]
        return "\n".join(
            [f"# Statements that read like requirements: {entry['id']}", "",
             f"{len(left)} statement(s) in this document are marked or worded as requirements. None were converted: a document "
             f"of type {conv['type']} states no requirements under the ontology, so ESAM has no requirement id of this type to "
             "give them. They are ingested as text and can be searched. If they are requirements of the baseline, they belong "
             "in an SRS or an SSDD (or the ontology has to say that this type states requirements).", "",
             "| Line | Section | Original id | Text |", "|---|---|---|---|"]
            + [f"| {x['line']} | {esc(x['section']) or '—'} | {esc(x['original_id']) or '—'} | {esc(x['text'])} |" for x in left[:500]]
            + (["", f"… and {len(left) - 500} more."] if len(left) > 500 else [])) + "\n"
    out = [f"# Requirements converted to ESAM's form: {entry['id']}", "",
           f"{len(done)} requirement(s) were stated in a layout ESAM does not read and were written in its form so that they "
           f"reach the graph; {conv['already']} already readable as written. The wording is the document's own. Each converted "
           "line was added directly after the statement it comes from; nothing in the document was changed or removed, and "
           "that was checked. Approving the run ingests the converted text; rejecting it ingests nothing.", "",
           "| ESAM id | Original id | Line | Section | Found as | Look at | Text |", "|---|---|---|---|---|---|---|"]
    row = lambda c: (f"| {c['id']}{' (kept)' if c['id_kept_from_previous_revision'] else ''} | {esc(c['original_id']) or '—'} | "  # noqa: E731
                     f"{c['line']} | {esc(c['section']) or '—'} | {c['found_as']} | {esc('; '.join(c['look_at'])) or '—'} | {esc(c['text'])} |")
    out += [row(c) for c in done if not c.get("candidate")]
    if any(c.get("candidate") for c in done):
        out += ["", "## Candidates, converted", "", "Sentences that read like requirements but that the document does not mark "
                "as one: a 'shall' outside a requirements section, or must, should, is required to. Many such sentences are "
                "design rules or explanation. Each was converted and needs your check; `review <file> --no-convert-candidates` "
                "leaves them as text.", "",
                "| ESAM id | Original id | Line | Section | Found as | Look at | Text |", "|---|---|---|---|---|---|---|"]
        out += [row(c) for c in done if c.get("candidate")]
    out += ["", "\"(kept)\" marks an id the same statement had in the previous revision."]
    out += rs_repeats(conv.get("repeats") or [])
    if conv.get("left_as_text"):
        out += ["", "## Possible requirements, left as text", "", "Sentences that read like requirements but that the document "
                "does not mark as one. They were left as text (--no-convert-candidates or ESAM_CONVERT_CANDIDATES=0). "
                "`python -m crew.main restructure <file> --choose` lets you pick some.", "", "| Line | Section | Why it was found | Text |", "|---|---|---|---|"]
        out += [f"| {x['line']} | {esc(x['section']) or '—'} | {esc(x['why'])} | {esc(x['text'])} |" for x in conv["left_as_text"][:500]]
        if len(conv["left_as_text"]) > 500:
            out.append(f"\n… and {len(conv['left_as_text']) - 500} more.")
    out += ["",
            f"The document as it came: `{conv['as_received']}`. To review it exactly as written: "
            "`python -m crew.main review <file> --no-convert`."]
    return "\n".join(out) + "\n"


def sweep_inbox(inbox: Path, review) -> dict:
    """Review every document in the inbox folder: `review(path)` returns 0 when the
    review ran. A reviewed file moves to `inbox/done/` (never over a file already
    there); one that could not be reviewed stays in the inbox, so it is not lost
    from sight. Returns {"reviewed": [names], "left": [names], "rc": 0 when none is left}."""
    from .readers import document_files
    done, reviewed, left = inbox / "done", [], []
    for path in document_files(inbox):
        if review(path) != 0:
            left.append(path.name)
            continue
        done.mkdir(exist_ok=True)
        target, n = done / path.name, 1
        while target.exists():
            n += 1
            target = done / f"{path.stem}-{n}{path.suffix}"
        shutil.move(str(path), target)
        reviewed.append(path.name)
    return {"reviewed": reviewed, "left": left, "rc": 1 if left else 0}


def _ranges(numbers: list[int]) -> str:
    """1, 2, 3, 7, 9, 10 -> "1-3, 7, 9-10"."""
    out, start, prev = [], None, None
    for n in sorted(numbers) + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = n
    return ", ".join(out)


def conversion_attention(conversion: dict | None) -> list[str]:
    """What an SE must check by eye when the document was converted. Up to 20
    pictures are listed one by one; a document with more gets one line per
    kind, with the picture numbers."""
    if not conversion:
        return []
    out = [f"Converted from {conversion['from']} ({conversion['converter']}): requirements, tables and numbers "
           "below were read from the converted text; spot-check them against the original."]
    out += [f"Conversion note: {n}" for n in conversion.get("notes") or []]
    pictures = [p for p in conversion.get("pictures") or [] if not p.get("decorative")]   # those are counted in a note
    by_model = [p for p in pictures if any(r.startswith("vision model") for r in p.get("read_by") or [])]
    not_read = [p for p in pictures if not p.get("read_by")]
    if len(by_model) + len(not_read) > 20:
        if by_model:
            out.append(f"{len(by_model)} pictures were described by a model (pictures {_ranges([p['n'] for p in by_model])}). "
                       "Compare the descriptions with the pictures.")
        if not_read:
            out.append(f"{len(not_read)} pictures were NOT described and their content is not searchable "
                       f"(pictures {_ranges([p['n'] for p in not_read])}).")
        return out
    for p in pictures:
        if p in by_model:
            out.append(f"Picture {p['n']} ({p['name']}): described by a model. Compare the description with the picture.")
        elif not p.get("read_by"):
            out.append(f"Picture {p['n']} ({p['name']}): NOT described ({p.get('note') or 'no text found'}); "
                       "its content is not searchable.")
    return out


# ── A1 ───────────────────────────────────────────────────────────────────────

# The labels a document may use for the fields of its header, lower case.
_HEADER_LABELS = {
    "id": ("document", "document id", "document no", "document no.", "document number", "doc id", "doc no", "doc no.",
           "identifier"),
    "type": ("type", "document type"),
    "revision": ("revision", "rev", "rev.", "issue", "version"),
    "attached_to": _OWNER_COLUMNS,
    "part": ("part", "volume"),
}
_LABEL_FIELD = {label: field for field, labels in _HEADER_LABELS.items() for label in labels}
_DOC_ID = r"[A-Z]+-[A-Z0-9]+-\d{3}"
_HEADER_VALUE = {"id": _DOC_ID, "revision": r"[A-Za-z0-9][A-Za-z0-9.\-]{0,7}", "attached_to": r"[A-Z]+(?:-[A-Z0-9]+)+",
                 "part": r"\d+\s*(?:of|/)\s*\d+"}
_LABEL_LINE = re.compile(r"^\s*(?:[-*]\s+)?\**(?P<label>[A-Za-z][A-Za-z. ]{1,18}?)\**\s*[:\t]\s*\**\s*(?P<value>\S.*?)\**\s*$")
_TITLE_END = re.compile(rf"^#\s+(?P<name>.+?)\s*(?:[—–-]\s*|\(\s*)(?P<id>{_DOC_ID})\s*\)?\s*$")     # "Name (SRS-BRK-001)"
_HEADER_LINES = 80          # the header is looked for at the start of the document only


def _cells(line: str) -> list[str] | None:
    """The cells of a markdown table row, or None for any other line (and for the |---| separator)."""
    s = line.strip()
    if not s.startswith("|"):
        return None
    cells = [c.strip().strip("*").strip() for c in s.strip("|").split("|")]
    return None if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells) else cells


def _header_fields(lines: list[str]) -> dict:
    """The header fields a document states, however it lays them out:

        | Document | Type | Revision | Subsystem |      a row of labels, the values in the next row
        | Document | SRS-BRK-001 |                      one label and its value per row
        Revision: A                                     a label and its value on a line
    """
    found: dict = {}

    def put(label: str, value: str, strict: bool = True) -> None:
        field, value = _LABEL_FIELD.get(label.strip().lower().rstrip(":")), value.strip()
        # Outside a row of labels, a value must look like what the field holds: "Issue: the brake fades" is prose.
        if field and value and field not in found and (not strict or re.fullmatch(_HEADER_VALUE.get(field, r".+"), value)):
            found[field] = value

    head = lines[:_HEADER_LINES]
    rows = [(i, c) for i, line in enumerate(head) if (c := _cells(line)) is not None]
    for n, (_, cells) in enumerate(rows):                         # a row of labels
        labels = [c.lower() for c in cells]
        if sum(x in _LABEL_FIELD for x in labels) >= 2 and any(_LABEL_FIELD.get(x) == "id" for x in labels) and n + 1 < len(rows):
            for label, value in zip(labels, rows[n + 1][1]):
                put(label, value, strict=False)
            break
    for _, cells in rows:                                         # a label and its value per row
        if len(cells) == 2:
            put(cells[0], cells[1])
    for line in head:                                             # Label: value
        if not line.lstrip().startswith(("|", "#", ">")) and (m := _LABEL_LINE.match(line)):
            put(m["label"], m["value"])
    return found


def read_header(text: str) -> dict:
    """The baseline entry a document describes itself as: its id and name from
    the title line (`# <ID> — <name>`), and its type, revision and what it is
    attached to from its header, in any layout _header_fields reads. The
    owner may be labelled Subsystem, System, Variant or Attached to. A Part
    field (`2 of 3`) marks one part of several. A title may also give the id
    after the name ("# Brake ECU SRS (SRS-BRK-001)"), and when the id is only
    in the header the first heading is the name. Fields the document does
    not state are left out."""
    entry: dict = {}
    lines = text.splitlines()
    for line in lines:
        if m := _TITLE.match(line) or _TITLE_END.match(line):
            entry["id"], entry["name"] = m["id"], m["name"].strip()
            break
    fields = _header_fields(lines)
    if "id" in fields and re.fullmatch(_DOC_ID, fields["id"]):
        entry.setdefault("id", fields["id"])
    if entry.get("id") and not entry.get("name"):                 # the id is only in the header: the first heading names it
        if first := next((line.lstrip("#").strip() for line in lines if line.startswith("# ")), None):
            entry["name"] = first
    for key in ("type", "revision", "attached_to", "part"):
        if value := fields.get(key):
            entry[key] = (value.lower() if key == "type"
                          else re.sub(r"\s*(?:of|/)\s*", " of ", value.strip().lower()) if key == "part" else value)
    if entry.get("id"):
        if entry.get("type") and not re.fullmatch(r"[a-z]{2,6}", entry["type"]):      # "Software Requirements Specification"
            del entry["type"]
        entry.setdefault("type", entry["id"].split("-")[0].lower())  # the id prefix gives the type
        entry["file"] = f"{entry['id']}.md"
    return entry


def ontology_check(onto: Ontology, baseline_yaml: Path, entry: dict) -> dict:
    """Would the baseline still pass the ontology with this entry added? Reports
    only the findings the entry introduces. A document already in the baseline
    is a new revision."""
    data = yaml.safe_load(baseline_yaml.read_text())
    arts = data.get("artifacts") or []
    current = next((a for a in arts if a.get("id") == entry.get("id")), None)
    before = {str(f) for f in check_baseline(onto, data)}
    data["artifacts"] = [a for a in arts if a is not current] + [entry]
    after = check_baseline(onto, data)
    findings = [{"level": f.level, "where": f.where, "message": f.message}
                for f in after if str(f) not in before]
    if current:
        old, new = str(current.get("revision", "")), str(entry.get("revision", ""))
        if (len(new), new) <= (len(old), old):
            findings.append({"level": "error", "where": entry["id"],
                             "message": f"already in the baseline at revision {old}; a replacement needs a later revision, not {new or 'none'}"})
    owner_class, owner = find_node(data, entry.get("attached_to")) or (None, None)
    subsystem = owner if owner_class == "Subsystem" else None
    required = {}
    if owner is not None:  # what its rules ask for
        try:
            from .baseline import load_baseline
            from .coverage import document_needs, snapshot_of_baseline
            needs = document_needs(snapshot_of_baseline(load_baseline(baseline_yaml)), onto)
            required = {t: r["why"] for t, r in needs.get(entry.get("attached_to"), {}).get("required", {}).items()}
        except Exception:
            required = {}
    dtype = onto.document_types.get(entry.get("type", ""), {})
    # Other documents of this type on the same owner: this one is added to them.
    same = lambda a: (str(a.get("type", "")).lower() == str(entry.get("type", "")).lower()        # noqa: E731
                      and a.get("attached_to") == entry.get("attached_to"))
    siblings = [{"id": a.get("id"), "name": a.get("name"), "revision": a.get("revision"), "part": a.get("part")}
                for a in arts if a is not current and same(a)]
    part_set = next((ps for ps in part_sets(data["artifacts"]) if entry.get("part") and same(ps)), None)
    return {"entry": entry, "findings": findings,
            "ok": not any(f["level"] == "error" for f in findings),
            "replaces_revision": current.get("revision") if current else None,
            "document_type": {"code": entry.get("type"), "name": dtype.get("name"), "standard": dtype.get("standard")},
            # What the document is attached to. The key is "subsystem" whatever its class.
            "subsystem": {"id": entry.get("attached_to"), "name": (owner or {}).get("name"), "class": owner_class,
                          "safety_critical": bool((subsystem or {}).get("safety_critical"))},
            "may_attach_to": onto.attach_classes(entry.get("type")),
            "same_type_documents": siblings,
            "part": ({"this": entry.get("part"), "total": part_set["total"],
                      "present_after_ingest": part_set["documents"], "still_missing": part_set["missing"]}
                     if part_set else None),
            "required_by_rules": required.get(entry.get("type", ""), []),
            "subsystem_requires": list(required)}


# ── A2 ───────────────────────────────────────────────────────────────────────

def review_document(text: str, entry: dict, graph: GraphStore, s: Settings = default_settings) -> dict:
    """What the document contains, plus the graph context a reviewer needs: for
    an STD, the text of every requirement each test case cites."""
    aid, dtype = entry.get("id", "?"), entry.get("type", "")
    snap = graph.snapshot()
    reqs = {v["eid"]: v["props"] for v in snap["vertices"] if v["label"] == "Requirement"}
    out: dict = {"id": aid, "type": dtype,
                 "sections": [m["title"] for line in text.splitlines() if (m := _SECTION.match(line))],
                 "chunks": len(make_chunks(text, entry.get("file", f"{aid}.md"), {"artifact_id": aid}, s)),
                 "issues": []}
    if dtype == "std":
        tcs = read_test_cases(text, aid).vertices
        cases = []
        for tc in tcs:
            p = tc.props
            cited = [{"id": r, "exists": r in reqs, "level": reqs.get(r, {}).get("level"), "text": reqs.get(r, {}).get("text", ""),
                      "already_verified_by": [t["eid"] for t in graph.verified_by(r) if t["document"] != aid]}
                     for r in p["verifies"]]
            cases.append({"id": p["id"], "title": p["name"], "method": p["method"],
                          "pass_criteria": p["pass_criteria"], "verifies": cited})
            if not p["verifies"]:
                out["issues"].append(f"{p['id']}: no Verifies: line")
            for c in cited:
                if not c["exists"]:
                    out["issues"].append(f"{p['id']}: cites {c['id']}, which is not a requirement in the graph")
            if not p["method"]:
                out["issues"].append(f"{p['id']}: no Method: line")
            if not p["pass_criteria"]:
                out["issues"].append(f"{p['id']}: no Pass criteria: line")
        ids = [c["id"] for c in cases]
        out["issues"] += [f"{i}: test case id used twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
        covered = {r["id"] for c in cases for r in c["verifies"]}
        out["test_cases"] = cases
        out["still_untested"] = [r["eid"] for r in graph.untested_requirements()
                                 if r["subsystem"] == entry.get("attached_to") and r["eid"] not in covered]
    elif level_of_document(dtype):
        # The document type gives the level; the id, the `Level:` line and the wording are cross-checks.
        rules = classification_rules()
        markers = rules["id_marker"]
        level = level_of_document(dtype, rules)
        other = next(lv for lv in LEVELS if lv != level)
        home = stated_in(rules)  # {level: document type}
        read = read_requirements(text, aid, entry.get("attached_to", ""), rules, dtype)
        found = read.vertices
        documents = {v["eid"] for v in snap["vertices"] if v["label"] == "DesignArtifact"}
        base_data = yaml.safe_load(s.baseline_yaml.read_text())
        elsewhere = {r: p for r, p in reqs.items() if p.get("source_artifact") != aid}  # the graph, less this document
        here = {v.eid: v.props for v in found}
        everything = {**elsewhere, **here}
        links = flow_links(everything, rules)  # (software, system) pairs
        code = aid.split("-")[1] if aid.count("-") >= 2 else "<code>"
        form = f"{markers.get(level, '')}-{home[level].upper()}-{code}-0NN"  # SW-SRS-BRK-0NN | SYS-SSDD-SUSP-0NN
        out["requirements"] = []
        for v in found:
            p = v.props
            named = [{"id": r, "exists": r in everything, "level": (everything.get(r) or {}).get("level"),
                      "text": (everything.get(r) or {}).get("text", "")}
                     for ref in p.get("traces_to", []) for r in _ID.findall(ref) if _REQ_ID.match(r)]
            # Documents it cites ("ICD-BRK-001 §3.1").
            sources = [{"document": m["doc"], "section": m["sec"], "in_baseline": m["doc"] in documents}
                       for ref in p.get("traces_to", []) if (m := _DOC_REF.fullmatch(ref.strip()))
                       and m["doc"] != aid and not _REQ_ID.match(m["doc"])]
            row = {"id": v.eid, "level": p["level"], "level_source": p["level_source"], "tier": p.get("tier"),
                   "text": p["text"], "section": p["section"], "traces_to": named, "derived_from": sources}
            if p.get("verification"):
                row["verification"] = p["verification"]
            # The id the source document gave it: from its Original id: line, or read out of the statement.
            row["original_id"] = p.get("original_id") or None
            if p.get("original_id"):
                row["original_id_from"] = p["original_id_from"]
                if p.get("original_id_note"):
                    row["original_id_note"] = p["original_id_note"]
                    out["notes"] = out.get("notes", []) + [f"{v.eid}: its statement {p['original_id_note']}. Check which id is its own"]
            if level_above(level, rules):
                row["parents"] = [upper for lower, upper in links if lower == v.eid]  # the system requirements above it
            else:
                row["traced_by"] = [lower for lower, upper in links if upper == v.eid]  # the software requirements under it
            out["requirements"].append(row)
            out["issues"] += [f"{v.eid}: traces to {x['document']}" + (f" §{x['section']}" if x["section"] else "")
                              + f", but {x['document']} is not a document in the baseline: ingest it first, or the "
                                "requirement will have no link to it in the graph" for x in sources if not x["in_baseline"]]
            for doc in dict.fromkeys(x["document"] for x in sources):
                if why := source_outside(base_data, entry.get("attached_to"), doc):
                    out["issues"].append(f"{v.eid}: traces to {doc}, but {why}. Check that this is the document meant")
            if p.get("level_as_written"):
                out["issues"].append(f"{v.eid}: Level: {p['level_as_written']!r} is not 'system' or 'software'")
            if p.get("level_expected"):
                why = {"id": f"its id is marked as a {other} requirement",
                       "stated": f"its attribute line says 'Level: {p['level_expected']}'",
                       "wording": f"its wording reads as a {p['level_expected']} requirement (\"{shall_subject(p['text'])} shall\")",
                       }[p["level_expected_by"]]
                rule = (f"an {dtype.upper()} holds {level} requirements only" if dtype == "srs"
                        else f"an {dtype.upper()} states {level} requirements")
                out["issues"].append(
                    f"{v.eid}: {rule}, but {why}. A {other} requirement is stated in an {home[other].upper()}"
                    + (" (the system's, or the variant's)" if other == "system" else " (the subsystem's)")
                    + f": move it there. If it is a {level} requirement, "
                    + (f"number it {id_for(v.eid, level, rules)}" if p["level_expected_by"] == "id" else "reword it"))
            elif id_parts(v.eid, rules)[0] is None and not _REQ_ID.match(v.eid):
                out["issues"].append(f"{v.eid}: not a requirement id of this document: use {form}")
            elif id_parts(v.eid, rules)[0] is None:
                out["issues"].append(f"{v.eid}: the id has no {markers.get(level, '')}- marker. It is read as a {level} "
                                     f"requirement, as every requirement of an {dtype.upper()} is: number it {id_for(v.eid, level, rules)}")
            for x in named:
                if not x["exists"]:
                    out["issues"].append(f"{v.eid}: traces to {x['id']}, which is not a requirement in this document or the graph")
                elif x["level"] == level:
                    out["issues"].append(f"{v.eid}: traces to {x['id']}, another {level} requirement. A trace joins a software "
                                         "requirement (SRS) and the system requirement (SSDD) it sits under")
        out["without_parent"] = without_parent(here, elsewhere, rules)
        out["issues"] += [f"{rid}: a software requirement sits one level below a system requirement, but none that exists is "
                          f"joined to it. Name the system requirement on its Traces to: line (Traces to: "
                          f"{markers.get('system', 'SYS')}-{home['system'].upper()}-…), or name this requirement on the system "
                          f"requirement's Traces to: line in the {home['system'].upper()}. System requirements are stated in the "
                          f"{home['system'].upper()} of the system or the variant: if none fits, it is added there first"
                          for rid in out["without_parent"]]
        out["levels"] = {lv: sum(r["level"] == lv for r in out["requirements"]) for lv in LEVELS}
        ids = [v.eid for v in found]
        out["issues"] += [f"{i}: requirement id used twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
        out["issues"] += [f"{v.eid}: already specified in {reqs[v.eid]['source_artifact']}" for v in found if v.eid in elsewhere]
        out["issues"] += [f"{v.eid}: no 'shall'" for v in found if " shall " not in f" {v.props['text'].lower()} "]
        if not found and dtype == "srs":
            out["issues"].append(f"no requirement lines ('- **{form}** The software shall …') found. An SRS holds the "
                                 "software requirements; system requirements are stated in the SSDD")
        elif not found:
            # an SSDD with no requirement lines is still a design description: said, not an issue
            out["notes"] = [f"no system requirement lines ('- **{form}** The <system> shall …') in this document: "
                            "software requirements can only sit under system requirements an SSDD states"]
        # Every requirement's statement was looked at for the id its source document gave it: say what was found.
        rows = out["requirements"]
        from_statement = [r for r in rows if r.get("original_id_from") == "its statement"]
        out["original_ids"] = {"analysed": len(rows), "found": sum(bool(r["original_id"]) for r in rows),
                               "from_the_statement": len(from_statement),
                               "from_an_original_id_line": sum(r.get("original_id_from") == "its Original id: line" for r in rows),
                               "none": sum(not r["original_id"] for r in rows)}
        if from_statement:
            out["notes"] = out.get("notes", []) + [
                f"{len(from_statement)} requirement(s) carry their original id in the statement itself, and it was taken as "
                "their original id: " + ", ".join(f"{r['id']} ← {r['original_id']}" for r in from_statement[:8])
                + (" …" if len(from_statement) > 8 else "") + ". Check each is that requirement's own id and not a reference"]
        # Requirements read from lines that are not exactly in ESAM's form: read, and said, so the SE can confirm.
        if read.loose:
            first = {}                                              # id -> the first line it was read from
            for x in read.loose:
                first.setdefault(x["id"], x["line"])
            kinds = ", ".join(dict.fromkeys(x["what"] for x in read.loose))
            out["read_loosely"] = read.loose
            out["notes"] = out.get("notes", []) + [
                f"{len(first)} requirement(s) are not written exactly as '- **{form}** text' with an indented "
                f"'Key: value | Key: value' line ({kinds}) and were read anyway: "
                + ", ".join(f"{rid} (line {n})" for rid, n in list(first.items())[:8])
                + (" …" if len(first) > 8 else "") + ". Check each has the text and attributes you expect"]
        from .restructure import find as _stated_elsewhere
        if elsewhere_stated := _stated_elsewhere(text):
            out["unread_requirements"] = len(elsewhere_stated)
            hint = (f"{len(elsewhere_stated)} requirement statement(s) are written in another layout (a table, numbered "
                    f"paragraphs or prose) and are not read as requirements, e.g. line {elsewhere_stated[0].line}: "
                    f"\"{elsewhere_stated[0].text[:80]}\". `python -m crew.main restructure <this file, or {entry['id']} once "
                    "ingested>` drafts them in ESAM's form, word for word, for review")
            if not found and dtype == "srs":
                out["issues"].append(hint)
            else:
                out["notes"] = out.get("notes", []) + [hint]
    _review_against_graph(text, entry, snap, graph, out, s)
    # What the type's data item description says such a document contains, beside this one's headings.
    # A list for the reviewer, never an issue: a document in developer format may use other names.
    from .standards import for_document_type, outline_check
    out["specification"] = [outline_check(out["sections"], std) for std in for_document_type(dtype)]
    return out


# Checks for every document type, and the extra ones for an ICD, SDD, SSDD, STP and STR.
# Each compares the document's text with the baseline and the graph; no model is asked.
_TREE_ID = re.compile(r"\b(?:V|FAM|VAR)-\d{3}\b|\b(?:SYS|SUB|FN)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
_NUMBERED = re.compile(r"^#{1,4}\s+(\d+(?:\.\d+)*)\.?\s+\S", re.M)
_RESULT = re.compile(r"\b(pass(?:ed)?|fail(?:ed)?|blocked|not\s+run|not\s+executed|deferred)\b", re.I)
_PGN = re.compile(r"\bPGN\s*:?\s*(\d{3,6})\b", re.I)


def _said(text_lower: str, *names: str) -> bool:
    """Is one of the names in the text, as a whole word or phrase?"""
    return any(n and re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])", text_lower) for n in names)


def _review_against_graph(text: str, entry: dict, snap: dict, graph: GraphStore, out: dict, s: Settings) -> None:
    aid, dtype, owner = entry.get("id", "?"), entry.get("type", ""), entry.get("attached_to")
    V = {v["eid"]: v for v in snap["vertices"]}
    E = snap["edges"]
    low = text.lower()
    body = "\n".join(ln for ln in text.splitlines() if not ln.startswith("# "))        # not the title line
    issues: list[str] = out["issues"]
    doc_form = re.compile(default_ontology().classes["DesignArtifact"]["id_pattern"])

    # ── every type: is there anything to read, and does what it names exist? ──
    if not out["sections"]:
        issues.append("no section headings ('## 1. Scope'): the document cannot be cited by section")
    if out["chunks"] == 0 or len(re.sub(r"[\s|#-]", "", body)) < 80:
        issues.append("the document has almost no text under its title and header table")
    named = set(_ID.findall(body))
    tree = {x for x in _TREE_ID.findall(_ID.sub(" ", body)) if not x.startswith(("SYS-SRS", "SW-SRS", "SYS-SSDD", "SW-SSDD"))}
    try:  # the baseline file is the authority; the graph may be behind
        from .baseline_edit import nodes
        base = yaml.safe_load(s.baseline_yaml.read_text())
        in_baseline = {n["id"] for n in nodes(base)}
        listed = {a.get("id") for a in base.get("artifacts") or []}
    except Exception:
        in_baseline, listed = set(), set()
    mentions = {"entries": sorted(x for x in tree if x in V or x in in_baseline), "documents": sorted(x for x in named if doc_form.match(x) and x != aid),
                "requirements": sorted(x for x in named if _REQ_ID.match(x)),
                "test_cases": sorted(x for x in named if V.get(x, {}).get("label") == "TestCase" or x.startswith("TC-"))}
    out["mentions"] = mentions
    for x in sorted(tree - set(V) - in_baseline):
        issues.append(f"names {x}, which is not in the vehicle baseline (a system, subsystem or function is added with "
                      "`baseline add`, or the id is mistyped)")
    if dtype not in ("srs", "std"):                       # those two report their own references above
        for x in mentions["documents"]:
            if V.get(x, {}).get("label") != "DesignArtifact" and x not in listed:
                issues.append(f"refers to {x}, which is not a document in the baseline")
        own = {r["id"] for r in out.get("requirements") or []} | {  # the ones this document states or already reports
            p["id"] for r in out.get("requirements") or [] for p in r.get("traces_to") or []}
        for x in mentions["requirements"]:
            if V.get(x, {}).get("label") != "Requirement" and x not in own:
                issues.append(f"cites {x}, which is not a requirement in the graph")

    # Every type: do the sections that existing requirements cite still exist?
    have = set(_NUMBERED.findall(text))
    cited_by = []
    for e in E:
        if e["type"] == "SOURCED_FROM" and e["to_eid"] == aid:
            secs = list(e.get("props", {}).get("sections") or [])
            cited_by.append({"requirement": e["from_eid"], "sections": secs,
                             "allocated_to": V.get(e["from_eid"], {}).get("props", {}).get("subsystem")})
            for sec in secs:
                if have and sec not in have:
                    issues.append(f"{e['from_eid']} was derived from §{sec} of this document, and this revision has no "
                                  f"section {sec}: the requirement's trace would point at nothing")
    if cited_by:
        out["requirements_derived_from_it"] = sorted(cited_by, key=lambda r: r["requirement"])

    def owned(label: str) -> list[dict]:
        """Vertices of a class anywhere under the document's owner (the owner itself left out)."""
        under, grew = {owner}, True
        while grew:
            more = {e["from_eid"] for e in E if e["type"] == "PART_OF" and e["to_eid"] in under} - under
            under |= more
            grew = bool(more)
        return [V[x] for x in sorted(under - {owner}) if x in V and V[x]["label"] == label]

    def requirements_of_owner() -> list[str]:
        return sorted(k for k, v in V.items() if v["label"] == "Requirement" and v["props"].get("subsystem") == owner)

    if dtype in ("icd", "sdd", "ssdd", "stp") and owner not in V and owner not in in_baseline:
        return  # nothing to compare with; the ontology check reports the owner

    if dtype == "icd":
        # The interfaces the baseline gives the owner: does the document define what they carry?
        rows, known_pgns = [], set()
        for e in E:
            if e["type"] != "INTERFACES_WITH" or owner not in (e["from_eid"], e["to_eid"]):
                continue
            message = e["props"].get("message", "")
            known_pgns |= set(_PGN.findall(message))
            words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9]+", message.split("(")[0]) if len(w) > 2][:1]
            here = bool(message) and (_said(low, *words) or any(p in body for p in _PGN.findall(message)))
            rows.append({"from": e["from_eid"], "to": e["to_eid"], "message": message, "status": e["props"].get("status"),
                         "defined_in": e["props"].get("source_artifact") or None, "in_document": here})
            if e["props"].get("source_artifact") == aid and message and not here:
                issues.append(f"the baseline says {e['from_eid']} → {e['to_eid']} carries {message!r} as defined in this "
                              "document, but the text does not mention it")
        out["interfaces"] = rows
        out["messages_not_in_baseline"] = sorted(set(_PGN.findall(body)) - known_pgns)
        if not rows:
            issues.append(f"the baseline has no interface from or to {owner}: an ICD describes one, so the interface "
                          "has to be added to the baseline's `interfaces:` for the graph to show it")

    elif dtype == "sdd":
        # The design of one subsystem: its functions, and the requirements it is the design for.
        fns = [{"id": f["eid"], "name": f["props"].get("name", ""),
                "in_document": _said(low, f["eid"], f["props"].get("name", ""))} for f in owned("Function")]
        out["functions"] = fns
        out["functions_not_mentioned"] = [f["id"] for f in fns if not f["in_document"]]
        reqs = requirements_of_owner()
        out["requirements_cited"] = [r for r in reqs if r in named]
        out["requirements_not_cited"] = [r for r in reqs if r not in named]

    elif dtype == "ssdd":
        # A system-level or variant-level design: the systems and subsystems under what it is attached to.
        covers = [{"id": v["eid"], "class": v["label"], "name": v["props"].get("name", ""),
                   "in_document": _said(low, v["eid"], v["props"].get("name", ""))}
                  for label in ("System", "Subsystem") for v in owned(label)]
        out["covers"] = covers
        out["not_mentioned"] = [c["id"] for c in covers if not c["in_document"]]

    elif dtype == "stp":
        # A test plan: which of the subsystem's requirements it speaks of, and which have no test yet.
        reqs = requirements_of_owner()
        out["requirements_planned"] = [r for r in reqs if r in named]
        out["requirements_not_mentioned"] = [r for r in reqs if r not in named]
        out["untested_now"] = [r["eid"] for r in graph.untested_requirements() if r["subsystem"] == owner]

    elif dtype == "str":
        # A test report: a result per test case, set against the test cases and requirements in the graph.
        verifies: dict[str, list[str]] = {}
        for e in E:
            if e["type"] == "VERIFIES":
                verifies.setdefault(e["from_eid"], []).append(e["to_eid"])
        docs_of_owner = {e["to_eid"] for e in E if e["type"] == "HAS_ARTIFACT" and e["from_eid"] == owner}
        results: dict[str, set[str]] = {}
        for line in body.splitlines():
            ids = [x for x in _ID.findall(line) if x.startswith("TC-") or V.get(x, {}).get("label") == "TestCase"]
            found = _RESULT.search(_ID.sub(" ", line))
            if ids and found:
                word = found[1].lower()
                verdict = "pass" if word.startswith("pass") else "fail" if word.startswith("fail") else "not run"
                for x in ids:
                    results.setdefault(x, set()).add(verdict)
        rows = []
        for tc, verdicts in sorted(results.items()):
            known = V.get(tc, {}).get("label") == "TestCase"
            rows.append({"test_case": tc, "result": "/".join(sorted(verdicts)), "exists": known,
                         "defined_in": V.get(tc, {}).get("props", {}).get("source_artifact") if known else None,
                         "verifies": sorted(verifies.get(tc, []))})
            if not known:
                issues.append(f"reports a result for {tc}, which no test description in the graph defines")
            if len(verdicts) > 1:
                issues.append(f"{tc}: reported with more than one result ({', '.join(sorted(verdicts))})")
        out["results"] = rows
        out["requirements_with_a_failed_test"] = sorted({r for row in rows if "fail" in row["result"] for r in row["verifies"]})
        out["test_cases_without_a_result"] = sorted(
            k for k, v in V.items() if v["label"] == "TestCase" and v["props"].get("source_artifact") in docs_of_owner
            and k not in results)
        if not rows:
            issues.append("no test results found: a line or table row with a test case id (TC-…) and Pass, Fail, "
                          "Blocked or Not run")


# ── A3 ───────────────────────────────────────────────────────────────────────

def baseline_line(entry: dict) -> str:
    keys = ("id", "name", "type", "revision", "attached_to", "part", "file")
    parts = [f"{k}: {yaml.safe_dump(entry[k], default_flow_style=True, width=1000).strip().removesuffix('...').strip()}"
             if k == "name" else f'{k}: "{entry[k]}"' if k == "part" else f"{k}: {entry[k]}" for k in keys if k in entry]
    return "  - { " + ", ".join(parts) + " }"


def _append_artifact(baseline_yaml: Path, line: str) -> None:
    text = baseline_yaml.read_text()
    tops = [ln for ln in text.splitlines() if re.match(r"^[a-z_]+:", ln)]
    if not tops or tops[-1] != "artifacts:":
        raise ValueError(f"{baseline_yaml.name}: 'artifacts:' must be the last section to append to it")
    baseline_yaml.write_text(text.rstrip("\n") + "\n" + line + "\n")


def _remove_line(baseline_yaml: Path, line: str) -> bool:
    lines = baseline_yaml.read_text().splitlines()
    if line not in lines:
        return False
    lines.remove(line)
    baseline_yaml.write_text("\n".join(lines) + "\n")
    return True


def source_outside(baseline_data: dict, subsystem_id: str | None, document_id: str) -> str | None:
    """Why a document is an unexpected source for a subsystem's requirements, or None.

    An SSDD attached to a system or a variant describes what is under it. Citing
    one the subsystem is not under is usually a slip, so it is pointed out. A
    document attached to another subsystem is fine (a receiver cites the
    sender's ICD)."""
    from .baseline_edit import nodes
    art = next((a for a in baseline_data.get("artifacts") or [] if a.get("id") == document_id), None)
    tree = {n["id"]: n for n in nodes(baseline_data)}
    if not art or subsystem_id not in tree or art.get("attached_to") not in tree:
        return None
    owner = tree[art["attached_to"]]
    above, at = set(), subsystem_id
    while at:
        above.add(at)
        at = tree[at]["parent"]
    if owner["id"] in above or owner["class"] == "Subsystem":
        return None
    mine = next((tree[x] for x in above if tree[x]["class"] == owner["class"]), None)
    return (f"{document_id} is attached to the {owner['class'].lower()} {owner['id']} ({owner['name']}), and {subsystem_id} "
            f"is not part of it" + (f" (it is under {mine['id']}, {mine['name']})" if mine else ""))


def reload_graph(graph: GraphStore, s: Settings = default_settings) -> dict:
    base = load_baseline(s.baseline_yaml)
    graph.reset()
    graph.load(base)
    return load_traceability(graph, base, s.documents_dir, decisions_path=s.trace_decisions_yaml)


def _original_files(s: Settings, doc_id: str) -> list[Path]:
    folder = s.documents_dir / ORIGINALS
    return sorted(p for p in folder.glob(f"{doc_id}.*") if p.is_file()) if folder.is_dir() else []


class IngestRefused(RuntimeError):
    """The ingest failed part-way and was undone. `undone` says what was put back and whether all of it was."""

    def __init__(self, reason: str, undone: dict):
        super().__init__(f"{reason}. The ingest was undone: " + "; ".join(undone["did"])
                         + ("" if undone["clean"] else ". NOT everything could be put back: " + "; ".join(undone["left"])))
        self.reason, self.undone = reason, undone


def ingest(source: Path, entry: dict, emb: Embedder, store: VectorStore, graph: GraphStore,
           backup_dir: Path, s: Settings = default_settings, original: Path | None = None,
           baseline_proposal: dict | None = None) -> dict:
    """Put the document into the baseline and both stores. Returns the manifest
    `undo` needs. A new revision replaces the old file and line (both kept in
    `backup_dir`). `source` is the markdown; `original` is the Word or picture
    file it came from, if any. `baseline_proposal` adds what its diagrams show
    to the baseline as candidates; if that fails the document is still ingested
    and the manifest says why.

    All or nothing: if any step fails (the embedding endpoint refuses the text, the
    database is gone), everything done so far is put back, the baseline YAML first,
    and IngestRefused is raised."""
    target = s.documents_dir / entry["file"]
    manifest: dict = {"entry": entry, "file": str(target), "line": baseline_line(entry),
                      "previous_file": None, "previous_line": None, "original": None, "previous_originals": [],
                      "baseline_additions": None}
    baseline_before = s.baseline_yaml.read_text()
    stage = {"at": "baseline"}
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        if target.exists():
            manifest["previous_file"] = str(backup_dir / target.name)
            shutil.copy2(target, manifest["previous_file"])
        for old_original in _original_files(s, entry["id"]):       # the previous revision's Word / picture file
            (backup_dir / ORIGINALS).mkdir(exist_ok=True)
            shutil.move(str(old_original), backup_dir / ORIGINALS / old_original.name)
            manifest["previous_originals"].append(str(backup_dir / ORIGINALS / old_original.name))
        if original is not None:
            kept = s.documents_dir / ORIGINALS / f"{entry['id']}{original.suffix.lower()}"
            kept.parent.mkdir(parents=True, exist_ok=True)
            manifest["original"] = str(kept)
            shutil.copy2(original, kept)
        old = next((ln for ln in baseline_before.splitlines()
                    if re.match(rf"^\s*- \{{\s*id:\s*{re.escape(entry['id'])}\s*,", ln)), None)
        if old:
            manifest["previous_line"] = old
            _remove_line(s.baseline_yaml, old)
        _append_artifact(s.baseline_yaml, manifest["line"])
        if baseline_proposal and baseline_proposal.get("additions"):
            try:
                manifest["baseline_additions"] = apply_baseline_proposal(baseline_proposal, s.baseline_yaml)
            except DiagramBaselineError as e:
                manifest["baseline_additions"] = {"applied": [], "blocks": [], "error": str(e)}
        shutil.copy2(source, target)
        facts = load_baseline(s.baseline_yaml).artifact_index()[entry["file"]]
        manifest["chunks"], manifest["chunks_replaced"] = ingest_file(target, entry["file"], facts, emb, store, s, stage)
        stage["at"] = "graph"
        manifest["traceability"] = reload_graph(graph, s)
    except Exception as e:
        undone = _put_back(manifest, baseline_before, stage["at"], emb, store, graph, s)
        raise IngestRefused(f"{STAGES[stage['at']]} failed ({type(e).__name__}: {e})", undone) from e
    return manifest


STAGES = {"baseline": "adding the document to the baseline", "embedding": "reading and embedding the document",
          "storing": "storing its chunks", "stored": "storing its chunks", "graph": "reloading the graph"}


def _put_back(manifest: dict, baseline_before: str, at: str, emb: Embedder, store: VectorStore, graph: GraphStore,
              s: Settings) -> dict:
    """Undo an ingest that stopped at stage `at`. Each step is tried on its own, so one that
    cannot be done (the database that failed is still gone) does not stop the others."""
    entry, target = manifest["entry"], Path(manifest["file"])
    did, left = [], []

    def step(what: str, fn) -> None:
        try:
            if fn() is not False:
                did.append(what)
        except Exception as e:
            left.append(f"{what}: {type(e).__name__}: {e}")

    def baseline():
        if s.baseline_yaml.read_text() != baseline_before:
            s.baseline_yaml.write_text(baseline_before)
    step("the baseline YAML is as it was before" + (f" ({entry['id']} is still on its previous line)"
                                                    if manifest.get("previous_line") else f" ({entry['id']} is not in it)"), baseline)

    def files():
        if manifest.get("previous_file") and Path(manifest["previous_file"]).exists():
            shutil.copy2(manifest["previous_file"], target)
        else:
            target.unlink(missing_ok=True)
        if manifest.get("original"):
            Path(manifest["original"]).unlink(missing_ok=True)
        for kept in manifest.get("previous_originals") or []:
            (s.documents_dir / ORIGINALS).mkdir(parents=True, exist_ok=True)
            shutil.move(kept, s.documents_dir / ORIGINALS / Path(kept).name)
    step("the previous revision's file is back" if manifest.get("previous_file") else "the document file was removed", files)

    if at in ("storing", "stored", "graph"):            # the store was touched; before that the old chunks are still there
        def chunks():
            store.delete_source(entry["file"])
            if manifest.get("previous_file"):
                facts = load_baseline(s.baseline_yaml).artifact_index()[entry["file"]]
                ingest_file(target, entry["file"], facts, emb, store, s)
        step("the previous revision's chunks are back" if manifest.get("previous_file") else "its chunks were removed", chunks)
        step("the graph was reloaded from the baseline", lambda: reload_graph(graph, s))
    else:
        did.append("the search index and the graph were not touched")
    still_in = _in_baseline(s.baseline_yaml, entry["id"]) and not manifest.get("previous_line")
    if still_in:
        left.append(f"{entry['id']} is still in {s.baseline_yaml}")
    return {"did": did, "left": left, "clean": not left, "stopped_at": at}


def _in_baseline(baseline_yaml: Path, doc_id: str) -> bool:
    return any(re.match(rf"^\s*- \{{\s*id:\s*{re.escape(doc_id)}\s*,", ln) for ln in baseline_yaml.read_text().splitlines())


def undo(manifest: dict, store: VectorStore, graph: GraphStore, emb: Embedder | None = None,
         s: Settings = default_settings) -> dict:
    """Reverse an ingest: the baseline line, the file, its chunks and the graph.
    A replaced revision comes back (re-embedded, so `emb` is needed then)."""
    entry, target = manifest["entry"], Path(manifest["file"])
    removed_line = _remove_line(s.baseline_yaml, manifest["line"])
    candidates = revert_baseline_additions(manifest.get("baseline_additions"), s.baseline_yaml)
    removed_chunks = store.delete_source(entry["file"])
    target.unlink(missing_ok=True)
    if manifest.get("original"):
        Path(manifest["original"]).unlink(missing_ok=True)
    for kept in manifest.get("previous_originals") or []:
        (s.documents_dir / ORIGINALS).mkdir(parents=True, exist_ok=True)
        shutil.copy2(kept, s.documents_dir / ORIGINALS / Path(kept).name)
    if manifest.get("previous_line"):
        _append_artifact(s.baseline_yaml, manifest["previous_line"])
    if manifest.get("previous_file"):
        shutil.copy2(manifest["previous_file"], target)
        if emb is None:
            raise ValueError("restoring the previous revision needs the embedder")
        facts = load_baseline(s.baseline_yaml).artifact_index()[entry["file"]]
        ingest_file(target, entry["file"], facts, emb, store, s)
    return {"baseline_line_removed": removed_line, "chunks_removed": removed_chunks,
            "baseline_candidates_removed": candidates["reverted"], "baseline_candidates_kept": candidates["kept"],
            **({"baseline_candidates_note": candidates["why"]} if candidates.get("why") else {}),
            "previous_revision_restored": bool(manifest.get("previous_file")),
            "traceability": reload_graph(graph, s)}


def undo_failed_ingestion(state: dict, folder: Path, store: VectorStore, graph: GraphStore, emb: Embedder,
                          s: Settings = default_settings) -> None:
    """An ingest that ran but did not put the document in properly (verification: ingestion FAILED) is undone
    at once, so the baseline never keeps a document that is not really there. A blocked health check is a
    different result: the document is in, and it stays. Records what it did in `state`."""
    if state["state"] != "ingestion_failed" or not (folder / "manifest.json").exists() or state.get("undo"):
        return
    manifest = json.loads((folder / "manifest.json").read_text())
    try:
        res = undo(manifest, store, graph, emb if manifest.get("previous_file") else None, s)
        state["undo"] = {"by": "automatic: the ingestion failed its verification",
                         "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **res}
    except Exception as e:
        state["undo_failed"] = f"{type(e).__name__}: {e}"


# ── A4 ───────────────────────────────────────────────────────────────────────

def _key(check: dict, f: dict) -> str:
    return f"{check['id']}. {check['title']} | {f['where']}: {f['message']}"


def health_diff(before: dict, after: dict) -> dict:
    b = {_key(c, f): f for c in before["checks"] for f in c["findings"]}
    a = {_key(c, f): f for c in after["checks"] for f in c["findings"]}
    roll = lambda r: {x["name"]: x["percent"] for x in next(c for c in r["checks"] if c["id"] == 6)["rollup"]}  # noqa: E731
    rb, ra = roll(before), roll(after)
    return {"closed": sorted(set(b) - set(a)), "opened": sorted(set(a) - set(b)),
            "blocked_before": before["blocked"], "blocked_after": after["blocked"],
            "rollup": [{"name": n, "before": rb.get(n), "after": ra[n]} for n in ra if rb.get(n) != ra[n]]}


def verify_ingestion(entry: dict, review: dict, manifest: dict, emb: Embedder, store: VectorStore,
                     graph: GraphStore, health_after: dict, s: Settings = default_settings,
                     health_before: dict | None = None) -> dict:
    """Two separate results after an ingest, both deterministic:

      "ingestion"  is the document in? Its chunks are stored, it is attached in
                   the graph, its requirements / test cases are there, search
                   finds it. {"ok", "checks": [{"check", "ok", "expected", "found"}]}
      "health"     is the baseline healthy with it in? The health report's
                   integrity check, and (with `health_before`) what the ingest
                   closed and opened. See health_verification().

    "verified" is True only when both are ok."""
    from .vectorstores.pgvector_store import chunk_counts

    aid, checks = entry["id"], []

    def check(name, ok, expected, found):
        checks.append({"check": name, "ok": bool(ok), "expected": expected, "found": found})

    stored = chunk_counts(s.pg_dsn, s.collection).get(aid, 0)
    check("chunks stored", stored == manifest["chunks"] == review["chunks"], review["chunks"], stored)
    owners = [r["eid"] for r in graph.ancestors(aid) if r["depth"] == 1]  # what it is attached to
    check("document attached in the graph", entry["attached_to"] in owners, entry["attached_to"], owners or "not in graph")
    snap = graph.snapshot()
    derived = {v["eid"] for v in snap["vertices"] if v["props"].get("source_artifact") == aid}
    if review.get("test_cases") is not None:
        want = {c["id"] for c in review["test_cases"]}
        check("test cases in the graph", want <= derived, sorted(want), sorted(derived))
        edges = {(e["from_eid"], e["to_eid"]) for e in snap["edges"] if e["type"] == "VERIFIES"}
        want_e = {(c["id"], r["id"]) for c in review["test_cases"] for r in c["verifies"] if r["exists"]}
        check("VERIFIES links in the graph", want_e <= edges, len(want_e), len(want_e & edges))
    if review.get("requirements") is not None:
        want = {r["id"] for r in review["requirements"]}
        check("requirements in the graph", want <= derived, sorted(want), sorted(derived))
    hits = store.search(emb.embed_query(entry.get("name", aid)), k=3)
    found = [h.chunk.artifact_id for h in hits]
    check("search by title finds it", aid in found, aid, found)
    added = (manifest.get("baseline_additions") or {}).get("applied") or []
    if added:
        in_graph = {v["eid"] for v in graph.snapshot()["vertices"]
                    if v["label"] in ("System", "Subsystem") and v["props"].get("status") == "candidate"}
        check("systems and subsystems from the diagrams are in the graph as candidates",
              set(added) <= in_graph, sorted(added), sorted(set(added) & in_graph))
    ingestion = {"ok": all(c["ok"] for c in checks), "checks": checks}
    health = health_verification(health_after, health_before)
    return {"ingestion": ingestion, "health": health, "verified": ingestion["ok"] and health["ok"]}


def health_verification(after: dict, before: dict | None = None) -> dict:
    """The health side of a verification: does the integrity check (health
    check 5) pass now, and what did the ingest change?

    {"ok": integrity passes, "integrity": "pass" | "blocked", "blocking": [messages],
     "blocked_before": was it already blocked (None when `before` is not given),
     "closed", "opened", "rollup": from health_diff (empty without `before`)}

    A finding the ingest opened (a new requirement with no test yet) is
    reported, not held against it: only a failed integrity check blocks."""
    integrity = next(c for c in after["checks"] if c["id"] == 5)
    ok = integrity["status"] == "pass"
    diff = health_diff(before, after) if before else {"closed": [], "opened": [], "rollup": []}
    return {"ok": ok, "integrity": "pass" if ok else "blocked",
            "blocking": [] if ok else [f["message"] for f in integrity["findings"]],
            "blocked_before": before["blocked"] if before else None,
            "closed": diff["closed"], "opened": diff["opened"], "rollup": diff["rollup"]}


def verification_state(res: dict) -> str:
    """The run state a verification leads to."""
    if not res["ingestion"]["ok"]:
        return "ingestion_failed"
    return "verified" if res["health"]["ok"] else "ingested_health_blocked"


def verification_summary(res: dict, document: str) -> list[str]:
    """The two results as two lines of text: the ingestion, then the health verification."""
    ing, hv = res["ingestion"], res["health"]
    passed = sum(c["ok"] for c in ing["checks"])
    if ing["ok"]:
        first = f"SUCCEEDED  {document} is in the baseline, the search store and the graph ({passed} of {len(ing['checks'])} checks)"
    else:
        failed = ", ".join(c["check"] for c in ing["checks"] if not c["ok"])
        first = f"FAILED     {document} is not fully in ({passed} of {len(ing['checks'])} checks; failed: {failed})"
    change = f"findings closed: {len(hv['closed'])}, opened: {len(hv['opened'])}"
    if hv["rollup"]:
        change += "; " + ", ".join(f"{r['name']} {r['before']}% -> {r['after']}%" for r in hv["rollup"])
    if hv["ok"]:
        second = f"PASSED     the integrity check passes; {change}"
    else:
        when = {True: "it was already blocked before this ingest", False: "it passed before this ingest", None: ""}[hv["blocked_before"]]
        second = (f"BLOCKED    the integrity check fails with {len(hv['blocking'])} finding(s)"
                  + (f" ({when})" if when else "") + f"; {change}")
    return [f"Ingestion:           {first}", f"Health verification: {second}"]
