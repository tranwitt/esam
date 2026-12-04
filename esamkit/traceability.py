"""
Traceability: requirements and test cases as vertices of the graph.

The baseline lists DOCUMENTS. Inside an SRS are the requirements; inside an
STD are the test cases, each with a `Verifies:` line (SE manual §9). This
module reads them out, deterministically (no AI), and turns them into:

    Requirement ──SPECIFIED_IN──► DesignArtifact (its SRS, or its SSDD)
    Requirement ──ALLOCATED_TO──► what the document is attached to (the SRS's subsystem; the SSDD's system or variant)
    Requirement ──DERIVED_FROM─────► Requirement    (software requirement -> the system requirement it sits under)
    Requirement ──SOURCED_FROM──► DesignArtifact (a document on its `Traces to:` line, with the sections cited)
    TestCase    ──SPECIFIED_IN──► DesignArtifact (its STD)
    TestCase    ──VERIFIES──────► Requirement

Every requirement is a SYSTEM requirement (what a system, or the variant,
must do, whatever mix of hardware and software does it) or a SOFTWARE
requirement (what the software itself must do). The DOCUMENT decides which
(the ontology's `requirement_classification.stated_in`):

    a system requirement is stated in an SSDD   SYS-SSDD-SUSP-040
    a software requirement is stated in an SRS  SW-SRS-BRK-010   (an unmarked SRS-BRK-011 is accepted)

An SRS holds software requirements only. Each requirement carries `level`
and `level_source` ("document"). The id and the wording are cross-checks: an
id that announces the other level (a `SYS-` id in an SRS), a `Level:` on the
attribute line, or the subject of the "shall" ("the software shall" in an
SSDD) that disagrees is recorded as `level_expected` and reported by the
review, so a requirement written in the wrong document is noticed.

A software requirement is DERIVED FROM a system requirement and sits one level
below it: the two are joined by one DERIVED_FROM link, software -> system. Either document
may state it: the software requirement names the system requirement on its
`Traces to:` line (`Traces to: SYS-SSDD-SUSP-040`), or the system
requirement names the SRS requirements that implement it on its own
(`Traces to: SW-SRS-BRK-010, SW-SRS-BRK-011`). That answers "which system
requirements has no software requirement picked up?" and "which software
requirements have no system requirement above them?".

A requirement whose `Traces to:` names a DOCUMENT ("SSDD-LTV-001 §4",
"ICD-BRK-001 §2.1") gets a SOURCED_FROM link to that document, carrying
the sections it cites. That is how a requirement written for one subsystem
points back to the system-level or variant-level design description (or the
ICD) it was derived from, and how "what was derived from this SSDD?" is
answered from the graph (`derived_from`). The link is made only to a
document the baseline lists; a document cited but not ingested yet is
reported (`sources_not_in_graph`) and linked at the next graph reload after
it is.

Every extracted vertex records `source_artifact` (the document it came
from), so reloading a document first removes what its previous revision
contributed: a deleted requirement doesn't linger.

The formats it reads are the ones the manual asks SEs to write:

    in an SSDD:
    - **SYS-SSDD-SUSP-040** The Suspension/Steering system shall prevent wheel lock-up ...
      Verification: T | Traces to: SW-SRS-BRK-010

    in an SRS:
    - **SW-SRS-BRK-060** The software shall release brake pressure ...
      (continuation lines indented)
      Verification: T | Traces to: SYS-SSDD-SUSP-040

    ## TC-BRK-011 — Pressure release time on incipient wheel lock-up
    Verifies: SW-SRS-BRK-011.
    Method: Test.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from .baseline import Baseline, Edge, Vertex
from .graphstores.base import GraphStore
from .readers import read_document

# An id: letters, one or more middle parts, three digits. SRS-BRK-011, TC-BRK-011, SYS-SSDD-SUSP-040.
ID_FORM = r"[A-Z]+(?:-[A-Z0-9]+)+?-\d{3}"
_REQ_LINE = re.compile(rf"^- \*\*(?P<id>{ID_FORM})\*\*\s*(?P<text>.*)$")
_SECTION = re.compile(r"^#{2,6}\s+(?P<title>.+)$")
_TC_HEAD = re.compile(r"^#{2,6}\s+(?P<id>TC-[A-Z0-9]+-\d{3})\s*[—–-]\s*(?P<title>.+)$")
_FIELD = re.compile(r"^(?P<key>Verifies|Method|Steps|Pass criteria):\s*(?P<value>.*)$", re.I)
_ID = re.compile(rf"\b{ID_FORM}\b")
# A requirement's id: 010-099 after SRS-<code>- or SSDD-<code>-; 001-009 are documents (the ontology's Requirement.id_pattern).
_REQUIREMENT = re.compile(r"^((SYS|SW)-)?(SRS|SSDD)-[A-Z0-9]+-0[1-9]\d$")
# One entry of a Traces to: line that points at a document, with or without a section: "SSDD-LTV-001 §4", "ICD-BRK-001".
_DOC_REF = re.compile(rf"(?P<doc>{ID_FORM})(?:\s*§\s*(?P<sec>\d+(?:\.\d+)*))?")
# The attribute line under a requirement (SE manual §9.4):
#   Safety: SwCI 2 | Timing: 20 ms max | Verification: T | Traces to: SSF-ENG-01 | Basis: MIL-STD-882E 4.4.2
#   `Derived from:` is read as `Traces to:` (a software requirement may say "Derived from: SYS-SSDD-SUSP-040").
_ATTR = re.compile(r"^(?P<key>Safety|Timing|Verification|Traces to|Derived from|Basis|Level):\s*(?P<value>.*)$", re.I)
_LISTS = {"traces_to", "basis", "verification"}
_SAME_AS = {"derived_from": "traces_to"}


def read_attributes(line: str) -> dict | None:
    """The attributes on one attribute line, or None if it isn't one."""
    parts = [p.strip() for p in line.strip().split("|")]
    found = [_ATTR.match(p) for p in parts]
    if not parts or not all(found):
        return None
    out = {}
    for m in found:
        key, value = m["key"].lower().replace(" ", "_"), m["value"].strip().rstrip(".")
        key = _SAME_AS.get(key, key)
        if key in _LISTS:           # both lines on one requirement add up
            out[key] = out.get(key, []) + [v.strip() for v in re.split(r"[,;]", value) if v.strip() and v.strip() not in out.get(key, [])]
        else:
            out[key] = value
    return out


