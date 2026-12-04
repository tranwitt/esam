"""A requirement is a system requirement or a software requirement, and the DOCUMENT that states it decides
which (the ontology's requirement_classification.stated_in):

    a system requirement is made only from an SSDD      SYS-SSDD-SUSP-050
    an SRS holds software requirements only             SW-SRS-BRK-060   (an unmarked SRS-BRK-061 is accepted)

A software requirement sits one level below a system requirement. The two are joined by one DERIVED_FROM link,
software -> system, which either document may state on a `Traces to:` line. An id, a `Level:` line or wording
that says the other level is reported: the requirement is in the wrong document."""

import copy
import shutil
from dataclasses import replace

import pytest
import yaml

from esamkit.baseline import load_baseline
from esamkit.config import settings
from esamkit.coverage import missing_documents
from esamkit.intake import baseline_line, review_document
from esamkit.ontology import Ontology, check_baseline, default_ontology
from esamkit.traceability import (_ID, classify, extract, flow_links, id_for, id_parts, level_above, level_of_document, level_of_id,
                                  load_traceability, parents_of, read_requirements, shall_subject, stated_in, stated_level, tier,
                                  without_parent)
from test_graph_admin import FakeGraph

# A second design description of the Suspension/Steering system: it states the system requirements ...
SSDD2 = """# SSDD-SUSP-002 — Suspension/Steering System Design Description, Part 2

| Document | Type | Revision | System |
|---|---|---|---|
| SSDD-SUSP-002 | SSDD | A | SYS-SUSP |

## 1. Scope

More of the Suspension/Steering system (SYS-SUSP).

## 2. System requirements

- **SYS-SSDD-SUSP-050** The Brake Control ECU shall prevent sustained lock-up of any braked wheel above 8 km/h.
  Safety: SwCI 1 | Verification: T, A

- **SYS-SSDD-SUSP-051** Service braking shall remain available when the vehicle data bus has failed.
  Level: system | Safety: SwCI 1 | Verification: T

- **SYS-SSDD-SUSP-052** The Brake Control ECU shall inform the driver of a brake fault within 500 ms.
  Timing: 500 ms max | Verification: T | Traces to: SW-SRS-BRK-064, ICD-BRK-001 §3.1
"""
SSDD2_ENTRY = {"id": "SSDD-SUSP-002", "name": "Suspension/Steering System Design Description, Part 2", "type": "ssdd",
               "revision": "A", "attached_to": "SYS-SUSP", "file": "SSDD-SUSP-002.md"}

# ... and a second SRS of the brake ECU holds the software requirements that sit under them.
SRS2 = """# SRS-BRK-002 — Brake Control ECU Software Requirements, Part 2

| Document | Type | Revision | Subsystem |
|---|---|---|---|
| SRS-BRK-002 | SRS | A | SUB-BRK-ECU |

## 3. Requirements

- **SW-SRS-BRK-060** The software shall command pressure release within 20 ms of detecting incipient lock-up.
  Safety: SwCI 1 | Timing: 20 ms max | Verification: T | Traces to: SYS-SSDD-SUSP-050

- **SW-SRS-BRK-061** On a valve fault, the ECU software shall set the EBC1 fault bit within 100 ms.
  Verification: T | Traces to: SYS-SSDD-SUSP-052, ICD-BRK-001

- **SW-SRS-BRK-062** Fault codes shall be logged to non-volatile memory.
  Level: Software | Verification: I | Traces to: SSF-BRK-02, SYS-SSDD-SUSP-099

- **SW-SRS-BRK-063** Wheel speed shall be sampled at 1 kHz.
  Verification: T

- **SW-SRS-BRK-064** The software shall raise the brake warning request within 100 ms of a fault.
  Verification: T
"""
SRS2_ENTRY = {"id": "SRS-BRK-002", "name": "Brake Control ECU Software Requirements, Part 2", "type": "srs",
              "revision": "A", "attached_to": "SUB-BRK-ECU", "file": "SRS-BRK-002.md"}


class Graph(FakeGraph):
    def ancestors(self, eid):                      # like the store: the node itself first (depth 0), then upwards
        row = lambda e, d: {"eid": e, "label": self.v[e]["label"], "depth": d, "name": self.v[e]["props"].get("name"),   # noqa: E731
                            "wbs_code": self.v[e]["props"].get("wbs_code")}
        out, depth = [row(eid, 0)], 0
        while True:
            up = next((e for e in self.e.values() if e["type"] == "PART_OF" and e["from_eid"] == eid), None)
            if not up:
                return out
            eid, depth = up["to_eid"], depth + 1
            out.append(row(eid, depth))

    def artifact_gaps(self, t):
        have = {e["from_eid"] for e in self.e.values() if e["type"] == "HAS_ARTIFACT" and e["props"].get("artifact_type") == t}
        return [{"eid": k} for k, v in self.v.items() if v["label"] == "Subsystem" and k not in have]

    def message_origins(self, message):
        return []

    def verified_by(self, requirement_id):
        return [{"eid": e["from_eid"], "document": self.v[e["from_eid"]]["props"]["source_artifact"]}
                for e in self.e.values() if e["type"] == "VERIFIES" and e["to_eid"] == requirement_id]

    def untested_requirements(self):
        tested = {e["to_eid"] for e in self.e.values() if e["type"] == "VERIFIES"}
        return [{"eid": k, "name": v["props"]["name"], "level": v["props"]["level"], "subsystem": v["props"]["subsystem"],
                 "document": v["props"]["source_artifact"]}
                for k, v in sorted(self.v.items()) if v["label"] == "Requirement" and k not in tested]


