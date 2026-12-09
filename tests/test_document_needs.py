"""The ontology's required-document rules cover systems and variants as well as subsystems.

One function, coverage.document_needs, says what each entry must have; the health report, the baseline
commands, the inbox check and the crew's coverage tool all read it. No database and no model needed:
the graph here is the baseline file held in memory."""

import argparse
import shutil

import pytest
import yaml

from crew import baseline_admin
from esamkit.baseline import load_baseline
from esamkit.config import settings
from esamkit.coverage import document_needs, needs_lines, snapshot_of_baseline
from esamkit.health import health_report
from esamkit.ontology import Ontology, load_ontology, rule_classes

ONTO = load_ontology()


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "baseline.yaml"
    shutil.copy2(settings.baseline_yaml, p)
    return p


def needs(path, onto=ONTO):
    return document_needs(snapshot_of_baseline(load_baseline(path)), onto)


def state(entry):
    return {t: ("has" if r["documents"] else "covered" if r["covered_by"] else "missing") for t, r in entry["required"].items()}


class MemoryGraph:
    """What the health report asks of a graph, answered from the baseline file."""

    def __init__(self, path):
        self.snap = snapshot_of_baseline(load_baseline(path))
        self.V = {v["eid"]: v for v in self.snap["vertices"]}
        self.parent = {e["from_eid"]: e["to_eid"] for e in self.snap["edges"] if e["type"] == "PART_OF"}

    def snapshot(self):
        return self.snap

    def ancestors(self, eid):
        out = []
        while eid:
            p = self.V[eid]["props"]
            out.append({"eid": eid, "label": self.V[eid]["label"], "name": p.get("name"), "wbs_code": p.get("wbs_code")})
            eid = self.parent.get(eid)
        return out

    def message_origins(self, message):
        return ["somewhere"]

    def untested_requirements(self):
        return []


def health(path):
    rep = health_report(MemoryGraph(path), ONTO, yaml.safe_load(path.read_text()), settings.documents_dir, {})
    return {c["id"]: c for c in rep["checks"]}


def cli(*argv):
    ap = argparse.ArgumentParser()
    baseline_admin.add_arguments(ap)
    ns = ap.parse_args(list(argv))
    ns.env = None
    return ns


# ── the rules ────────────────────────────────────────────────────────────────

def test_the_shipped_rules_name_systems_and_variants():
    rules = ONTO.rules["required_documents"]
    assert [rule_classes(r) for r in rules] == [["Subsystem"]] * 3 + [["Variant"], ["System"]]
    assert ONTO.required_documents({}, False, "System").keys() == {"ssdd"}
    assert ONTO.required_documents({}, False, "Variant").keys() == {"ssdd"}
    assert ONTO.required_documents({}, False, "Vehicle") == {}                   # the SSDD above the systems is the variant's, not the vehicle's
    assert ONTO.attach_classes("ssdd") == ["Variant", "System", "Subsystem"]
    assert ONTO.required_documents({}, False, "Subsystem") == {}                 # hardware with no interface: nothing
    assert ONTO.required_documents({}, False, "Function") == {}
    assert ONTO.required_types() == ["srs", "sdd", "icd", "std"]                # the subsystem coverage columns
    assert ONTO.check_self() == []


@pytest.mark.parametrize("rule, message", [
    ({"applies_to": ["Function"], "when": [], "require": ["ssdd"], "why": "x"}, "Function"),
    ({"applies_to": ["System"], "when": [], "require": ["icd"], "why": "x"}, "could never be met"),
])
def test_a_rule_that_could_never_be_met_fails_the_ontology_check(rule, message):
    data = yaml.safe_load(settings.ontology_yaml.read_text())
    data["rules"]["required_documents"].append(rule)
    found = [f.message for f in Ontology(data).check_self() if f.level == "error"]
    assert len(found) == 1 and message in found[0]


# ── what each entry needs ────────────────────────────────────────────────────

def test_the_sample_vehicle(path):
    n = needs(path)
    assert {e: state(x) for e, x in n.items() if x["class"] != "Subsystem"} == {
        "VAR-001": {"ssdd": "missing"}, "SYS-SUSP": {"ssdd": "has"}, "SYS-PWR": {"ssdd": "has"}, "SYS-VETR": {"ssdd": "missing"}}
    assert n["SYS-SUSP"]["required"]["ssdd"]["documents"] == ["SSDD-SUSP-001"]
    assert state(n["SUB-BRK-ECU"]) == {"srs": "has", "sdd": "has", "std": "missing", "icd": "has"}
    assert n["SUB-BRK-ECU"]["safety_critical"] and n["SYS-SUSP"]["safety_critical"] and not n["SYS-PWR"]["safety_critical"]
    assert needs_lines("SYS-VETR", n, ONTO)[0].startswith("  SSDD  MISSING")
    assert needs_lines("SYS-SUSP", n, ONTO)[0].startswith("  SSDD  has SSDD-SUSP-001")
    assert needs_lines("FAM-001", n, ONTO) == []                                # no rule is about a family


