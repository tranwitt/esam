"""
The ESAM ontology (data/ontology/esam_ontology.yaml) and a checker that holds
the baseline to it.

    python -m esamkit.ontology            # check the baseline; exit 1 on errors

The ontology is the programme's vocabulary: which kinds of things, links,
values and documents may exist, and what each kind of subsystem must have.
The checker reads the RAW baseline YAML, not esamkit.baseline's parsed form,
because the loader silently drops attributes it doesn't know. A misspelt
`safty_critical: true` would vanish without a trace; here it's reported.

Findings are errors (the baseline breaks a rule of the vocabulary) or
warnings (allowed, but probably a mistake). Nothing here touches a database.
"""

import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from .config import settings

# YAML keys that hold children, by class: they are structure, not attributes.
_CHILDREN = {"Vehicle": ("families", "VehicleFamily"), "VehicleFamily": ("variants", "Variant"),
             "Variant": ("systems", "System"), "System": ("subsystems", "Subsystem"),
             "Subsystem": ("functions", "Function")}


def _vehicles(data: dict) -> list[dict]:
    """`vehicle:` and, when there are more, the entries of `vehicles:` (see esamkit/baseline.py)."""
    first = data.get("vehicle")
    return ([first] if first else []) + list(data.get("vehicles") or [])


_WBS = re.compile(r"^\d+(\.\d+[a-z]?)*$")


@dataclass
class Finding:
    level: str      # "error" | "warning"
    where: str      # the entity id, or a section name
    message: str

    def __str__(self) -> str:
        return f"{'✗' if self.level == 'error' else '!'} {self.where}: {self.message}"