@dataclass
class Extracted:
    vertices: list[Vertex] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)


def _short(text: str, n: int = 90) -> str:
    first = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0]
    return first if len(first) <= n else first[: n - 1].rstrip() + "…"


LEVELS = ("system", "software")
_LEVEL_WORDS = {"system": "system", "sys": "system", "software": "software", "sw": "software"}
DEFAULT_CLASSIFICATION = {"order": ["system", "software"], "stated_in": {"system": "ssdd", "software": "srs"}, "id_marker": {"system": "SYS", "software": "SW"}, "unmarked": "system", "default": "software", "subjects": {
    "software": ["software", "firmware", "csci", "application", "program", "code", "algorithm", "task"],
    "system": ["system", "subsystem", "vehicle", "ecu", "unit", "module", "controller", "hardware", "equipment"]}}


def classification_rules() -> dict:
    """The ontology's `requirement_classification` (the built-in one if the ontology cannot be read)."""
    try:
        from .ontology import default_ontology
        rules = default_ontology().requirement_classification()
        return rules if rules["subjects"] and rules["id_marker"] else {**DEFAULT_CLASSIFICATION, **{k: v for k, v in rules.items() if v}}
    except Exception:
        return DEFAULT_CLASSIFICATION


def level_above(level: str | None, rules: dict | None = None) -> str | None:
    """The level a requirement of `level` sits one below: "system" for "software", None for the top level."""
    order = (rules or classification_rules()).get("order") or list(LEVELS)
    return order[order.index(level) - 1] if level in order and order.index(level) > 0 else None


def tier(level: str | None, rules: dict | None = None) -> int | None:
    """How deep a level is: 1 system, 2 software."""
    order = (rules or classification_rules()).get("order") or list(LEVELS)
    return order.index(level) + 1 if level in order else None


def stated_in(rules: dict | None = None) -> dict[str, str]:
    """{level: the document type that states requirements of it}: {"system": "ssdd", "software": "srs"}."""
    return (rules or classification_rules()).get("stated_in") or DEFAULT_CLASSIFICATION["stated_in"]


def level_of_document(doc_type: str | None, rules: dict | None = None) -> str | None:
    """The level of the requirements a document of this type states: "ssdd" -> "system", "srs" -> "software"."""
    return next((level for level, t in stated_in(rules).items() if t == str(doc_type or "").lower()), None)


