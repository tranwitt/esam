"""Every requirement read from an SRS is a system requirement or a software
requirement, and its id says which: SYS-SRS-… system, SW-SRS-… software; an
id with no marker (SRS-…) is read as a system requirement first. A `Level:`
line or wording that disagrees with the id is reported. A software
requirement traces up to a system requirement."""

import copy
import shutil
from dataclasses import replace

import pytest
import yaml

from esamkit.baseline import load_baseline
from esamkit.config import settings
from esamkit.coverage import missing_documents
from esamkit.intake import baseline_line, ontology_check, review_document
from esamkit.ontology import Ontology, check_baseline, default_ontology
from esamkit.traceability import (_ID, classify, extract, id_for, id_parts, level_of_id, load_traceability, read_requirements, shall_subject,
                                  level_above, parents_of, tier, without_parent,
                                  stated_level)
from test_graph_admin import FakeGraph

SRS2 = """# SRS-BRK-002 — Brake Control ECU Requirements, Part 2

| Document | Type | Revision | Subsystem |
|---|---|---|---|
| SRS-BRK-002 | SRS | A | SUB-BRK-ECU |

## 3. Requirements

### 3.1 What the unit must do

- **SYS-SRS-BRK-050** The Brake Control ECU shall prevent sustained lock-up of any braked wheel above 8 km/h.
  Safety: SwCI 1 | Verification: T, A

- **SYS-SRS-BRK-051** Service braking shall remain available when the vehicle data bus has failed.
  Level: system | Safety: SwCI 1 | Verification: T

- **SYS-SRS-BRK-052** The Brake Control ECU shall inform the driver of a brake fault within 500 ms.
  Timing: 500 ms max | Verification: T

### 3.2 What the software must do

- **SW-SRS-BRK-060** The software shall command pressure release within 20 ms of detecting incipient lock-up.
  Safety: SwCI 1 | Timing: 20 ms max | Verification: T | Traces to: SYS-SRS-BRK-050

- **SW-SRS-BRK-061** On a valve fault, the ECU software shall set the EBC1 fault bit within 100 ms.
  Verification: T | Traces to: SYS-SRS-BRK-052, ICD-BRK-001

- **SW-SRS-BRK-062** Fault codes shall be logged to non-volatile memory.
  Level: Software | Verification: I | Traces to: SSF-BRK-02, SYS-SRS-BRK-099

- **SW-SRS-BRK-063** Wheel speed shall be sampled at 1 kHz.
  Verification: T
"""
SRS2_ENTRY = {"id": "SRS-BRK-002", "name": "Brake Control ECU Requirements, Part 2", "type": "srs",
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
    path = tmp_path / "baseline.yaml"
    path.write_text(settings.baseline_yaml.read_text().rstrip("\n") + "\n" + baseline_line(SRS2_ENTRY) + "\n")
    return replace(settings, baseline_yaml=path, documents_dir=docs)


def loaded(s):
    g, base = Graph(), load_baseline(s.baseline_yaml)
    g.load(base)
    return g, base, load_traceability(g, base, s.documents_dir)


def test_the_rule_is_the_ontologys(onto):
    import re
    rc = onto.requirement_classification()
    assert rc["id_marker"] == {"system": "SYS", "software": "SW"} and rc["unmarked"] == "system" and rc["default"] == "software"
    assert "software" in rc["subjects"]["software"] and "ecu" in rc["subjects"]["system"]
    assert set(onto.value_sets["requirement_level"]) == {"system", "software"} and onto.check_self() == []
    assert "sss" not in onto.document_types                                   # requirements come from the SRS only
    pattern = re.compile(onto.classes["Requirement"]["id_pattern"])
    assert all(pattern.match(i) for i in ("SYS-SRS-BRK-050", "SW-SRS-BRK-060", "SRS-BRK-011"))
    assert not any(pattern.match(i) for i in ("SYS-BRK-050", "REQ-BRK-050", "HW-SRS-BRK-050", "SYS-SRS-BRK-005"))
    for change, message in ((lambda rc: rc["id_marker"].update(system="SYSTEM"), "id_marker.system = 'SYSTEM' does not fit"),
                            (lambda rc: rc["id_marker"].update(system="SW"), "two levels share one id marker"),
                            (lambda rc: rc["id_marker"].pop("software"), "id_marker has no marker for software requirements"),
                            (lambda rc: rc["subjects"].update(hardware=["bracket"]), "'hardware' is not in value_sets.requirement_level")):
        raw = copy.deepcopy(onto.data)
        change(raw["requirement_classification"])
        assert any(message in f.message for f in Ontology(raw).check_self()), message


@pytest.mark.parametrize("rid,expected", [("SYS-SRS-BRK-050", "system"), ("SW-SRS-BRK-060", "software"), ("sys-srs-brk-050", "system"),
                                          ("SRS-SYS-BRK-050", None),                         # the marker goes in front
                                          ("SRS-BRK-011", "system"),                         # no marker: a system requirement first
                                          ("SYS-BRK-050", None), ("REQ-BRK-050", None), ("ICD-BRK-001", None),
                                          ("HW-SRS-BRK-050", None), ("TC-BRK-011", None)])
def test_the_id_says_the_level(rid, expected):
    assert level_of_id(rid) == expected


def test_the_id_decides_whatever_the_wording():
    assert classify("The software shall do it.", {}, requirement_id="SYS-SRS-BRK-050") == ("system", "id")
    assert classify("The Brake Control ECU shall do it.", {"level": "system"}, requirement_id="SW-SRS-BRK-060") == ("software", "id")
    assert classify("The Brake Control ECU shall do it.", {}, requirement_id="REQ-BRK-050") == ("system", "wording")   # no level in the id
    assert id_for("SRS-BRK-050", "system") == "SYS-SRS-BRK-050" and id_for("SYS-SRS-BRK-060", "software") == "SW-SRS-BRK-060"
    assert id_parts("SYS-SRS-BRK-050") == ("SYS", "SRS-BRK-050") and id_parts("SRS-BRK-011") == (None, "SRS-BRK-011")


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


def test_every_requirement_of_an_srs_gets_its_level_from_its_id():
    reqs = {v.eid: v.props for v in read_requirements(SRS2, "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert {k: p["level"] for k, p in reqs.items()} == {
        "SYS-SRS-BRK-050": "system", "SYS-SRS-BRK-051": "system", "SYS-SRS-BRK-052": "system",
        "SW-SRS-BRK-060": "software", "SW-SRS-BRK-061": "software", "SW-SRS-BRK-062": "software", "SW-SRS-BRK-063": "software"}
    assert {p["level_source"] for p in reqs.values()} == {"id"}
    assert all("level_expected" not in p and "level_as_written" not in p for p in reqs.values())      # ids and wording agree
    assert reqs["SYS-SRS-BRK-051"]["safety"] == "SwCI 1" and reqs["SYS-SRS-BRK-051"]["verification"] == ["T"]    # the other attributes still read


def test_the_example_documents_show_both_kinds(onto):
    base = load_baseline(settings.baseline_yaml)
    ex = extract(base, settings.documents_dir)
    reqs = {v.eid: v.props for v in ex.vertices if v.label == "Requirement"}
    system = sorted(r for r, p in reqs.items() if p["level"] == "system")
    assert system == ["SYS-SRS-BRK-040", "SYS-SRS-BRK-041", "SYS-SRS-BRK-042", "SYS-SRS-BRK-043", "SYS-SRS-DCL-040", "SYS-SRS-DCL-041",
                      "SYS-SRS-DCL-042"]
    assert sum(p["level"] == "software" for p in reqs.values()) == 16 and {p["level_source"] for p in reqs.values()} == {"id"}
    assert all("level_expected" not in p for p in reqs.values())              # every id agrees with its wording
    g = Graph()
    g.load(base)
    res = load_traceability(g, base, settings.documents_dir)
    assert (res["system_requirements"], res["software_requirements"], res["traces"]) == (7, 16, 17)
    # one level below: every software requirement of the examples sits under a system requirement
    assert without_parent(reqs) == [] and {p["tier"] for p in reqs.values() if p["level"] == "software"} == {2}
    assert {p["tier"] for p in reqs.values() if p["level"] == "system"} == {1}
    picked = {e["to_eid"] for e in g.e.values() if e["type"] == "TRACES_TO"}
    assert sorted(set(system) - picked) == ["SYS-SRS-BRK-043"]                # one the software has not picked up, on purpose
    for doc, owner in (("SRS-BRK-001", "SUB-BRK-ECU"), ("SRS-DCL-001", "SUB-DCL")):
        rev = review_document((settings.documents_dir / f"{doc}.md").read_text(),
                              {"id": doc, "type": "srs", "attached_to": owner, "file": f"{doc}.md"}, g, settings)
        assert rev["issues"] == [] and rev["levels"]["system"] >= 2 and rev["levels"]["software"] >= 7
    assert [f for f in check_baseline(onto, yaml.safe_load(settings.baseline_yaml.read_text()), settings.documents_dir)
            if f.level == "error"] == []


def test_software_requirements_trace_up_to_system_requirements(s):
    g, _, res = loaded(s)
    assert (res["requirements"], res["system_requirements"], res["software_requirements"]) == (30, 10, 20)
    traces = sorted((e["from_eid"], e["to_eid"]) for e in g.e.values() if e["type"] == "TRACES_TO")
    # only parents that ARE requirements: not the ICD, not the safety function, not the one nobody states
    assert [x for x in traces if x[1].startswith("SYS-SRS-BRK-05")] == [
        ("SW-SRS-BRK-060", "SYS-SRS-BRK-050"), ("SW-SRS-BRK-061", "SYS-SRS-BRK-052")] and res["traces"] == 19
    assert g.v["SW-SRS-BRK-062"]["props"]["traces_to"] == ["SSF-BRK-02", "SYS-SRS-BRK-099"]              # kept as written
    assert g.v["SYS-SRS-BRK-050"]["props"]["level"] == "system" and g.v["SW-SRS-BRK-060"]["props"]["level"] == "software"
    # both levels are the subsystem's: the SRS is attached to it
    assert {e["to_eid"] for e in g.e.values() if e["type"] == "ALLOCATED_TO" and e["from_eid"].startswith("SYS-SRS-BRK-05")} == {"SUB-BRK-ECU"}
    again = load_traceability(g, load_baseline(s.baseline_yaml), s.documents_dir, only={"SRS-BRK-002"})     # one document reloaded
    assert (again["traces"], again["system_requirements"], again["software_requirements"]) == (2, 3, 4)
    assert sum(e["type"] == "TRACES_TO" for e in g.e.values()) == 19


def test_the_review_lists_the_two_levels_apart(s):
    g = Graph()
    g.load(load_baseline(settings.baseline_yaml))
    load_traceability(g, load_baseline(settings.baseline_yaml), settings.documents_dir)        # the graph BEFORE this document
    rev = review_document(SRS2, SRS2_ENTRY, g, s)
    assert rev["levels"] == {"system": 3, "software": 4}
    reqs = {r["id"]: r for r in rev["requirements"]}
    assert (reqs["SYS-SRS-BRK-051"]["level"], reqs["SYS-SRS-BRK-051"]["level_source"]) == ("system", "id")
    # a software requirement and the system requirement it derives from, in the same document
    assert [(p["id"], p["exists"], p["level"]) for p in reqs["SW-SRS-BRK-060"]["traces_to"]] == [("SYS-SRS-BRK-050", True, "system")]
    assert reqs["SW-SRS-BRK-060"]["traces_to"][0]["text"].startswith("The Brake Control ECU shall prevent sustained lock-up")
    # which system requirements the software has picked up
    assert reqs["SYS-SRS-BRK-050"]["traced_by"] == ["SW-SRS-BRK-060"] and reqs["SYS-SRS-BRK-052"]["traced_by"] == ["SW-SRS-BRK-061"]
    assert reqs["SYS-SRS-BRK-051"]["traced_by"] == [] and "traced_by" not in reqs["SW-SRS-BRK-060"]
    # one level below: the software requirements whose Traces to: names no system requirement that exists
    assert rev["without_parent"] == ["SW-SRS-BRK-062", "SW-SRS-BRK-063"]
    assert (reqs["SW-SRS-BRK-060"]["tier"], reqs["SW-SRS-BRK-060"]["parents"]) == (2, ["SYS-SRS-BRK-050"])
    assert (reqs["SYS-SRS-BRK-050"]["tier"], reqs["SYS-SRS-BRK-050"]["parents"]) == (1, [])
    assert rev["issues"][0] == "SW-SRS-BRK-062: traces to SYS-SRS-BRK-099, which is not a requirement in this document or the graph"
    assert [i.split(":")[0] for i in rev["issues"][1:]] == ["SW-SRS-BRK-062", "SW-SRS-BRK-063"]
    assert all("sits one level below a system requirement" in i for i in rev["issues"][1:])


def test_a_software_requirement_sits_one_level_below_a_system_requirement():
    assert (level_above("software"), level_above("system"), level_above(None)) == ("system", None, None)
    assert (tier("system"), tier("software"), tier("hardware")) == (1, 2, None)
    reqs = {"SYS-SRS-X-010": {"level": "system", "traces_to": ["SSDD-LTV-001 §2"]},
            "SW-SRS-X-020": {"level": "software", "traces_to": ["ICD-X-001 §3", "SYS-SRS-X-010"]},     # under one of this document
            "SW-SRS-X-021": {"level": "software", "traces_to": ["SYS-SRS-Y-040"]},                     # under one already in the graph
            "SW-SRS-X-022": {"level": "software", "traces_to": ["SSF-X-01", "ICD-X-001 §3"]},          # sources only: no parent
            "SW-SRS-X-023": {"level": "software", "traces_to": ["SW-SRS-X-020"]},                      # another software requirement
            "SW-SRS-X-024": {"level": "software", "traces_to": ["SYS-SRS-X-099"]},                     # a parent nobody states
            "SW-SRS-X-025": {"level": "software"}}
    known = {"SYS-SRS-Y-040": "system"}
    assert without_parent(reqs, known) == ["SW-SRS-X-022", "SW-SRS-X-023", "SW-SRS-X-024", "SW-SRS-X-025"]
    assert without_parent(reqs) == ["SW-SRS-X-021", "SW-SRS-X-022", "SW-SRS-X-023", "SW-SRS-X-024", "SW-SRS-X-025"]
    levels = {**known, **{i: p["level"] for i, p in reqs.items()}}
    assert parents_of({**reqs["SW-SRS-X-020"], "id": "SW-SRS-X-020"}, levels) == ["SYS-SRS-X-010"]
    assert parents_of({**reqs["SYS-SRS-X-010"], "id": "SYS-SRS-X-010"}, levels) == []                  # the top level has none


def test_the_review_reports_an_id_that_disagrees_with_the_requirement(s):
    g, _, _ = loaded(s)
    text = (SRS2.replace("- **SYS-SRS-BRK-050** The Brake Control ECU shall", "- **SW-SRS-BRK-050** The Brake Control ECU shall")   # worded as system
                .replace("- **SYS-SRS-BRK-051**", "- **SRS-BRK-051**")                                                     # unmarked, Level: system
                .replace("- **SW-SRS-BRK-060** The software shall", "- **SYS-SRS-BRK-060** The software shall")            # worded as software
                .replace("- **SW-SRS-BRK-061** On a valve fault, the ECU software shall", "- **SRS-BRK-061** On a valve fault, the ECU software shall")   # unmarked, worded as software
                .replace("- **SW-SRS-BRK-063**", "- **REQ-BRK-063**")                                                      # not an SRS id
                .replace("  Level: Software | Verification: I", "  Level: firmware | Verification: I"))
    rev = review_document(text, SRS2_ENTRY, g, s)
    reqs = {r["id"]: (r["level"], r["level_source"]) for r in rev["requirements"]}
    assert reqs["SW-SRS-BRK-050"] == ("software", "id") and reqs["SYS-SRS-BRK-060"] == ("system", "id")      # the id decides
    # no marker: a system requirement first
    assert reqs["SRS-BRK-051"] == ("system", "id") and reqs["SRS-BRK-061"] == ("system", "id")
    assert reqs["REQ-BRK-063"] == ("software", "assumed")
    issues = rev["issues"]
    assert ('SW-SRS-BRK-050: the id says software requirement, but its wording reads as a system requirement '
            '("the brake control ecu shall"). If it is a system requirement, number it SYS-SRS-BRK-050') in issues
    assert not any(i.startswith("SRS-BRK-051:") for i in issues)                # unmarked, and it IS a system requirement: nothing to say
    assert ('SRS-BRK-061: the id has no SYS- or SW- marker, so it is read as a system requirement, but its wording reads '
            'as a software requirement ("the ecu software shall"). If it is a software requirement, number it SW-SRS-BRK-061') in issues
    assert ('SYS-SRS-BRK-060: the id says system requirement, but its wording reads as a software requirement '
            '("the software shall"). If it is a software requirement, number it SW-SRS-BRK-060') in issues
    assert ("REQ-BRK-063: the id does not say whether this is a system or a software requirement: use SYS-SRS-<code>-0NN "
            "(system) or SW-SRS-<code>-0NN (software). Taken as software (assumed)") in issues
    assert "SW-SRS-BRK-062: Level: 'firmware' is not 'system' or 'software'" in issues
    # a system requirement that traces DOWN to a software requirement
    down = SRS2.replace("  Timing: 500 ms max | Verification: T\n", "  Timing: 500 ms max | Verification: T | Traces to: SW-SRS-BRK-061\n")
    assert any(i.startswith("SYS-SRS-BRK-052: a system requirement traces to the software requirement SW-SRS-BRK-061")
               for i in review_document(down, SRS2_ENTRY, g, s)["issues"])


def test_four_part_ids_are_read_whole_everywhere():
    assert _ID.findall("Verifies: SYS-SRS-BRK-050, SRS-BRK-011; TC-BRK-011, ICD-BRK-001 §2.1 and SW-SRS-BRK-060.") == [
        "SYS-SRS-BRK-050", "SRS-BRK-011", "TC-BRK-011", "ICD-BRK-001", "SW-SRS-BRK-060"]
    from esamkit.hybrid import _REQ_ID
    assert _REQ_ID.findall("What verifies SYS-SRS-BRK-050 and SRS-BRK-011, and SW-SRS-BRK-060?") == [
        "SYS-SRS-BRK-050", "SRS-BRK-011", "SW-SRS-BRK-060"]
    from esamkit.traceability import read_test_cases
    tc = read_test_cases("## TC-BRK-050 — Lock-up\nVerifies: SYS-SRS-BRK-050, SW-SRS-BRK-060.\nMethod: Test.\n", "STD-BRK-002").vertices[0]
    assert tc.props["verifies"] == ["SYS-SRS-BRK-050", "SW-SRS-BRK-060"]


def test_the_health_report_names_the_level_and_a_parent_nobody_states(s, onto):
    from esamkit.health import health_report
    g, _, _ = loaded(s)
    data = yaml.safe_load(s.baseline_yaml.read_text())
    rep = health_report(g, onto, data, s.documents_dir, {a["id"]: 1 for a in data["artifacts"]})
    found = {f["where"]: f["message"] for f in next(c for c in rep["checks"] if c["id"] == 4)["findings"]
             if "no test case" in f["message"]}
    assert found["SYS-SRS-BRK-050"].startswith("system requirement: no test case verifies it (SUB-BRK-ECU, SRS-BRK-002)")
    assert found["SW-SRS-BRK-060"].startswith("software requirement: no test case verifies it (SUB-BRK-ECU, SRS-BRK-002)")
    msgs = [f"{f['where']}: {f['message']}" for f in next(c for c in rep["checks"] if c["id"] == 4)["findings"]]
    assert "SW-SRS-BRK-062: traces to SYS-SRS-BRK-099, which no SRS defines" in msgs
    assert not any("SSF-BRK-02" in m or "ICD-BRK-001" in m for m in msgs)      # not requirement ids: not this check's business
    assert not rep["blocked"]


def test_a_test_case_can_verify_either_level(s):
    std = ("# STD-BRK-002 — Brake test description, part 2\n\n## TC-BRK-050 — Wheel lock-up on low friction\n"
           "Verifies: SYS-SRS-BRK-050, SW-SRS-BRK-060.\nMethod: Test.\nPass criteria: no wheel locks for more than 150 ms.\n")
    (s.documents_dir / "STD-BRK-002.md").write_text(std)
    entry = {"id": "STD-BRK-002", "name": "Brake test description, part 2", "type": "std", "revision": "A",
             "attached_to": "SUB-BRK-ECU", "file": "STD-BRK-002.md"}
    s.baseline_yaml.write_text(s.baseline_yaml.read_text() + baseline_line(entry) + "\n")
    g, _, res = loaded(s)
    assert res["unresolved"] == [] and res["verifies"] == 2
    cases = review_document(std, entry, g, s)["test_cases"]
    assert [(c["id"], c["level"]) for c in cases[0]["verifies"]] == [("SYS-SRS-BRK-050", "system"), ("SW-SRS-BRK-060", "software")]


def test_a_document_held_by_the_vehicle_covers_the_subsystems_under_it(s):
    ssdd = {"id": "SSDD-LTV-001", "name": "Vehicle design", "type": "ssdd", "revision": "A", "attached_to": "V-001", "file": "SSDD-LTV-001.md"}
    s.baseline_yaml.write_text(s.baseline_yaml.read_text() + baseline_line(ssdd) + "\n")
    g, _, _ = loaded(s)
    assert missing_documents(g, ["SUB-BRK-ECU", "SUB-DCL"], ["ssdd"]) == []            # the SSDD is on V-001, above both
    assert {"eid": "SUB-ENG-ECM", "doc_type": "std"} in missing_documents(g, ["SUB-ENG-ECM"], ["std"])


def test_ids_keep_their_level_through_a_word_file(tmp_path):
    import wordfiles as wf
    from esamkit.readers import convert
    body = (wf.p("SRS-BRK-002 — Brake Control ECU Requirements, Part 2", "Title") + wf.p("Requirements", "Heading1")
            + wf.p(" The Brake Control ECU shall prevent sustained wheel lock-up.", bold_prefix="SYS-SRS-BRK-050")
            + wf.p(" The software shall command pressure release within 20 ms.", bold_prefix="SW-SRS-BRK-060"))
    (tmp_path / "SRS-BRK-002.docx").write_bytes(wf.make_docx(body))
    text = convert(tmp_path / "SRS-BRK-002.docx", replace(settings, diagrams="local", vision_model="")).text
    reqs = {v.eid: v.props["level"] for v in read_requirements(text, "SRS-BRK-002", "SUB-BRK-ECU").vertices}
    assert reqs == {"SYS-SRS-BRK-050": "system", "SW-SRS-BRK-060": "software"}