class Ontology:
    def __init__(self, data: dict):
        self.data = data
        self.value_sets: dict = data.get("value_sets", {})
        self.classes: dict = data.get("classes", {})
        self.relationships: dict = data.get("relationships", {})
        self.document_types: dict = data.get("document_types", {})
        self.rules: dict = data.get("rules", {})
        self.placement: dict = data.get("placement", {})
        std = dict(data.get("wbs_standard") or {})
        if std:                                             # YAML keys may come as text
            std["vehicle_elements"] = {int(k): v for k, v in (std.get("vehicle_elements") or {}).items()}
            std["variant_elements"] = {int(k): v for k, v in (std.get("variant_elements") or {}).items()}
            std.setdefault("vehicle", "1.0")
            std.setdefault("lead_variant", 1)
            std.setdefault("other_from", max(std["variant_elements"], default=0) + 2)
        self.wbs_standard: dict = std

    def allowed(self, value_set: str) -> set[str]:
        if value_set == "document_types":
            return set(self.document_types)
        return {str(k) for k in self.value_sets.get(value_set, {})}

    # ── Used by the rest of ESAM ──

    def doc_type_cues(self) -> dict[str, list[str]]:
        """document type -> lower-case words in a question that mean this type
        would answer it: its `answers` plus its synonyms ("test procedure")."""
        return {t: [c.lower() for c in d.get("answers", []) + d.get("synonyms", [])]
                for t, d in self.document_types.items()}

    def required_documents(self, props: dict, has_interfaces: bool, cls: str = "Subsystem") -> dict[str, list[str]]:
        """What an entry of class `cls` must have under the rules:
        {doc_type: [why, ...]}, in document_types order. A rule applies to
        the classes in its `applies_to` (a subsystem when it names none).
        `props` are the entry's attributes; for a system or a vehicle,
        os_class and safety_critical stand for "something under it has
        software / is safety-critical" (see esamkit/coverage.py)."""
        facts = {"software": bool(props.get("os_class")),
                 "safety_critical": props.get("safety_critical") is True,
                 "has_interfaces": has_interfaces}
        out: dict[str, list[str]] = {}
        for rule in self.rules.get("required_documents", []):
            if cls in rule_classes(rule) and all(facts[c] for c in rule.get("when") or []):
                for t in rule["require"]:
                    out.setdefault(t, []).append(rule.get("why", ""))
        return {t: out[t] for t in self.document_types if t in out}

    def requirement_classification(self) -> dict:
        """How a requirement is told to be a system or a software requirement:
        {"order": [levels, highest first], "stated_in": {level: document type},
        "id_marker": {level: marker}, "unmarked": level, "default": level,
        "subjects": {level: [words]}}. The document that states it decides
        (an SSDD: system; an SRS: software); the marker in the id
        (SYS-SSDD-…, SW-SRS-…) and the wording are the cross-checks."""
        rc = self.data.get("requirement_classification") or {}
        return {"order": [str(x) for x in rc.get("order") or ["system", "software"]],
                "stated_in": {str(k): str(v).lower() for k, v in (rc.get("stated_in") or {"system": "ssdd", "software": "srs"}).items()},
                "id_marker": {k: str(v).upper() for k, v in (rc.get("id_marker") or {}).items()},
                "unmarked": rc.get("unmarked") or "software",
                "default": rc.get("default") or "software",
                "subjects": {k: [str(w).lower() for w in v or []] for k, v in (rc.get("subjects") or {}).items()}}

    def attach_classes(self, doc_type: str | None) -> list[str]:
        """The classes a document of this type may be attached to: the type's
        `attaches_to`, or the class DesignArtifact.attached_to names."""
        default = self.classes["DesignArtifact"]["attributes"]["attached_to"].get("class", "Subsystem")
        return list((self.document_types.get(str(doc_type or "").lower()) or {}).get("attaches_to") or [default])

    def required_types(self) -> list[str]:
        """Every document type some rule can require of a SUBSYSTEM, in document_types order
        (the columns of the coverage table; what a system or the vehicle needs is listed apart)."""
        wanted = {t for r in self.rules.get("required_documents", []) if "Subsystem" in rule_classes(r)
                  for t in r.get("require", [])}
        return [t for t in self.document_types if t in wanted]

    def check_self(self) -> list[Finding]:
        """The ontology's own consistency: every reference inside it resolves."""
        out = []

        def check_attr(where, spec):
            vs = spec.get("values")
            if vs and vs != "document_types" and vs not in self.value_sets:
                out.append(Finding("error", where, f"refers to unknown value set {vs!r}"))
            if spec.get("type") == "ref" and spec.get("class") not in self.classes:
                out.append(Finding("error", where, f"refers to unknown class {spec.get('class')!r}"))

        for cname, c in self.classes.items():
            for parent in c.get("part_of", []):
                if parent not in self.classes:
                    out.append(Finding("error", f"class {cname}", f"part_of unknown class {parent!r}"))
            for aname, spec in (c.get("attributes") or {}).items():
                check_attr(f"class {cname}.{aname}", spec)
        for rname, r in self.relationships.items():
            for end in r.get("from", []) + r.get("to", []):
                if end not in self.classes:
                    out.append(Finding("error", f"relationship {rname}", f"unknown class {end!r}"))
            for pname, spec in (r.get("properties") or {}).items():
                check_attr(f"relationship {rname}.{pname}", spec)
        levels, rc = set(self.value_sets.get("requirement_level") or {}), self.requirement_classification()
        for level in dict.fromkeys([rc["default"], rc["unmarked"], *rc["subjects"], *rc["id_marker"]]):
            if levels and level not in levels:
                out.append(Finding("error", "requirement_classification",
                                   f"{level!r} is not in value_sets.requirement_level ({', '.join(sorted(levels))})"))
        pattern = self.classes.get("Requirement", {}).get("id_pattern")
        for level in sorted(levels):
            marker = rc["id_marker"].get(level)
            if not marker:
                out.append(Finding("error", "requirement_classification", f"id_marker has no marker for {level} requirements"))
            elif pattern and not re.match(pattern, f"{marker}-SRS-X-010"):
                out.append(Finding("error", "requirement_classification",
                                   f"id_marker.{level} = {marker!r} does not fit classes.Requirement.id_pattern "
                                   f"({marker}-SRS-X-010 must match it)"))
        if len(set(rc["id_marker"].values())) < len(rc["id_marker"]):
            out.append(Finding("error", "requirement_classification", "two levels share one id marker"))
        owners = self.relationships.get("HAS_ARTIFACT", {}).get("from", [])
        for tname in self.document_types:
            for cname in self.attach_classes(tname):
                if cname not in self.classes:
                    out.append(Finding("error", f"document type {tname}", f"attaches_to unknown class {cname!r}"))
                elif cname not in owners:
                    out.append(Finding("error", f"document type {tname}",
                                       f"attaches_to {cname}, but HAS_ARTIFACT does not start from {cname}"))
        for i, rule in enumerate(self.rules.get("required_documents", []), 1):
            for t in rule.get("require", []):
                if t not in self.document_types:
                    out.append(Finding("error", f"rule {i}", f"requires unknown document type {t!r}"))
            owners = self.relationships.get("HAS_ARTIFACT", {}).get("from", [])
            for cls in rule_classes(rule):
                if cls not in owners:
                    out.append(Finding("error", f"rule {i}", f"applies to {cls!r}, which cannot have documents "
                                                             f"(HAS_ARTIFACT is from: {', '.join(owners)})"))
                for t in rule.get("require", []):
                    if t in self.document_types and cls in owners and cls not in self.attach_classes(t):
                        out.append(Finding("error", f"rule {i}", f"requires a {t.upper()} of every {cls}, but a {t.upper()} "
                                           f"may only be attached to: {', '.join(self.attach_classes(t))} "
                                           "(the rule could never be met)"))
            for cond in rule.get("when") or []:
                if cond not in ("software", "has_interfaces", "safety_critical"):
                    out.append(Finding("error", f"rule {i}", f"unknown condition {cond!r}"))
        return out