def flow_links(requirements: dict[str, dict], rules: dict | None = None) -> list[tuple[str, str]]:
    """Every (lower, upper) pair among `requirements` {id: props}: a requirement and the requirement of the
    level above it that it sits under. Stated on either side: the lower one names the upper on its
    Traces to: line, or the upper one names the lower on its own. Both must be in `requirements`."""
    rules = rules or classification_rules()
    level = {i: p.get("level") for i, p in requirements.items()}
    out = {}
    for i, p in requirements.items():
        for other in dict.fromkeys(x for ref in p.get("traces_to") or [] for x in _ID.findall(ref)):
            if other == i or other not in level:
                continue
            if level[other] == level_above(level[i], rules):
                out[(i, other)] = True                      # written on the lower requirement
            elif level[i] == level_above(level[other], rules):
                out[(other, i)] = True                      # written on the upper requirement
    return sorted(out)


def parents_of(requirement_id: str, requirements: dict[str, dict], rules: dict | None = None) -> list[str]:
    """The requirements `requirement_id` sits under, among `requirements` {id: props}."""
    return [upper for lower, upper in flow_links(requirements, rules) if lower == requirement_id]


def without_parent(requirements: dict[str, dict], others: dict[str, dict] | None = None, rules: dict | None = None) -> list[str]:
    """The requirements that should sit under one of the level above and are joined to none that exists:
    in practice, software requirements with no system requirement. `requirements`: {id: props} to judge;
    `others`: {id: props} of every other requirement that exists (the graph)."""
    rules = rules or classification_rules()
    everything = {**(others or {}), **requirements}
    has = {lower for lower, _ in flow_links(everything, rules)}
    return sorted(i for i, p in requirements.items() if level_above(p.get("level"), rules) and i not in has)


def stated_level(value: str | None) -> str | None:
    """`Level:` as written -> "system" | "software", or None when it is neither."""
    return _LEVEL_WORDS.get(re.sub(r"\s+requirement$", "", str(value or "").strip().lower()))


def shall_subject(text: str) -> str:
    """The words that say WHO shall: the clause just before the first "shall".
    "On detection of a fault, the software shall revert ..." -> "the software"."""
    m = re.search(r"^(?P<before>.*?)\bshall\b", text, re.I | re.S)
    if not m:
        return ""
    clause = re.split(r"[,;:]", m["before"])[-1]
    return " ".join(clause.lower().split())


def _doc_tokens(rules: dict | None = None) -> dict[str, str]:
    """{the document-type part of a requirement id: its level}: {"SSDD": "system", "SRS": "software"}."""
    return {str(t).upper(): level for level, t in stated_in(rules).items()}


def id_parts(requirement_id: str, rules: dict | None = None) -> tuple[str | None, str]:
    """(marker, the id without it): "SYS-SSDD-SUSP-040" -> ("SYS", "SSDD-SUSP-040"); "SW-SRS-BRK-010" ->
    ("SW", "SRS-BRK-010"); "SRS-BRK-011" -> (None, "SRS-BRK-011"). Only a known marker in front of a
    document-type part (SRS-, SSDD-) in a four-part id counts."""
    parts = str(requirement_id).upper().split("-")
    rules = rules or classification_rules()
    if len(parts) == 4 and parts[1] in _doc_tokens(rules) and parts[0] in set(rules["id_marker"].values()):
        return parts[0], "-".join(parts[1:])
    return None, str(requirement_id).upper()


def level_of_id(requirement_id: str, rules: dict | None = None) -> str | None:
    """The level a requirement id announces: a SYS- marker system, a SW- marker software; with no marker,
    the level of the document type it names (SRS-… software, SSDD-… system). None when it is neither."""
    rules = rules or classification_rules()
    marker, plain = id_parts(requirement_id, rules)
    if marker:
        return next(level for level, m in rules["id_marker"].items() if m == marker)
    m = re.fullmatch(r"([A-Z]+)-[A-Z0-9]+-\d{3}", plain)
    return _doc_tokens(rules).get(m[1]) if m else None


def id_for(requirement_id: str, level: str, rules: dict | None = None) -> str:
    """The same id marked for a level: id_for("SRS-BRK-050", "software") -> "SW-SRS-BRK-050",
    id_for("SSDD-SUSP-040", "system") -> "SYS-SSDD-SUSP-040". The document part is kept."""
    rules = rules or classification_rules()
    marker, plain = rules["id_marker"].get(level), id_parts(requirement_id, rules)[1]
    return f"{marker}-{plain}" if marker and plain.split("-")[0] in _doc_tokens(rules) else str(requirement_id)


