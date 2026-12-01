"""A requirement's link to the document it was derived from (SOURCED_FROM):
a requirement written for one subsystem that points back to a system-level
or vehicle-level design description (SSDD), or to an ICD."""

import shutil
from dataclasses import replace

import pytest
import yaml

from crew import graph_admin
from esamkit import intake
from esamkit.baseline import load_baseline
from esamkit.config import PROJECT_ROOT, settings
from esamkit.health import health_report
from esamkit.ontology import load_ontology
from esamkit.traceability import derived_from, load_traceability, read_requirements, sources_of
from test_graph_admin import FakeGraph
from test_requirement_levels import Graph

STAGED = PROJECT_ROOT / "lessons" / "06_missing_document" / "staged"
SRS = """# SRS-ENG-001 — Engine Control Module Software Requirements

| Document | Type | Revision | Subsystem |
|---|---|---|---|
| SRS-ENG-001 | SRS | A | SUB-ENG-ECM |

## 3. Requirements

- **SYS-SRS-ENG-040** The Engine Control Module shall keep the engine running with no data bus.
  Verification: T | Traces to: SSDD-LTV-001 §2, SSDD-PWR-001 §5, SSDD-LTV-001 § 4
- **SW-SRS-ENG-010** The software shall stop limiting engine torque when no EBC1 frame is received for 300 ms.
  Timing: 300 ms | Verification: T | Traces to: SYS-SRS-ENG-040, SSDD-PWR-001 §3, ICD-ENG-001 §2.1, SSF-ENG-03, SRS-ENG-001
- **SW-SRS-ENG-011** The software shall report its state every 10 ms.
  Verification: T | Traces to: SSDD-PWR-001
"""


def test_a_document_on_the_traces_to_line_becomes_a_link_with_its_sections():
    ex = read_requirements(SRS, "SRS-ENG-001", "SUB-ENG-ECM")
    links = {(e.from_eid, e.to_eid): e.props for e in ex.edges if e.type == "SOURCED_FROM"}
    assert links == {("SYS-SRS-ENG-040", "SSDD-LTV-001"): {"sections": ["2", "4"]},      # one link per document, its sections together
                     ("SYS-SRS-ENG-040", "SSDD-PWR-001"): {"sections": ["5"]},
                     ("SW-SRS-ENG-010", "SSDD-PWR-001"): {"sections": ["3"]},
                     ("SW-SRS-ENG-010", "ICD-ENG-001"): {"sections": ["2.1"]},
                     ("SW-SRS-ENG-011", "SSDD-PWR-001"): {"sections": []}}               # the whole document
    # a requirement, a safety function and the document itself are not sources
    assert not any(to in ("SYS-SRS-ENG-040", "SSF-ENG-03", "SRS-ENG-001") for _, to in links)
    # the requirement is still allocated to its subsystem and its parent requirement
    assert {(e.type, e.to_eid) for e in ex.edges if e.from_eid == "SW-SRS-ENG-010"} >= {
        ("ALLOCATED_TO", "SUB-ENG-ECM"), ("SPECIFIED_IN", "SRS-ENG-001"), ("TRACES_TO", "SYS-SRS-ENG-040")}


@pytest.fixture
def s(tmp_path):
    """The sample baseline plus a VEHICLE-level SSDD (attached to V-001) and an SRS for the engine controller."""
    docs = tmp_path / "documents"
    shutil.copytree(settings.documents_dir, docs)
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    shutil.copy2(STAGED / "SSDD-LTV-001.md", docs / "SSDD-LTV-001.md")
    (docs / "SRS-ENG-001.md").write_text(SRS)
    for name in ("SSDD-LTV-001.md", "SRS-ENG-001.md"):
        entry = intake.read_header((docs / name).read_text())
        intake._append_artifact(tmp_path / "baseline.yaml", intake.baseline_line(entry))
    return replace(settings, baseline_yaml=tmp_path / "baseline.yaml", documents_dir=docs)