def load_ontology(path: Path | None = None) -> Ontology:
    return Ontology(yaml.safe_load((path or settings.ontology_yaml).read_text()))


@lru_cache(maxsize=1)
def default_ontology() -> Ontology:
    """The configured ontology, read once per process."""
    return load_ontology()


# ── Checking the baseline ────────────────────────────────────────────────────

def _check_value(onto: Ontology, where: str, name: str, value, spec: dict) -> list[Finding]:
    t, out = spec.get("type", "text"), []
    bad = lambda msg: out.append(Finding("error", where, f"{name} = {value!r}: {msg}"))  # noqa: E731
    if t == "boolean" and not isinstance(value, bool):
        bad("must be true or false")
    elif t == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            bad("must be a whole number")
        elif not spec.get("min", value) <= value <= spec.get("max", value):
            bad(f"must be between {spec.get('min')} and {spec.get('max')}")
    elif t == "enum":
        allowed = onto.allowed(spec["values"])
        if str(value) not in allowed:
            bad(f"not an allowed value; use one of {sorted(allowed)}")
    elif t == "wbs" and not _WBS.match(str(value)):
        bad("not a WBS code like 1.1.1.5")
    elif t == "text_list" and not (isinstance(value, list) and all(isinstance(v, str) and v for v in value)):
        bad("must be a list of names, e.g. [\"ECM\", \"engine ECU\"]")
    if spec.get("pattern") and isinstance(value, str) and not re.match(spec["pattern"], value):
        bad(f"doesn't match the required form {spec['pattern']}")
    return out


