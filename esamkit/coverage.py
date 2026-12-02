"""
Coverage — does the document a question NEEDS actually exist?

Vector search can't answer that: a document that doesn't exist has no
vectors, so search just returns the closest thing that DOES exist. Ask "how
is SW-SRS-BRK-011 tested?" with no test description loaded and the best match
is the requirement itself, which reads like an answer. A model handed that
chunk will happily write a plausible test procedure.

The graph knows which documents each subsystem has. So before the model sees
anything, we work out (1) which document TYPE would answer the question and
(2) which SUBSYSTEM it's about, and ask the graph whether that document
exists. If not, the prompt says so in plain words (see hybrid.py).

Step (1) reads the ontology (data/ontology/esam_ontology.yaml): each
document type lists the words that mean it would answer a question, plus its
synonyms. Step (2) matches subsystem names and their baseline `aliases`.
Both are SE-owned data, not code.
"""

import re

from .graphstores.base import GraphStore
from .ontology import Ontology, default_ontology


def _says(text: str, phrase: str) -> bool:
    # Match at the START of a word: "verif" matches "verified", "test" matches
    # "tests", but "irs" does not match inside "first".
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase), text) is not None


def doc_types_needed(question: str, onto: Ontology | None = None) -> list[str]:
    q = question.lower()
    cues = (onto or default_ontology()).doc_type_cues()
    return [t for t, words in cues.items() if any(_says(q, w) for w in words)]


def mentioned_subsystems(question: str, subsystems: list[dict]) -> list[str]:
    """Subsystems named in the question, by full name, by any alias
    ("ECM", "brake ECU"), or by id without its prefix ("DCL").
    `subsystems` = [{"eid", "name", "aliases"?}]."""
    q = question.lower()
    found = []
    for s in subsystems:
        names = [s["name"], s["eid"].removeprefix("SUB-"), *s.get("aliases", [])]
        if any(re.search(r"(?<![a-z0-9])" + re.escape(n.lower()) + r"(?![a-z0-9])", q) for n in names if n):
            found.append(s["eid"])
    return found


def missing_documents(graph: GraphStore, subsystem_eids: list[str], doc_types: list[str]) -> list[dict]:
    """[{eid, doc_type}] for every (subsystem, type) pair with no such document.
    A system-level document (an SSDD attached to the subsystem's
    system or to the vehicle) counts: it covers the subsystems under it."""
    missing = []
    for t in doc_types:
        gaps = {r["eid"] for r in graph.artifact_gaps(t)}
        for e in subsystem_eids:
            if e in gaps and not _held_above(graph, e, t):
                missing.append({"eid": e, "doc_type": t})
    return missing


def _held_above(graph: GraphStore, eid: str, doc_type: str) -> bool:
    """Does something this subsystem is part of (its system, the vehicle) have a document of this type?"""
    try:
        above = {r["eid"] for r in graph.ancestors(eid)}
        snap = graph.snapshot()
    except Exception:
        return False
    return any(e["type"] == "HAS_ARTIFACT" and e["from_eid"] in above
               and (e.get("props") or {}).get("artifact_type") == doc_type for e in snap["edges"])


# ── What every entry must have under the ontology's rules, and whether it has it ──
# One place for the health report, the Cockpit, the crew's coverage tool and the baseline commands, so they all
# say the same thing about a subsystem, a system and a vehicle.

def snapshot_of_baseline(baseline) -> dict:
    """A loaded baseline (esamkit.baseline.Baseline) in the shape of a graph snapshot."""
    return {"vertices": [{"eid": v.eid, "label": v.label, "props": dict(v.props)} for v in baseline.vertices],
            "edges": [{"from_eid": e.from_eid, "to_eid": e.to_eid, "type": e.type, "props": dict(e.props)}
                      for e in baseline.edges]}


def document_needs(snapshot: dict, onto: Ontology | None = None) -> dict[str, dict]:
    """For every entry some rule applies to (a subsystem, a system, a vehicle):

        {eid: {"class", "name", "safety_critical", "required": {doc_type: {
            "why": [...],                          the rules that ask for it
            "documents": [ids attached to it],
            "covered_by": [{"document", "on"}],    documents of the type on what it is part of
            "missing": True when it has neither}}}}

    A system or a vehicle is judged by what is under it: `software` when a
    subsystem under it has an os_class, `safety_critical` when one is,
    `has_interfaces` when one has an interface."""
    from .ontology import rule_classes
    onto = onto or default_ontology()
    V = {v["eid"]: v for v in snapshot["vertices"]}
    parent = {e["from_eid"]: e["to_eid"] for e in snapshot["edges"] if e["type"] == "PART_OF"}
    linked = {e[k] for e in snapshot["edges"] if e["type"] == "INTERFACES_WITH" for k in ("from_eid", "to_eid")}
    has: dict[str, dict[str, list[str]]] = {}
    for e in snapshot["edges"]:
        if e["type"] == "HAS_ARTIFACT" and e["to_eid"] in V:
            kind = str(V[e["to_eid"]]["props"].get("artifact_type") or "").lower()
            has.setdefault(e["from_eid"], {}).setdefault(kind, []).append(e["to_eid"])

    def chain(eid: str) -> list[str]:
        out, at, seen = [], parent.get(eid), set()
        while at and at not in seen:
            out.append(at)
            seen.add(at)
            at = parent.get(at)
        return out

    under: dict[str, list[dict]] = {}                    # every subsystem under each entry above it
    for eid, v in V.items():
        if v["label"] == "Subsystem":
            for up in chain(eid):
                under.setdefault(up, []).append(v)

    classes = {c for rule in onto.rules.get("required_documents", []) for c in rule_classes(rule)}
    out: dict[str, dict] = {}
    for eid, v in V.items():
        if v["label"] not in classes:
            continue
        if v["label"] == "Subsystem":
            props, ifaces = v["props"], eid in linked
            critical = v["props"].get("safety_critical") is True
        else:
            below = under.get(eid, [])
            critical = any(s["props"].get("safety_critical") is True for s in below)
            props = {"os_class": next((s["props"]["os_class"] for s in below if s["props"].get("os_class")), None),
                     "safety_critical": critical}
            ifaces = any(s["eid"] in linked for s in below)
        need = {}
        for kind, why in onto.required_documents(props, ifaces, v["label"]).items():
            own = sorted(has.get(eid, {}).get(kind, []))
            above = [{"document": d, "on": up} for up in chain(eid) for d in sorted(has.get(up, {}).get(kind, []))]
            need[kind] = {"why": why, "documents": own, "covered_by": above, "missing": not own and not above}
        out[eid] = {"class": v["label"], "name": v["props"].get("name", ""), "safety_critical": critical, "required": need}
    return out


def needs_lines(eid: str, needs: dict[str, dict], onto: Ontology | None = None) -> list[str]:
    """What one entry must have, as lines of text for a command's output."""
    onto = onto or default_ontology()
    entry = needs.get(eid)
    if not entry or not entry["required"]:
        return []
    lines = []
    for kind, r in entry["required"].items():
        name = onto.document_types.get(kind, {}).get("name", "")
        state = ("has " + ", ".join(r["documents"]) if r["documents"] else
                 "covered by " + ", ".join(f"{c['document']} (on {c['on']})" for c in r["covered_by"]) if r["covered_by"]
                 else "MISSING")
        lines.append(f"  {kind.upper():<5} {state:<34} {name}: {' '.join(r['why'])}")
    return lines