@pytest.fixture
def onto():
    return default_ontology()


@pytest.fixture
def s(tmp_path):
    docs = tmp_path / "documents"
    shutil.copytree(settings.documents_dir, docs)
    (docs / "SRS-BRK-002.md").write_text(SRS2)
    (docs / "SSDD-SUSP-002.md").write_text(SSDD2)
    path = tmp_path / "baseline.yaml"
    path.write_text(settings.baseline_yaml.read_text().rstrip("\n") + "\n" + baseline_line(SRS2_ENTRY) + "\n"
                    + baseline_line(SSDD2_ENTRY) + "\n")
    return replace(settings, baseline_yaml=path, documents_dir=docs)


def loaded(s):
    g, base = Graph(), load_baseline(s.baseline_yaml)
    g.load(base)
    return g, base, load_traceability(g, base, s.documents_dir)


# ── the rule ─────────────────────────────────────────────────────────────────

def test_the_rule_is_the_ontologys(onto):
    import re
    rc = onto.requirement_classification()
    assert rc["order"] == ["system", "software"] and rc["stated_in"] == {"system": "ssdd", "software": "srs"}
    assert rc["id_marker"] == {"system": "SYS", "software": "SW"} and rc["unmarked"] == "software" and rc["default"] == "software"
    assert "software" in rc["subjects"]["software"] and "ecu" in rc["subjects"]["system"]
    assert set(onto.value_sets["requirement_level"]) == {"system", "software"} and onto.check_self() == []
    assert stated_in() == rc["stated_in"]
    assert (level_of_document("ssdd"), level_of_document("SRS"), level_of_document("sdd"), level_of_document(None)) == (
        "system", "software", None, None)
    pattern = re.compile(onto.classes["Requirement"]["id_pattern"])
    assert all(pattern.match(i) for i in ("SYS-SSDD-SUSP-050", "SW-SRS-BRK-060", "SRS-BRK-011"))
    assert not any(pattern.match(i) for i in ("SYS-BRK-050", "REQ-BRK-050", "HW-SRS-BRK-050", "SW-SRS-BRK-005", "SSDD-SUSP-001"))
    # a system requirement is met by the system or variant its SSDD is attached to
    assert onto.relationships["ALLOCATED_TO"]["to"] == ["Subsystem", "System", "Variant"]
    for change, message in ((lambda rc: rc["id_marker"].update(system="SYSTEM"), "id_marker.system = 'SYSTEM' does not fit"),
                            (lambda rc: rc["id_marker"].update(system="SW"), "two levels share one id marker"),
                            (lambda rc: rc["id_marker"].pop("software"), "id_marker has no marker for software requirements"),
                            (lambda rc: rc["subjects"].update(hardware=["bracket"]), "'hardware' is not in value_sets.requirement_level")):
        raw = copy.deepcopy(onto.data)
        change(raw["requirement_classification"])
        assert any(message in f.message for f in Ontology(raw).check_self()), message


@pytest.mark.parametrize("rid,expected", [("SYS-SSDD-SUSP-050", "system"), ("SW-SRS-BRK-060", "software"), ("sys-ssdd-susp-050", "system"),
                                          ("SRS-BRK-011", "software"),                       # no marker: what an SRS holds
                                          ("SSDD-SUSP-040", "system"),                       # no marker: what an SSDD states
                                          ("SYS-SRS-BRK-050", "system"),                     # the marker speaks: a system requirement, in an SRS id
                                          ("SRS-SYS-BRK-050", None),                         # the marker goes in front
                                          ("SYS-BRK-050", None), ("REQ-BRK-050", None), ("ICD-BRK-001", None),
                                          ("HW-SRS-BRK-050", None), ("TC-BRK-011", None)])
def test_what_an_id_announces(rid, expected):
    assert level_of_id(rid) == expected