def _check_node(onto: Ontology, cname: str, node: dict, parent: dict | None, seen: dict) -> list[Finding]:
    cls, out = onto.classes[cname], []
    eid = node.get("id", f"<{cname} without id>")
    if "id" not in node:
        out.append(Finding("error", eid, "has no id"))
    elif not re.match(cls["id_pattern"], eid):
        out.append(Finding("error", eid, f"id doesn't match the {cname} form {cls['id_pattern']}"))
    if eid in seen:
        out.append(Finding("error", eid, f"id used twice (also a {seen[eid]})"))
    seen[eid] = cname
    if not node.get("name"):
        out.append(Finding("error", eid, "has no name"))

    attrs = cls.get("attributes") or {}
    child_key = _CHILDREN.get(cname, (None,))[0]
    for key, value in node.items():
        if key in ("id", "name") or key == child_key:
            continue
        if key not in attrs:
            out.append(Finding("warning", eid, f"attribute {key!r} is not in the ontology for {cname} "
                                               "(misspelt? or add it to the ontology)"))
            continue
        out += _check_value(onto, eid, key, value, attrs[key])
    candidate = node.get("status") == "candidate"          # read from a diagram, awaiting an SE
    for key, spec in attrs.items():
        if spec.get("required") and key not in node:
            out.append(Finding("warning", eid, f"candidate: required attribute {key!r} is still to be given by an SE")
                       if candidate else Finding("error", eid, f"required attribute {key!r} is missing"))

    # WBS codes must nest: a child's code extends its parent's. MIL-STD-881
    # writes the Level 1 root as "1.0", and its children as "1.1", "1.2", ...
    if parent and node.get("wbs_code") and parent.get("wbs_code"):
        root = re.sub(r"\.0$", "", str(parent["wbs_code"]))
        if not str(node["wbs_code"]).startswith(root + "."):
            out.append(Finding("error", eid, f"WBS {node['wbs_code']} doesn't sit under its parent's "
                                             f"{parent['wbs_code']}"))

    if child_key:
        child_class = _CHILDREN[cname][1]
        for child in node.get(child_key) or []:
            out += _check_node(onto, child_class, child, node, seen)
    return out


_PART = re.compile(r"^([1-9]\d?) of ([1-9]\d?)$")