def test_a_variant_level_document_covers_the_systems_under_it(path):
    text = path.read_text().rstrip("\n") + (
        '\n  - { id: SSDD-LTV-001, name: "LTV System Design", type: ssdd, revision: A, attached_to: VAR-001, file: SSDD-LTV-001.md }\n')
    path.write_text(text)
    n = needs(path)
    assert state(n["VAR-001"]) == {"ssdd": "has"} and "V-001" not in n
    assert state(n["SYS-VETR"]) == {"ssdd": "covered"}
    assert n["SYS-VETR"]["required"]["ssdd"]["covered_by"] == [{"document": "SSDD-LTV-001", "on": "VAR-001"}]
    assert not n["SYS-VETR"]["required"]["ssdd"]["missing"]
    assert state(n["SYS-SUSP"]) == {"ssdd": "has"}                              # its own comes first
    assert "covered by SSDD-LTV-001 (on VAR-001)" in needs_lines("SYS-VETR", n, ONTO)[0]
    assert [f["where"] for f in health(path)[1]["findings"] if not f["where"].startswith("SUB-")] == []


def test_a_condition_on_a_system_holds_when_it_holds_under_it(path):
    data = yaml.safe_load(settings.ontology_yaml.read_text())
    data["rules"]["required_documents"].append(
        {"applies_to": ["System"], "when": ["safety_critical"], "require": ["stp"], "why": "Safety-critical systems plan their tests."})
    data["document_types"]["stp"]["attaches_to"] = ["System", "Subsystem"]
    onto = Ontology(data)
    assert onto.check_self() == []
    n = needs(path, onto)
    assert state(n["SYS-SUSP"]) == {"ssdd": "has", "stp": "missing"}            # the brake ECU under it is safety-critical
    assert state(n["SYS-PWR"]) == {"ssdd": "has"}


# ── what is added is told what it needs ──────────────────────────────────────

def test_a_new_system_and_a_new_vehicle_need_their_documents(path, capsys):
    s = type("S", (), {"baseline_yaml": path, "ontology_yaml": settings.ontology_yaml,
                      "graph_auto_reload": False})()
    run = lambda *argv: baseline_admin.run(cli(*argv), s=s)                    # noqa: E731

    assert run("add", "system", "Fire Control", "--in", "VAR-001") == 0
    out = capsys.readouterr().out
    assert "Documents the ontology's rules require of SYS-FC:\n  SSDD  MISSING" in out
    assert "Until they are ingested (python -m crew.main review <file>)" in out
    assert state(needs(path)["SYS-FC"]) == {"ssdd": "missing"}

    assert run("add", "subsystem", "Fire Control Computer", "--in", "SYS-FC", "--safety-critical", "yes", "--os", "rtos") == 0
    out = capsys.readouterr().out
    new = next(e for e, x in needs(path).items() if x["name"] == "Fire Control Computer")
    assert f"Documents the ontology's rules require of {new}:" in out
    assert state(needs(path)[new]) == {"srs": "missing", "sdd": "missing", "std": "missing"}
    assert needs(path)["SYS-FC"]["safety_critical"]

    assert run("add", "vehicle", "SYNTH-MTV Ground Vehicle System") == 0
    out = capsys.readouterr().out
    # a new vehicle comes with a family and a lead variant: the variant is what needs the SSDD
    vehicle = next(e for e, x in needs(path).items() if x["class"] == "Variant" and e != "VAR-001")
    assert f"Documents the ontology's rules require of {vehicle}:\n  SSDD  MISSING" in out
    assert "Documents the ontology's rules require of V-002" not in out

    assert run("add", "system", "Armament", "--in", "VAR-001", "--dry-run") == 0
    assert "Documents the ontology's rules require" not in capsys.readouterr().out          # nothing was added

    assert run("show", "SYS-FC") == 0
    assert "Documents the ontology's rules require of it:\n  SSDD  MISSING" in capsys.readouterr().out
    assert run("show", "SYS-SUSP") == 0
    assert "  SSDD  has SSDD-SUSP-001" in capsys.readouterr().out

    c = health(path)
    found = {f["where"]: f for f in c[1]["findings"]}
    assert {"SYS-FC", "SYS-VETR", "VAR-001", vehicle, new} <= set(found)
    assert found["SYS-FC"]["message"].startswith("system Fire Control has no SSDD, on itself or on what it is part of")
    assert not found["SYS-FC"]["critical"] and found[new]["critical"]           # the subsystem's gap is the critical one


def test_the_health_report_counts_systems_and_the_variant(path):
    c = health(path)
    assert [(f["where"], f["critical"]) for f in c[1]["findings"]] == [
        ("SUB-BRK-ECU", True), ("SUB-DCL", False), ("SUB-ENG-ECM", False), ("SUB-J1939-BB", True),
        ("SYS-VETR", False), ("VAR-001", False)]
    roll = {r["eid"]: (r["present"], r["required"], r["percent"]) for r in c[6]["rollup"]}
    assert roll == {"V-001": (7, 13, 54), "FAM-001": (7, 13, 54), "VAR-001": (7, 13, 54),
                    "SYS-SUSP": (4, 5, 80), "SYS-VETR": (2, 5, 40), "SYS-PWR": (1, 2, 50)}