def test_ids_and_their_markers():
    assert id_for("SRS-BRK-050", "software") == "SW-SRS-BRK-050" and id_for("SYS-SRS-BRK-060", "software") == "SW-SRS-BRK-060"
    assert id_for("SSDD-SUSP-040", "system") == "SYS-SSDD-SUSP-040" and id_for("REQ-BRK-050", "software") == "REQ-BRK-050"
    assert id_parts("SYS-SSDD-SUSP-050") == ("SYS", "SSDD-SUSP-050") and id_parts("SRS-BRK-011") == (None, "SRS-BRK-011")
    assert id_parts("SW-SRS-BRK-060") == ("SW", "SRS-BRK-060") and id_parts("SYS-BRK-050") == (None, "SYS-BRK-050")
    assert (level_above("software"), level_above("system"), level_above(None)) == ("system", None, None)
    assert (tier("system"), tier("software"), tier("hardware")) == (1, 2, None)


@pytest.mark.parametrize("text,attrs,expected", [
    ("The software shall execute the wheel-slip control loop every 5 ms.", {}, ("software", "wording")),
    ("On detection of an internal fault, the software shall revert the hydraulic unit.", {}, ("software", "wording")),
    ("In blackout mode the software shall suppress all graphics.", {}, ("software", "wording")),
    ("The Brake Control ECU shall prevent wheel lock-up.", {}, ("system", "wording")),
    ("The system shall report faults to the driver.", {}, ("system", "wording")),
    ("The ECU software shall log faults.", {}, ("software", "wording")),            # a software word wins
    ("The Driver Digital Cluster shall warn the driver.", {}, ("system", "wording")),         # "driver" is not a software word
    ("The ECUs shall share one bus.", {}, ("software", "assumed")),                 # whole words only: "ecus" is not "ecu"
    ("Wheel speed shall be sampled at 1 kHz.", {}, ("software", "assumed")),
    ("The software shall report what the system shall do.", {}, ("software", "wording")),         # the FIRST shall's subject
    ("The software shall do it.", {"level": "System"}, ("system", "stated")),       # stated beats wording
    ("The ECU shall do it.", {"level": "SW"}, ("software", "stated")),
    ("The ECU shall do it.", {"level": "hardware"}, ("system", "wording")),         # not a level: falls back to the wording
])
def test_the_cross_check_reads_the_level_line_then_the_wording(text, attrs, expected):
    assert classify(text, attrs) == expected


def test_the_subject_is_the_clause_before_the_first_shall():
    assert shall_subject("On detection of an internal fault, the software shall revert.") == "the software"
    assert shall_subject("The Brake  Control\nECU shall prevent lock-up.") == "the brake control ecu"
    assert shall_subject("No such word here.") == ""
    assert (stated_level("system"), stated_level(" SYS "), stated_level("Software"), stated_level("both"), stated_level(None)) == (
        "system", "system", "software", None, None)


# ── the document decides ─────────────────────────────────────────────────────