def part_sets(artifacts: list[dict]) -> list[dict]:
    """Multi-part documents among the baseline's artifacts. Parts of one
    document share a type and an owner and each carries `part: "n of N"`.
    [{type, attached_to, total, totals, present: {n: [ids]}, missing: [n], documents: [ids]}]"""
    groups: dict[tuple, list[tuple[int, int, str]]] = {}
    for art in artifacts or []:
        m = _PART.match(str(art.get("part") or ""))
        if m:
            groups.setdefault((str(art.get("type", "")).lower(), art.get("attached_to")), []).append(
                (int(m[1]), int(m[2]), art.get("id", "?")))
    out = []
    for (dtype, owner), parts in sorted(groups.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        totals = sorted({t for _, t, _ in parts})
        total = max(totals)
        present: dict[int, list[str]] = {}
        for n, _, aid in sorted(parts):
            present.setdefault(n, []).append(aid)
        out.append({"type": dtype, "attached_to": owner, "total": total, "totals": totals, "present": present,
                    "missing": [n for n in range(1, total + 1) if n not in present],
                    "documents": [aid for _, _, aid in sorted(parts)]})
    return out


def _check_parts(artifacts: list[dict]) -> list[Finding]:
    out = []
    for art in artifacts or []:
        m = _PART.match(str(art.get("part") or ""))
        if m and int(m[1]) > int(m[2]):
            out.append(Finding("error", art.get("id", "?"), f"part = {art['part']!r}: the part number is larger than the number of parts"))
    for ps in part_sets(artifacts):
        where = f"{ps['type'].upper()} for {ps['attached_to']}"
        for n, ids in ps["present"].items():
            if len(ids) > 1:
                out.append(Finding("error", where, f"part {n} is claimed by more than one document: {', '.join(ids)}"))
        if len(ps["totals"]) > 1:
            out.append(Finding("warning", where, "its parts disagree on how many parts there are "
                                                 f"({', '.join(str(t) for t in ps['totals'])}): {', '.join(ps['documents'])}"))
        if ps["missing"]:
            out.append(Finding("warning", where, f"part{'s' if len(ps['missing']) > 1 else ''} "
                                                 f"{', '.join(str(n) for n in ps['missing'])} of {ps['total']} "
                                                 f"{'are' if len(ps['missing']) > 1 else 'is'} not in the baseline "
                                                 f"(have: {', '.join(ps['documents'])})"))
    return out


def _one_of(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def rule_classes(rule: dict) -> list[str]:
    """The classes a required-documents rule applies to: its `applies_to`, or a subsystem."""
    classes = rule.get("applies_to") or ["Subsystem"]
    return [classes] if isinstance(classes, str) else list(classes)


# ── The WBS numbers the standard fixes (the ontology's `wbs_standard`) ───────

def _words(name: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(name).lower())


def names_element(name: str, element: str) -> bool:
    """Is `name` a name for the standard's element? Yes when it is the
    element's name, contains it ("Vehicle Electronics (Vetronics)"), or is
    made of the parts the standard joins with "/" or "and" ("Hull",
    "Hull/Frame", "Drive Train", "Navigation")."""
    have, want = _words(name), _words(element)
    if not have:
        return False
    if any(have[i:i + len(want)] == want for i in range(len(have) - len(want) + 1)):
        return True
    if want[-1] == "assembly" and have == want[:-1]:           # "Turret" for "Turret Assembly"
        return True
    if "," in element:                                         # a list of activities, not of parts
        return False
    parts = [w for w in (_words(p) for p in re.split(r"/|\band\b", element.lower())) if w]
    mine = [w for w in (_words(p) for p in re.split(r"/|\band\b", str(name).lower())) if w]
    return all(m in parts for m in mine)                       # "Hull", "Hull/Frame", "Drive Train"


def standard_element(onto: "Ontology", name: str) -> int | None:
    """The number the standard gives a variant's element of this name
    (5 for "Suspension/Steering", 15 for a software release), or None when
    the table does not name it (then it is an "Other Subsystems" element)."""
    std = onto.wbs_standard
    hits = [n for n, element in std["variant_elements"].items() if names_element(name, element)]
    if len(hits) == 1:
        return hits[0]
    if not hits and std.get("software_release") and "software release" in " ".join(_words(name)):
        return std["software_release"]
    return None


def wbs_findings(onto: "Ontology", data: dict) -> list[Finding]:
    """Where the baseline's WBS codes depart from the standard's table: a
    warning each. Entries without a code yet (candidates) are passed over."""
    std = onto.wbs_standard
    if not std:
        return []
    ref, out = std.get("reference", "the WBS standard"), []
    vel, els = std["vehicle_elements"], std["variant_elements"]

    def last(code, parent_code):
        """The entry's own number when its code is its parent's plus one number, else None."""
        root = re.sub(r"\.0$", "", str(parent_code))
        m = re.fullmatch(rf"{re.escape(root)}\.(\d+)", str(code))
        return int(m[1]) if m else None

    def children(node, key, what):
        """(child, its number) for the children that have a code; reports codes that are not one level down, and repeats."""
        seen: dict[str, str] = {}
        for child in node.get(key) or []:
            code = child.get("wbs_code")
            if not code:
                continue
            if str(code) in seen:
                out.append(Finding("warning", child.get("id", "?"), f"WBS {code} is also {seen[str(code)]}'s: each {what} of "
                                                                     f"{node.get('id')} needs its own number"))
            seen.setdefault(str(code), child.get("id", "?"))
            n = last(code, node.get("wbs_code")) if node.get("wbs_code") else None
            if node.get("wbs_code") and n is None:
                out.append(Finding("warning", child.get("id", "?"), f"WBS {code} is not one level below {node.get('id')}'s "
                                                                     f"{node['wbs_code']} ({ref})"))
            yield child, n

    for veh in _vehicles(data):
        vid = veh.get("id", "?")
        if veh.get("wbs_code") and str(veh["wbs_code"]) != std["vehicle"]:
            out.append(Finding("warning", vid, f"WBS {veh['wbs_code']}: a ground vehicle system is {std['vehicle']} in {ref}. "
                                               "Each vehicle system has its own WBS, so a second one is 1.0 as well"))
        for fam, n in children(veh, "families", "family"):
            if n is not None and n not in vel:
                what = (f"from {std['vehicle'][:-1]}{std['first_common_element']} on are the common elements (Systems "
                        "Engineering, Program Management, ...)" if n >= std.get("first_common_element", 3) else "is not in the table")
                out.append(Finding("warning", fam.get("id", "?"),
                                   f"WBS {fam['wbs_code']} is not a vehicle element in {ref}: the vehicles are "
                                   + " and ".join(f"1.{k} {v}" for k, v in vel.items()) + f"; {what}"))
            for var, vn in children(fam, "variants", "variant"):
                lead = var.get("role") == "lead"
                if n == 1 and vn is not None and lead != (vn == std["lead_variant"]):
                    out.append(Finding("warning", var.get("id", "?"),
                                       f"WBS {var['wbs_code']} with role {var.get('role', 'derivative')!r}: in {ref} the lead "
                                       f"variant is {fam['wbs_code']}.{std['lead_variant']} and the other variants follow it"))
                for sysm, sn in children(var, "systems", "system"):
                    if sn in els and not names_element(sysm.get("name", ""), els[sn]):
                        out.append(Finding("warning", sysm.get("id", "?"),
                                           f"WBS {sysm['wbs_code']} is {els[sn]!r} in {ref}, not {sysm.get('name', '')!r}. A system "
                                           f"the table does not name is an 'Other Subsystems' element "
                                           f"({var['wbs_code']}.{std['other_from']} onwards)"))
                    elif sn is not None and sn not in els and sn != std.get("software_release") and sn < std["other_from"]:
                        out.append(Finding("warning", sysm.get("id", "?"), f"WBS {sysm['wbs_code']} is not in {ref}"))
                    elif sn is not None and sn >= std["other_from"] and (hit := standard_element(onto, sysm.get("name", ""))) \
                            and hit in els:
                        out.append(Finding("warning", sysm.get("id", "?"),
                                           f"WBS {sysm['wbs_code']}: {ref} gives {els[hit]!r} the number {var['wbs_code']}.{hit}"))
    return out


def find_node(data: dict, eid: str | None) -> tuple[str, dict] | None:
    """(class, node) of an id in the baseline's vehicle tree."""
    def walk(cname, node):
        if node.get("id") == eid:
            return cname, node
        key, child = _CHILDREN.get(cname, (None, None))
        for c in (node.get(key) or []) if key else []:
            if found := walk(child, c):
                return found
        return None
    if eid:
        for veh in _vehicles(data):
            if found := walk("Vehicle", veh):
                return found
    return None


def check_baseline(onto: Ontology, data: dict, documents_dir: Path | None = None) -> list[Finding]:
    """Check raw baseline YAML against the ontology. With `documents_dir`,
    also check that every listed document file exists and every file is listed."""
    seen: dict[str, str] = {}
    out = []
    for veh in _vehicles(data) or [{}]:
        out += _check_node(onto, "Vehicle", veh, None, seen)
    out += wbs_findings(onto, data)

    # Interfaces
    rel = onto.relationships["INTERFACES_WITH"]
    for i, iface in enumerate(data.get("interfaces") or [], 1):
        where = f"interface {i} ({iface.get('from')} → {iface.get('to')})"
        for end in ("from", "to"):
            if seen.get(iface.get(end)) != "Subsystem":
                out.append(Finding("error", where, f"{end!r} must be a subsystem in the baseline"))
        for key, spec in rel["properties"].items():
            if spec.get("required") and key not in iface:
                out.append(Finding("error", where, f"required property {key!r} is missing"))
            elif key in iface and iface[key] not in ("", None) and spec.get("type") == "enum":
                out += _check_value(onto, where, key, iface[key], spec)
        for key in iface:
            if key not in rel["properties"] and key not in ("from", "to", "notes"):
                out.append(Finding("warning", where, f"property {key!r} is not in the ontology"))
        if iface.get("type") == "signal" and not iface.get("message"):
            out.append(Finding("error", where, "a signal interface must name its message"))
        if iface.get("status") == "confirmed" and not iface.get("source_artifact"):
            out.append(Finding("warning", where, "confirmed, but no interface document is cited"))

    # Documents
    art_spec = onto.classes["DesignArtifact"]
    listed_files = set()
    arts = data.get("artifacts") or []
    art_type = {a.get("id"): a.get("type") for a in arts}
    for art in arts:
        aid = art.get("id", "<artifact without id>")
        if not re.match(art_spec["id_pattern"], aid):
            out.append(Finding("error", aid, f"document id doesn't match the form {art_spec['id_pattern']}"))
        elif art.get("type") and aid.split("-")[0].lower() != str(art["type"]).lower():
            out.append(Finding("error", aid, f"id says {aid.split('-')[0]} but type is {art['type']!r}"))
        if aid in seen:
            out.append(Finding("error", aid, f"id used twice (also a {seen[aid]})"))
        seen[aid] = "DesignArtifact"
        for key, spec in art_spec["attributes"].items():
            if key not in art:
                if spec.get("required"):
                    out.append(Finding("error", aid, f"required attribute {key!r} is missing"))
            elif spec.get("type") == "ref":
                # attached_to: the classes this document's type allows (a subsystem; for an SSDD also the vehicle or a system)
                classes = onto.attach_classes(art.get("type")) if key == "attached_to" else [spec["class"]]
                if seen.get(art[key]) not in classes:
                    out.append(Finding("error", aid, f"{key} = {art[key]!r} is not a {_one_of(classes)} in the baseline"))
            else:
                out += _check_value(onto, aid, key, art[key], spec)
        if art.get("file"):
            listed_files.add(art["file"])
            if documents_dir and not (documents_dir / art["file"]).exists():
                out.append(Finding("error", aid, f"file {art['file']!r} is listed but not in {documents_dir.name}/"))
    out += _check_parts(arts)
    for i, iface in enumerate(data.get("interfaces") or [], 1):
        src = iface.get("source_artifact")
        if src and art_type.get(src) != "icd":
            out.append(Finding("error", f"interface {i}", f"source_artifact {src!r} is not an ICD in the baseline"))
    if documents_dir and documents_dir.exists():
        from .readers import document_files
        for f in document_files(documents_dir):
            if f.name not in listed_files:
                out.append(Finding("warning", f.name, "file is in the documents folder but not listed in the baseline"))
    return out


def main() -> None:
    onto = load_ontology()
    data = yaml.safe_load(settings.baseline_yaml.read_text())
    findings = onto.check_self() + check_baseline(onto, data, settings.documents_dir)
    print(f"Ontology : {settings.ontology_yaml.relative_to(settings.ontology_yaml.parents[2])} "
          f"v{onto.data.get('metadata', {}).get('version', '?')}: {len(onto.classes)} classes, "
          f"{len(onto.relationships)} relationships, {len(onto.document_types)} document types")
    print(f"Baseline : {settings.baseline_yaml.relative_to(settings.baseline_yaml.parents[2])}\n")
    for f in findings:
        print(f"  {f}")
    errors = sum(f.level == "error" for f in findings)
    warnings = len(findings) - errors
    print(("\n" if findings else "  ") + f"{errors} errors, {warnings} warnings.")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