def test_a_subsystem_requirement_is_linked_to_the_vehicle_and_the_system_ssdd_in_the_graph(s):
    graph = FakeGraph()
    counts = intake.reload_graph(graph, s)
    assert counts["sourced"] == 4 + 3                          # this SRS's four, and the three in the sample corpus
    assert counts["sources_not_in_graph"] == [{"requirement": "SW-SRS-ENG-010", "cites": "ICD-ENG-001"}]
    snap = graph.snapshot()
    edges = {(e["from_eid"], e["type"], e["to_eid"]) for e in snap["edges"]}
    assert {("SYS-SRS-ENG-040", "SOURCED_FROM", "SSDD-LTV-001"), ("SYS-SRS-ENG-040", "SOURCED_FROM", "SSDD-PWR-001"),
            ("SW-SRS-ENG-010", "SOURCED_FROM", "SSDD-PWR-001"), ("SYS-SRS-ENG-040", "ALLOCATED_TO", "SUB-ENG-ECM"),
            ("V-001", "HAS_ARTIFACT", "SSDD-LTV-001"), ("SYS-PWR", "HAS_ARTIFACT", "SSDD-PWR-001")} <= edges
    assert not any(t == "SOURCED_FROM" and to == "ICD-ENG-001" for _, t, to in edges)        # not ingested: no vertex to link to
    assert not any(t == "TRACES_TO" and to.startswith("SSDD") for _, t, to in edges)         # TRACES_TO stays requirement to requirement

    # from the requirement: the documents it came from, and what each is attached to
    assert sources_of(snap, "SYS-SRS-ENG-040") == [
        {"document": "SSDD-LTV-001", "name": "SYNTH-LTV Vehicle System/Subsystem Design Description", "type": "ssdd",
         "attached_to": "V-001", "sections": ["2", "4"]},
        {"document": "SSDD-PWR-001", "name": "Power Package/Drive Train System Design Description", "type": "ssdd",
         "attached_to": "SYS-PWR", "sections": ["5"]}]
    # from the document: what was derived from it, and the subsystem each landed on
    assert [(r["requirement"], r["level"], r["sections"], r["allocated_to"], r["specified_in"])
            for r in derived_from(snap, "SSDD-LTV-001")] == [("SYS-SRS-ENG-040", "system", ["2", "4"], "SUB-ENG-ECM", "SRS-ENG-001")]
    assert [r["requirement"] for r in derived_from(snap, "SSDD-PWR-001")] == ["SW-SRS-ENG-010", "SW-SRS-ENG-011", "SYS-SRS-ENG-040"]
    assert derived_from(snap, "SDD-BRK-001") == []

    # the graph utility agrees that this is what the graph should hold
    assert graph_admin.status(graph, s)["in_step"]
    # reloading one document replaces its links without doubling them
    before = len(snap["edges"])
    load_traceability(graph, load_baseline(s.baseline_yaml), s.documents_dir, only={"SRS-ENG-001"})
    assert len(graph.snapshot()["edges"]) == before


def test_the_link_appears_once_the_cited_document_is_ingested(s):
    graph = FakeGraph()
    intake.reload_graph(graph, s)
    assert not derived_from(graph.snapshot(), "ICD-ENG-001")
    shutil.copy2(STAGED / "ICD-ENG-001.md", s.documents_dir / "ICD-ENG-001.md")
    intake._append_artifact(s.baseline_yaml, intake.baseline_line(
        intake.read_header((s.documents_dir / "ICD-ENG-001.md").read_text())))
    counts = intake.reload_graph(graph, s)
    assert counts["sources_not_in_graph"] == []
    assert [(r["requirement"], r["sections"]) for r in derived_from(graph.snapshot(), "ICD-ENG-001")] == [("SW-SRS-ENG-010", ["2.1"])]


def test_the_sample_corpus_shows_a_system_ssdd_flowing_down_to_a_subsystem():
    graph = FakeGraph()
    counts = intake.reload_graph(graph, settings)
    assert counts["sourced"] == 3 and counts["sources_not_in_graph"] == []
    got = derived_from(graph.snapshot(), "SSDD-SUSP-001")
    assert [(r["requirement"], r["sections"], r["allocated_to"]) for r in got] == [
        ("SYS-SRS-BRK-041", ["2.1"], "SUB-BRK-ECU"), ("SYS-SRS-BRK-042", ["4"], "SUB-BRK-ECU")]
    assert [x["document"] for x in sources_of(graph.snapshot(), "SYS-SRS-BRK-042")] == ["SSDD-SUSP-001", "ICD-BRK-001"]


def test_health_and_review_name_a_source_that_is_not_in_the_baseline(s):
    graph = Graph()
    intake.reload_graph(graph, s)
    data = yaml.safe_load(s.baseline_yaml.read_text())
    rep = health_report(graph, load_ontology(), data, s.documents_dir, {a["id"]: 1 for a in data["artifacts"]})
    trace = next(c for c in rep["checks"] if c["id"] == 4)
    said = [f["message"] for f in trace["findings"] if f["where"] == "SW-SRS-ENG-010"]
    assert any("traces to ICD-ENG-001 §2.1, but ICD-ENG-001 is not a document in the baseline" in m for m in said)
    assert not any("is not a document" in f["message"] and "SSDD" in f["message"] for f in trace["findings"])   # linked: no finding

    # the review of the SRS before it is ingested says the same, and lists what each requirement is derived from
    graph.remove_derived("SRS-ENG-001")
    entry = intake.read_header(SRS)
    review = intake.review_document(SRS, entry, graph, s)
    by_id = {r["id"]: r for r in review["requirements"]}
    assert by_id["SYS-SRS-ENG-040"]["derived_from"] == [
        {"document": "SSDD-LTV-001", "section": "2", "in_baseline": True}, {"document": "SSDD-PWR-001", "section": "5", "in_baseline": True},
        {"document": "SSDD-LTV-001", "section": "4", "in_baseline": True}]
    assert [i for i in review["issues"] if "not a document in the baseline" in i] == [
        "SW-SRS-ENG-010: traces to ICD-ENG-001 §2.1, but ICD-ENG-001 is not a document in the baseline: ingest it first, "
        "or the requirement will have no link to it in the graph"]


def test_the_ontology_has_the_relationship_and_the_cockpit_draws_it():
    rel = load_ontology().relationships["SOURCED_FROM"]
    assert (rel["from"], rel["to"]) == (["Requirement"], ["DesignArtifact"])
    page = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()
    assert 'e.type === "SOURCED_FROM") sourced.push(e)' in page and '"Derived from"' in page \
        and '"Requirements derived from it"' in page