def test_an_srs_states_software_requirements_and_an_ssdd_system_requirements():
    sw = {v.eid: v.props for v in read_requirements(SRS2, "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert {p["level"] for p in sw.values()} == {"software"} and {p["tier"] for p in sw.values()} == {2}
    assert list(sw) == ["SW-SRS-BRK-060", "SW-SRS-BRK-061", "SW-SRS-BRK-062", "SW-SRS-BRK-063", "SW-SRS-BRK-064"]
    system = read_requirements(SSDD2, "SSDD-SUSP-002", "SYS-SUSP", doc_type="ssdd")
    sy = {v.eid: v.props for v in system.vertices}
    assert {p["level"] for p in sy.values()} == {"system"} and {p["tier"] for p in sy.values()} == {1}
    assert list(sy) == ["SYS-SSDD-SUSP-050", "SYS-SSDD-SUSP-051", "SYS-SSDD-SUSP-052"]
    assert {p["level_source"] for p in {**sw, **sy}.values()} == {"document"}
    assert all("level_expected" not in p and "level_as_written" not in p for p in {**sw, **sy}.values())
    assert sy["SYS-SSDD-SUSP-051"]["safety"] == "SwCI 1" and sy["SYS-SSDD-SUSP-051"]["verification"] == ["T"]
    # a system requirement belongs to what its SSDD is attached to
    edges = {(e.from_eid, e.type, e.to_eid) for e in system.edges}
    assert ("SYS-SSDD-SUSP-050", "ALLOCATED_TO", "SYS-SUSP") in edges and ("SYS-SSDD-SUSP-050", "SPECIFIED_IN", "SSDD-SUSP-002") in edges
    # the SRS requirement it names is joined to it the same way round as one stated from the SRS: software -> system
    assert ("SW-SRS-BRK-064", "DERIVED_FROM", "SYS-SSDD-SUSP-052") in edges
    assert ("SYS-SSDD-SUSP-052", "SOURCED_FROM", "ICD-BRK-001") in edges


def test_a_requirement_in_the_wrong_document_is_marked_for_the_review():
    text = SRS2.replace("- **SW-SRS-BRK-060** The software shall", "- **SYS-SRS-BRK-060** The software shall") \
               .replace("- **SW-SRS-BRK-064** The software shall raise", "- **SW-SRS-BRK-064** The Brake Control ECU shall raise")
    got = {v.eid: v.props for v in read_requirements(text, "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert {p["level"] for p in got.values()} == {"software"}                  # an SRS holds software requirements only
    assert (got["SYS-SRS-BRK-060"]["level_expected"], got["SYS-SRS-BRK-060"]["level_expected_by"]) == ("system", "id")
    assert (got["SW-SRS-BRK-064"]["level_expected"], got["SW-SRS-BRK-064"]["level_expected_by"]) == ("system", "wording")
    back = read_requirements(SSDD2.replace("**SYS-SSDD-SUSP-050** The Brake Control ECU shall", "**SW-SSDD-SUSP-050** The software shall"),
                             "SSDD-SUSP-002", "SYS-SUSP", doc_type="ssdd").vertices[0].props
    assert (back["level"], back["level_expected"], back["level_expected_by"]) == ("system", "software", "id")


# ── one level below, stated on either side ───────────────────────────────────

def test_a_software_requirement_sits_one_level_below_a_system_requirement():
    reqs = {"SYS-SSDD-X-010": {"level": "system", "traces_to": ["ICD-X-001 §2", "SW-SRS-X-026"]},      # names the SRS requirement under it
            "SW-SRS-X-020": {"level": "software", "traces_to": ["ICD-X-001 §3", "SYS-SSDD-X-010"]},    # names its system requirement
            "SW-SRS-X-021": {"level": "software", "traces_to": ["SYS-SSDD-Y-040"]},                    # one already in the graph
            "SW-SRS-X-022": {"level": "software", "traces_to": ["SSF-X-01", "ICD-X-001 §3"]},          # sources only: no parent
            "SW-SRS-X-023": {"level": "software", "traces_to": ["SW-SRS-X-020"]},                      # another software requirement
            "SW-SRS-X-024": {"level": "software", "traces_to": ["SYS-SSDD-X-099"]},                    # a parent nobody states
            "SW-SRS-X-025": {"level": "software"},
            "SW-SRS-X-026": {"level": "software"}}                                                    # named from the SSDD
    graph = {"SYS-SSDD-Y-040": {"level": "system"}}
    assert flow_links({**graph, **reqs}) == [("SW-SRS-X-020", "SYS-SSDD-X-010"), ("SW-SRS-X-021", "SYS-SSDD-Y-040"),
                                             ("SW-SRS-X-026", "SYS-SSDD-X-010")]
    assert without_parent(reqs, graph) == ["SW-SRS-X-022", "SW-SRS-X-023", "SW-SRS-X-024", "SW-SRS-X-025"]
    assert without_parent(reqs) == ["SW-SRS-X-021", "SW-SRS-X-022", "SW-SRS-X-023", "SW-SRS-X-024", "SW-SRS-X-025"]
    assert parents_of("SW-SRS-X-026", reqs) == ["SYS-SSDD-X-010"] and parents_of("SYS-SSDD-X-010", reqs) == []
    # judged alone, the SRS requirement named only from the SSDD has no parent; with the SSDD's requirements it has
    alone = {k: v for k, v in reqs.items() if k.startswith("SW-")}
    assert "SW-SRS-X-026" in without_parent(alone) and "SW-SRS-X-026" not in without_parent(alone, {"SYS-SSDD-X-010": reqs["SYS-SSDD-X-010"]})


def test_the_example_documents(onto):
    base = load_baseline(settings.baseline_yaml)
    ex = extract(base, settings.documents_dir)
    reqs = {v.eid: v.props for v in ex.vertices if v.label == "Requirement"}
    system = sorted(r for r, p in reqs.items() if p["level"] == "system")
    assert system == [f"SYS-SSDD-SUSP-04{n}" for n in range(5)]                 # stated in the system design description
    assert {reqs[r]["source_artifact"] for r in system} == {"SSDD-SUSP-001"} and {reqs[r]["subsystem"] for r in system} == {"SYS-SUSP"}
    software = {r: p for r, p in reqs.items() if p["level"] == "software"}
    assert len(software) == 16 and {p["source_artifact"] for p in software.values()} == {"SRS-BRK-001", "SRS-DCL-001"}
    assert {p["level_source"] for p in reqs.values()} == {"document"} and all("level_expected" not in p for p in reqs.values())
    g = Graph()
    g.load(base)
    res = load_traceability(g, base, settings.documents_dir)
    assert (res["system_requirements"], res["software_requirements"], res["traces"]) == (5, 16, 12)
    traces = {(e["from_eid"], e["to_eid"]) for e in g.e.values() if e["type"] == "DERIVED_FROM"}
    # stated in the SSDD: SYS-SSDD-SUSP-040 names the two control requirements; the rest are stated in the SRSs
    assert {("SW-SRS-BRK-010", "SYS-SSDD-SUSP-040"), ("SW-SRS-BRK-011", "SYS-SSDD-SUSP-040"),
            ("SW-SRS-BRK-021", "SYS-SSDD-SUSP-041"), ("SW-SRS-DCL-020", "SYS-SSDD-SUSP-044")} <= traces
    assert "traces_to" not in reqs["SW-SRS-BRK-010"]
    assert sorted(set(system) - {to for _, to in traces}) == ["SYS-SSDD-SUSP-043"]     # one the software has not picked up, on purpose
    # the cluster's display requirements have no system requirement: its system (SYS-VETR) has no SSDD to state one
    assert without_parent(reqs) == ["SW-SRS-DCL-010", "SW-SRS-DCL-011", "SW-SRS-DCL-022", "SW-SRS-DCL-030", "SW-SRS-DCL-031"]
    brk = review_document((settings.documents_dir / "SRS-BRK-001.md").read_text(),
                          {"id": "SRS-BRK-001", "type": "srs", "attached_to": "SUB-BRK-ECU", "file": "SRS-BRK-001.md"}, g, settings)
    assert brk["issues"] == [] and brk["levels"] == {"system": 0, "software": 9} and brk["without_parent"] == []
    assert next(r for r in brk["requirements"] if r["id"] == "SW-SRS-BRK-010")["parents"] == ["SYS-SSDD-SUSP-040"]
    dcl = review_document((settings.documents_dir / "SRS-DCL-001.md").read_text(),
                          {"id": "SRS-DCL-001", "type": "srs", "attached_to": "SUB-DCL", "file": "SRS-DCL-001.md"}, g, settings)
    assert dcl["without_parent"] == ["SW-SRS-DCL-010", "SW-SRS-DCL-011", "SW-SRS-DCL-022", "SW-SRS-DCL-030", "SW-SRS-DCL-031"]
    assert len(dcl["issues"]) == 5 and all("sits one level below a system requirement" in i for i in dcl["issues"])
    ssdd = review_document((settings.documents_dir / "SSDD-SUSP-001.md").read_text(),
                           {"id": "SSDD-SUSP-001", "type": "ssdd", "attached_to": "SYS-SUSP", "file": "SSDD-SUSP-001.md"}, g, settings)
    assert ssdd["issues"] == [] and ssdd["levels"] == {"system": 5, "software": 0}
    by = {r["id"]: r["traced_by"] for r in ssdd["requirements"]}
    assert by["SYS-SSDD-SUSP-040"] == ["SW-SRS-BRK-010", "SW-SRS-BRK-011", "SW-SRS-BRK-012", "SW-SRS-BRK-020"]
    assert by["SYS-SSDD-SUSP-043"] == [] and by["SYS-SSDD-SUSP-044"] == ["SW-SRS-DCL-020", "SW-SRS-DCL-021"]
    assert [f for f in check_baseline(onto, yaml.safe_load(settings.baseline_yaml.read_text()), settings.documents_dir)
            if f.level == "error"] == []


def test_the_graph_joins_the_two_documents_whichever_is_loaded_last(s):
    g, base, res = loaded(s)
    assert (res["requirements"], res["system_requirements"], res["software_requirements"]) == (29, 8, 21)
    mine = lambda: sorted((e["from_eid"], e["to_eid"]) for e in g.e.values()                                   # noqa: E731
                          if e["type"] == "DERIVED_FROM" and e["to_eid"].startswith("SYS-SSDD-SUSP-05"))
    joined = [("SW-SRS-BRK-060", "SYS-SSDD-SUSP-050"), ("SW-SRS-BRK-061", "SYS-SSDD-SUSP-052"), ("SW-SRS-BRK-064", "SYS-SSDD-SUSP-052")]
    assert mine() == joined and res["traces"] == 15                           # not the ICD, not the safety function, not SYS-…-099
    assert g.v["SW-SRS-BRK-062"]["props"]["traces_to"] == ["SSF-BRK-02", "SYS-SSDD-SUSP-099"]            # kept as written
    assert g.v["SYS-SSDD-SUSP-050"]["props"]["level"] == "system" and g.v["SW-SRS-BRK-060"]["props"]["level"] == "software"
    allocated = {e["from_eid"]: e["to_eid"] for e in g.e.values() if e["type"] == "ALLOCATED_TO"}
    assert allocated["SYS-SSDD-SUSP-050"] == "SYS-SUSP" and allocated["SW-SRS-BRK-060"] == "SUB-BRK-ECU"
    # one document reloaded at a time: the links written in the OTHER document come back with it
    again = load_traceability(g, base, s.documents_dir, only={"SRS-BRK-002"})
    assert (again["system_requirements"], again["software_requirements"]) == (0, 5) and mine() == joined
    again = load_traceability(g, base, s.documents_dir, only={"SSDD-SUSP-002"})
    assert (again["system_requirements"], again["software_requirements"]) == (3, 0) and mine() == joined
    assert sum(e["type"] == "DERIVED_FROM" for e in g.e.values()) == 15


# ── the review ───────────────────────────────────────────────────────────────

def test_the_review_of_an_srs(s):
    g = Graph()
    base = load_baseline(s.baseline_yaml)
    g.load(base)
    load_traceability(g, base, s.documents_dir, only={"SSDD-SUSP-002", "SSDD-SUSP-001", "SRS-BRK-001", "SRS-DCL-001"})   # the graph BEFORE this SRS
    rev = review_document(SRS2, SRS2_ENTRY, g, s)
    assert rev["levels"] == {"system": 0, "software": 5}
    reqs = {r["id"]: r for r in rev["requirements"]}
    assert (reqs["SW-SRS-BRK-060"]["level"], reqs["SW-SRS-BRK-060"]["level_source"], reqs["SW-SRS-BRK-060"]["tier"]) == ("software", "document", 2)
    # the system requirement it names, read from the SSDD already in the graph
    assert [(p["id"], p["exists"], p["level"]) for p in reqs["SW-SRS-BRK-060"]["traces_to"]] == [("SYS-SSDD-SUSP-050", True, "system")]
    assert reqs["SW-SRS-BRK-060"]["traces_to"][0]["text"].startswith("The Brake Control ECU shall prevent sustained lock-up")
    assert reqs["SW-SRS-BRK-060"]["parents"] == ["SYS-SSDD-SUSP-050"]
    assert reqs["SW-SRS-BRK-064"]["parents"] == ["SYS-SSDD-SUSP-052"] and reqs["SW-SRS-BRK-064"]["traces_to"] == []    # named from the SSDD
    assert rev["without_parent"] == ["SW-SRS-BRK-062", "SW-SRS-BRK-063"]
    assert rev["issues"][0] == "SW-SRS-BRK-062: traces to SYS-SSDD-SUSP-099, which is not a requirement in this document or the graph"
    assert [i.split(":")[0] for i in rev["issues"][1:]] == ["SW-SRS-BRK-062", "SW-SRS-BRK-063"]
    assert all("sits one level below a system requirement" in i and "Traces to: SYS-SSDD-…" in i for i in rev["issues"][1:])


def test_the_review_of_an_ssdd_lists_its_system_requirements_and_what_sits_under_them(s):
    g, _, _ = loaded(s)
    rev = review_document(SSDD2, SSDD2_ENTRY, g, s)
    assert rev["issues"] == [] and rev["levels"] == {"system": 3, "software": 0}
    reqs = {r["id"]: r for r in rev["requirements"]}
    assert (reqs["SYS-SSDD-SUSP-050"]["level"], reqs["SYS-SSDD-SUSP-050"]["tier"]) == ("system", 1)
    assert reqs["SYS-SSDD-SUSP-050"]["traced_by"] == ["SW-SRS-BRK-060"] and reqs["SYS-SSDD-SUSP-051"]["traced_by"] == []
    assert reqs["SYS-SSDD-SUSP-052"]["traced_by"] == ["SW-SRS-BRK-061", "SW-SRS-BRK-064"]       # one from each side
    assert reqs["SYS-SSDD-SUSP-052"]["derived_from"] == [{"document": "ICD-BRK-001", "section": "3.1", "in_baseline": True}]
    # naming an SRS requirement that does not exist
    typo = review_document(SSDD2.replace("SW-SRS-BRK-064", "SW-SRS-BRK-069"), SSDD2_ENTRY, g, s)
    assert "SYS-SSDD-SUSP-052: traces to SW-SRS-BRK-069, which is not a requirement in this document or the graph" in typo["issues"]
    # an SSDD with no requirement lines is still a design description: said, not held against it
    plain = review_document(SSDD2.split("## 2. System requirements")[0], SSDD2_ENTRY, g, s)
    assert plain["issues"] == [] and plain["requirements"] == [] and "no system requirement lines" in plain["notes"][0]


def test_the_review_refuses_a_system_requirement_in_an_srs(s):
    g, _, _ = loaded(s)
    text = (SRS2.replace("- **SW-SRS-BRK-060** The software shall", "- **SYS-SRS-BRK-060** The software shall")           # marked system
                .replace("- **SW-SRS-BRK-061** On a valve fault, the ECU software shall", "- **SRS-BRK-061** On a valve fault, the ECU software shall")   # unmarked
                .replace("- **SW-SRS-BRK-064** The software shall raise", "- **SW-SRS-BRK-064** The Brake Control ECU shall raise")   # worded as system
                .replace("- **SW-SRS-BRK-063**", "- **REQ-BRK-063**")                                                     # not a requirement id
                .replace("  Level: Software | Verification: I", "  Level: firmware | Verification: I"))
    rev = review_document(text, SRS2_ENTRY, g, s)
    assert {r["level"] for r in rev["requirements"]} == {"software"} and rev["levels"] == {"system": 0, "software": 5}
    issues = rev["issues"]
    assert ("SYS-SRS-BRK-060: an SRS holds software requirements only, but its id is marked as a system requirement. A system "
            "requirement is stated in an SSDD (the system's, or the variant's): move it there. If it is a software requirement, "
            "number it SW-SRS-BRK-060") in issues
    assert ('SW-SRS-BRK-064: an SRS holds software requirements only, but its wording reads as a system requirement '
            '("the brake control ecu shall"). A system requirement is stated in an SSDD (the system\'s, or the variant\'s): '
            'move it there. If it is a software requirement, reword it') in issues
    assert ("SRS-BRK-061: the id has no SW- marker. It is read as a software requirement, as every requirement of an SRS is: "
            "number it SW-SRS-BRK-061") in issues
    assert "REQ-BRK-063: not a requirement id of this document: use SW-SRS-BRK-0NN" in issues
    assert "SW-SRS-BRK-062: Level: 'firmware' is not 'system' or 'software'" in issues
    # a trace between two requirements of the SRS joins nothing
    side = review_document(SRS2.replace("Traces to: SYS-SSDD-SUSP-050", "Traces to: SW-SRS-BRK-063"), SRS2_ENTRY, g, s)
    assert any(i.startswith("SW-SRS-BRK-060: traces to SW-SRS-BRK-063, another software requirement") for i in side["issues"])
    assert "SW-SRS-BRK-060" in side["without_parent"]
    # and a software requirement written into an SSDD is told where it belongs
    back = review_document(SSDD2.replace("**SYS-SSDD-SUSP-050** The Brake Control ECU shall", "**SYS-SSDD-SUSP-050** The software shall"),
                           SSDD2_ENTRY, g, s)
    assert any(i.startswith("SYS-SSDD-SUSP-050: an SSDD states system requirements, but its wording reads as a software requirement")
               and "A software requirement is stated in an SRS (the subsystem's)" in i for i in back["issues"])


def test_the_link_is_derived_from_and_a_derived_from_line_states_it(onto):
    rel = onto.relationships["DERIVED_FROM"]
    assert (rel["from"], rel["to"]) == (["Requirement"], ["Requirement"]) and "is derived from a system requirement" in rel["meaning"]
    assert "TRACES_TO" not in onto.relationships
    text = ("## 3. Requirements\n\n- **SW-SRS-BRK-070** The software shall hold brake pressure on a slope.\n"
            "  Verification: T | Derived from: SYS-SSDD-SUSP-050\n"
            "- **SW-SRS-BRK-071** The software shall release it on throttle.\n"
            "  Verification: T | Traces to: ICD-BRK-001 §3.1 | Derived from: SYS-SSDD-SUSP-050, SYS-SSDD-SUSP-051\n")
    got = read_requirements(text, "SRS-BRK-002", "SUB-BRK-ECU")
    props = {v.eid: v.props for v in got.vertices}
    assert props["SW-SRS-BRK-070"]["traces_to"] == ["SYS-SSDD-SUSP-050"] and "derived_from" not in props["SW-SRS-BRK-070"]
    assert props["SW-SRS-BRK-071"]["traces_to"] == ["ICD-BRK-001 §3.1", "SYS-SSDD-SUSP-050", "SYS-SSDD-SUSP-051"]
    edges = {(e.from_eid, e.type, e.to_eid) for e in got.edges}
    assert {("SW-SRS-BRK-070", "DERIVED_FROM", "SYS-SSDD-SUSP-050"), ("SW-SRS-BRK-071", "DERIVED_FROM", "SYS-SSDD-SUSP-051"),
            ("SW-SRS-BRK-071", "SOURCED_FROM", "ICD-BRK-001")} <= edges


def test_four_part_ids_are_read_whole_everywhere():
    assert _ID.findall("Verifies: SYS-SSDD-SUSP-050, SRS-BRK-011; TC-BRK-011, ICD-BRK-001 §2.1 and SW-SRS-BRK-060.") == [
        "SYS-SSDD-SUSP-050", "SRS-BRK-011", "TC-BRK-011", "ICD-BRK-001", "SW-SRS-BRK-060"]
    from esamkit.hybrid import _REQ_ID
    assert _REQ_ID.findall("What verifies SYS-SSDD-SUSP-050 and SRS-BRK-011, and SW-SRS-BRK-060? See SSDD-SUSP-001.") == [
        "SYS-SSDD-SUSP-050", "SRS-BRK-011", "SW-SRS-BRK-060"]
    from esamkit.traceability import read_test_cases
    tc = read_test_cases("## TC-BRK-050 — Lock-up\nVerifies: SYS-SSDD-SUSP-050, SW-SRS-BRK-060.\nMethod: Test.\n", "STD-BRK-002").vertices[0]
    assert tc.props["verifies"] == ["SYS-SSDD-SUSP-050", "SW-SRS-BRK-060"]


# ── the health report and the tests ──────────────────────────────────────────

def test_the_health_report_names_the_level_and_what_has_no_parent(s, onto):
    from esamkit.health import health_report
    g, _, _ = loaded(s)
    data = yaml.safe_load(s.baseline_yaml.read_text())
    rep = health_report(g, onto, data, s.documents_dir, {a["id"]: 1 for a in data["artifacts"]})
    check4 = next(c for c in rep["checks"] if c["id"] == 4)["findings"]
    found = {f["where"]: f["message"] for f in check4 if "no test case" in f["message"]}
    assert found["SYS-SSDD-SUSP-050"].startswith("system requirement: no test case verifies it (SYS-SUSP, SSDD-SUSP-002)")
    assert found["SW-SRS-BRK-060"].startswith("software requirement: no test case verifies it (SUB-BRK-ECU, SRS-BRK-002)")
    msgs = [f"{f['where']}: {f['message']}" for f in check4]
    assert "SW-SRS-BRK-062: traces to SYS-SSDD-SUSP-099, which no SRS or SSDD defines" in msgs
    orphans = sorted(f["where"] for f in check4 if "no system requirement above it" in f["message"])
    assert orphans == ["SW-SRS-BRK-062", "SW-SRS-BRK-063", "SW-SRS-DCL-010", "SW-SRS-DCL-011", "SW-SRS-DCL-022",
                       "SW-SRS-DCL-030", "SW-SRS-DCL-031"]
    assert not any("SSF-BRK-02" in m for m in msgs)                             # not a requirement id: not this check's business
    assert not any(m.startswith("SYS-SSDD-SUSP-052: traces to") or m.startswith("SYS-SSDD-SUSP-042: traces to") for m in msgs)
    assert not rep["blocked"]


def test_a_test_case_can_verify_either_level(s):
    std = ("# STD-BRK-002 — Brake test description, part 2\n\n## TC-BRK-050 — Wheel lock-up on low friction\n"
           "Verifies: SYS-SSDD-SUSP-050, SW-SRS-BRK-060.\nMethod: Test.\nPass criteria: no wheel locks for more than 150 ms.\n")
    (s.documents_dir / "STD-BRK-002.md").write_text(std)
    entry = {"id": "STD-BRK-002", "name": "Brake test description, part 2", "type": "std", "revision": "A",
             "attached_to": "SUB-BRK-ECU", "file": "STD-BRK-002.md"}
    s.baseline_yaml.write_text(s.baseline_yaml.read_text() + baseline_line(entry) + "\n")
    g, _, res = loaded(s)
    assert res["unresolved"] == [] and res["verifies"] == 2
    cases = review_document(std, entry, g, s)["test_cases"]
    assert [(c["id"], c["level"]) for c in cases[0]["verifies"]] == [("SYS-SSDD-SUSP-050", "system"), ("SW-SRS-BRK-060", "software")]


def test_a_document_held_by_the_variant_covers_the_subsystems_under_it(s):
    ssdd = {"id": "SSDD-LTV-001", "name": "Variant design", "type": "ssdd", "revision": "A", "attached_to": "VAR-001", "file": "SSDD-LTV-001.md"}
    s.baseline_yaml.write_text(s.baseline_yaml.read_text() + baseline_line(ssdd) + "\n")
    g, _, _ = loaded(s)
    assert missing_documents(g, ["SUB-BRK-ECU", "SUB-DCL"], ["ssdd"]) == []            # the SSDD is on VAR-001, above both
    assert {"eid": "SUB-ENG-ECM", "doc_type": "std"} in missing_documents(g, ["SUB-ENG-ECM"], ["std"])


def test_the_level_survives_a_word_file(tmp_path):
    import wordfiles as wf
    from esamkit.readers import convert
    body = (wf.p("SSDD-SUSP-002 — Suspension/Steering System Design Description, Part 2", "Title") + wf.p("System requirements", "Heading1")
            + wf.p(" The Brake Control ECU shall prevent sustained wheel lock-up.", bold_prefix="SYS-SSDD-SUSP-050")
            + wf.p("Verification: T | Traces to: SW-SRS-BRK-060"))
    (tmp_path / "SSDD-SUSP-002.docx").write_bytes(wf.make_docx(body))
    text = convert(tmp_path / "SSDD-SUSP-002.docx", replace(settings, diagrams="local", vision_model="")).text
    got = read_requirements(text, "SSDD-SUSP-002", "SYS-SUSP", doc_type="ssdd")
    assert {v.eid: v.props["level"] for v in got.vertices} == {"SYS-SSDD-SUSP-050": "system"}
    assert ("SW-SRS-BRK-060", "DERIVED_FROM", "SYS-SSDD-SUSP-050") in {(e.from_eid, e.type, e.to_eid) for e in got.edges}