def classify(text: str, attrs: dict | None = None, rules: dict | None = None, requirement_id: str | None = None) -> tuple[str, str]:
    """(level, how it was decided) for one requirement.
    With `requirement_id`, an id that announces a level decides: how = "id".
    Otherwise, and for the cross-check (call it without the id): "stated"
    (its `Level:`), "wording" (the subject of its shall) or "assumed" (the
    default). A software word in the subject wins: "the ECU software shall"
    is a software requirement."""
    rules = rules or classification_rules()
    if requirement_id and (by_id := level_of_id(requirement_id, rules)):
        return by_id, "id"
    said = stated_level((attrs or {}).get("level"))
    if said:
        return said, "stated"
    subject = shall_subject(text)
    for level in ("software", *[k for k in rules["subjects"] if k != "software"]):
        if any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", subject) for w in rules["subjects"].get(level, [])):
            return level, "wording"
    return rules["default"], "assumed"


def read_requirements(text: str, artifact_id: str, subsystem: str, rules: dict | None = None,
                      doc_type: str = "srs") -> Extracted:
    """The requirements stated in an SRS (software requirements) or an SSDD (system requirements).
    The document type decides the level (`level`, `level_source` "document"). When the id announces the
    other level, or the `Level:` line or the wording says the other, `level_expected` and
    `level_expected_by` ("id" | "stated" | "wording") record that for the review. `subsystem` is what the
    document is attached to: the SRS's subsystem, the SSDD's system or variant."""
    out, section, cur = Extracted(), "", None
    rules = rules or classification_rules()
    of_document = level_of_document(doc_type, rules)

    def close():
        if cur:
            body = " ".join(cur["lines"]).strip()
            level, how = (of_document, "document") if of_document else classify(body, cur["attrs"], rules, cur["id"])
            attrs = {k: v for k, v in cur["attrs"].items() if k != "level"}
            said, said_by = classify(body, cur["attrs"], rules)             # the cross-checks: the id, the Level: line, the wording
            if cur["attrs"].get("level") and said_by != "stated":
                attrs["level_as_written"] = cur["attrs"]["level"]       # e.g. "Level: hardware": reported by the review
            by_id = level_of_id(cur["id"], rules)
            if how == "document" and id_parts(cur["id"], rules)[0] and by_id != level:
                attrs.update(level_expected=by_id, level_expected_by="id")      # a SYS- id in an SRS, a SW- id in an SSDD
            elif how in ("id", "document") and said_by in ("stated", "wording") and said != level:
                attrs.update(level_expected=said, level_expected_by=said_by)
            out.vertices.append(Vertex("Requirement", {
                "id": cur["id"], "name": _short(body), "text": body, "level": level, "level_source": how,
                "tier": tier(level, rules), "section": cur["section"], "source_artifact": artifact_id, "subsystem": subsystem, **attrs}))
            out.edges += [Edge(cur["id"], artifact_id, "SPECIFIED_IN"), Edge(cur["id"], subsystem, "ALLOCATED_TO")]
            # Requirement ids on its Traces to: line. A software requirement names the system requirement it sits
            # under; a system requirement names the SRS requirements that implement it. Either way the link is
            # stored software -> system, and kept only if the other requirement exists (load_traceability).
            named = [p for p in dict.fromkeys(p for ref in cur["attrs"].get("traces_to", []) for p in _ID.findall(ref))
                     if p != cur["id"]]
            if level_above(level, rules):
                out.edges += [Edge(cur["id"], p, "DERIVED_FROM") for p in named]
            else:
                out.edges += [Edge(p, cur["id"], "DERIVED_FROM") for p in named
                              if _REQUIREMENT.match(p) and level_above(level_of_id(p, rules), rules) == level]
            # A parent that is written as a document, with the sections cited; kept only if that document is in the baseline.
            cited: dict[str, list[str]] = {}
            for ref in cur["attrs"].get("traces_to", []):
                if (m := _DOC_REF.fullmatch(ref.strip())) and m["doc"] != artifact_id and not _REQUIREMENT.match(m["doc"]):
                    cited.setdefault(m["doc"], [])
                    if m["sec"] and m["sec"] not in cited[m["doc"]]:
                        cited[m["doc"]].append(m["sec"])
            out.edges += [Edge(cur["id"], doc, "SOURCED_FROM", {"sections": secs}) for doc, secs in cited.items()]

    for line in text.splitlines():
        if m := _SECTION.match(line):
            close(); cur = None
            section = m["title"].strip()
        elif m := _REQ_LINE.match(line):
            close()
            cur = {"id": m["id"], "lines": [m["text"]], "section": section, "attrs": {}}
        elif cur and line.startswith("  ") and line.strip():
            attrs = read_attributes(line)
            if attrs is not None:
                cur["attrs"].update(attrs)
            else:
                cur["lines"].append(line.strip())
        elif cur and not line.strip():
            close(); cur = None
    close()
    return out


def read_test_cases(text: str, artifact_id: str) -> Extracted:
    out, cur = Extracted(), None

    def close():
        if cur:
            refs = _ID.findall(cur["fields"].get("verifies", ""))
            out.vertices.append(Vertex("TestCase", {
                "id": cur["id"], "name": cur["title"], "method": cur["fields"].get("method", "").rstrip("."),
                "verifies": refs, "pass_criteria": cur["fields"].get("pass criteria", ""),
                "source_artifact": artifact_id}))
            out.edges.append(Edge(cur["id"], artifact_id, "SPECIFIED_IN"))
            out.edges += [Edge(cur["id"], r, "VERIFIES") for r in refs]

    key = None
    for line in text.splitlines():
        if m := _TC_HEAD.match(line):
            close()
            cur, key = {"id": m["id"], "title": m["title"].strip(), "fields": {}}, None
        elif _SECTION.match(line):
            close(); cur = None
        elif line.lstrip().startswith(">"):
            continue                                      # a quoted note or a figure block: not part of a field
        elif cur and (m := _FIELD.match(line.strip())):
            key = m["key"].lower()
            cur["fields"][key] = m["value"].strip()
        elif cur and key and line.strip():
            cur["fields"][key] += " " + line.strip()      # a field continued on the next line
    close()
    return out


def extract(baseline: Baseline, documents_dir: Path, only: set[str] | None = None) -> Extracted:
    """Software requirements from every SRS, system requirements from every SSDD, and
    test cases from every STD the baseline lists (or only the artifact ids in `only`)."""
    out, rules = Extracted(), classification_rules()
    for rel, facts in baseline.artifact_index().items():
        if only is not None and facts["artifact_id"] not in only:
            continue
        path = documents_dir / rel
        if not path.exists():
            continue
        t = facts["artifact_type"]
        if level_of_document(t, rules):
            part = read_requirements(read_document(path), facts["artifact_id"], facts["subsystem_id"], rules, t)
        elif t == "std":
            part = read_test_cases(read_document(path), facts["artifact_id"])
        else:
            continue
        out.vertices += part.vertices
        out.edges += part.edges
    return out


def kept_links(edges: list[Edge], known: set[str], requirement_ids: set[str], document_ids: set[str]) -> list[Edge]:
    """The links read out of the documents that go into the graph, each once: both ends
    exist, a DERIVED_FROM joins two requirements and a SOURCED_FROM ends at a document."""
    kept = [e for e in edges if e.to_eid in known and e.from_eid in known
            and (e.type != "DERIVED_FROM" or (e.to_eid in requirement_ids and e.from_eid in requirement_ids))
            and (e.type != "SOURCED_FROM" or e.to_eid in document_ids)]
    seen: set = set()
    return [e for e in kept if not ((key := (e.from_eid, e.type, e.to_eid)) in seen or seen.add(key))]


def load_traceability(graph: GraphStore, baseline: Baseline, documents_dir: Path,
                      only: set[str] | None = None) -> dict:
    """Replace what the given documents contribute to the graph. Edges to a
    requirement that doesn't exist (a test that cites a typo) are not stored:
    the TestCase keeps the reference in `verifies`, and `unresolved` reports it.
    Returns counts plus the unresolved references."""
    ex = extract(baseline, documents_dir, only)
    if only is not None:
        # A link between requirements of two documents (software requirement -> the system requirement of an
        # SSDD) may be written in the document that is NOT being reloaded: read those again too.
        mine = {v.eid for v in ex.vertices}
        have = {(e.from_eid, e.type, e.to_eid) for e in ex.edges}
        ex.edges += [e for e in extract(baseline, documents_dir).edges if e.type in ("DERIVED_FROM", "VERIFIES")
                     and (e.from_eid in mine or e.to_eid in mine) and (e.from_eid, e.type, e.to_eid) not in have]
    sources = {v.props["source_artifact"] for v in ex.vertices} | (only or set())
    for src in sources:
        graph.remove_derived(src)
    known = ({v.eid for v in baseline.vertices} | {v.eid for v in ex.vertices}
             | graph.existing_ids("Requirement") | graph.existing_ids("DesignArtifact"))
    requirement_ids = {v.eid for v in ex.vertices if v.label == "Requirement"} | graph.existing_ids("Requirement")
    document_ids = {v.eid for v in baseline.vertices if v.label == "DesignArtifact"} | graph.existing_ids("DesignArtifact")
    # DERIVED_FROM only between requirements, SOURCED_FROM only to a document: a parent that is a safety function or a
    # typo is not a link, and a document that is not in the baseline has no vertex to link to.
    edges = kept_links(ex.edges, known, requirement_ids, document_ids)
    doc_form = _document_form()
    not_in_graph = [{"requirement": e.from_eid, "cites": e.to_eid} for e in ex.edges
                    if e.type == "SOURCED_FROM" and e.to_eid not in document_ids and doc_form.match(e.to_eid)]
    unresolved = [{"test_case": e.from_eid, "cites": e.to_eid} for e in ex.edges
                  if e.type == "VERIFIES" and e.to_eid not in known]
    graph.load(Baseline(metadata={}, vertices=ex.vertices, edges=edges, artifacts=[]))
    by_level = lambda level: sum(v.label == "Requirement" and v.props.get("level") == level for v in ex.vertices)  # noqa: E731
    return {"requirements": sum(v.label == "Requirement" for v in ex.vertices),
            "system_requirements": by_level("system"), "software_requirements": by_level("software"),
            "traces": sum(e.type == "DERIVED_FROM" for e in edges),         # software requirement -> the system requirement it is derived from
            "derived": sum(e.type == "DERIVED_FROM" for e in edges),
            "sourced": sum(e.type == "SOURCED_FROM" for e in edges), "sources_not_in_graph": not_in_graph,
            "test_cases": sum(v.label == "TestCase" for v in ex.vertices),
            "verifies": sum(e.type == "VERIFIES" for e in edges), "unresolved": unresolved}


# ── Requirements and the documents they were derived from ────────────────────

def _document_form() -> "re.Pattern":
    """The form of a document id (the ontology's DesignArtifact.id_pattern)."""
    try:
        from .ontology import default_ontology
        return re.compile(default_ontology().classes["DesignArtifact"]["id_pattern"])
    except Exception:
        return re.compile(r"^(ICD|SRS|SDD|SSDD|STD|STP|STR)-[A-Z0-9]+-00[1-9]$")


def sources_of(snapshot: dict, requirement_id: str) -> list[dict]:
    """The documents a requirement was derived from: [{"document", "name", "type", "attached_to", "sections"}]."""
    V = {v["eid"]: v for v in snapshot["vertices"]}
    owner = {e["to_eid"]: e["from_eid"] for e in snapshot["edges"] if e["type"] == "HAS_ARTIFACT"}
    return [{"document": e["to_eid"], "name": V.get(e["to_eid"], {}).get("props", {}).get("name", ""),
             "type": V.get(e["to_eid"], {}).get("props", {}).get("artifact_type", ""),
             "attached_to": owner.get(e["to_eid"]), "sections": list(e.get("props", {}).get("sections") or [])}
            for e in snapshot["edges"] if e["type"] == "SOURCED_FROM" and e["from_eid"] == requirement_id]


def derived_from(snapshot: dict, document_id: str) -> list[dict]:
    """The requirements derived from a document, with where each landed:
    [{"requirement", "level", "text", "sections", "allocated_to", "specified_in"}], by requirement id."""
    V = {v["eid"]: v for v in snapshot["vertices"]}
    out = []
    for e in snapshot["edges"]:
        if e["type"] == "SOURCED_FROM" and e["to_eid"] == document_id:
            p = V.get(e["from_eid"], {}).get("props", {})
            out.append({"requirement": e["from_eid"], "level": p.get("level"), "text": p.get("text", ""),
                        "sections": list(e.get("props", {}).get("sections") or []),
                        "allocated_to": p.get("subsystem"), "specified_in": p.get("source_artifact")})
    return sorted(out, key=lambda r: r["requirement"])
