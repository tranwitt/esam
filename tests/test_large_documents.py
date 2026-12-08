"""Very large documents: thousands of requirements and test cases in one
document. Ids run to five digits, every stage stays fast, and what the agents
are handed stays small (esamkit/compact.py). No database, no model."""

import json
import time
from dataclasses import replace

import pytest

from esamkit import compact, intake, restructure as rs, traceability as trace
from esamkit.config import settings
from esamkit.intake import read_header
from test_requirement_levels import Graph

N = 3000            # software requirements; 300 system requirements; 2,850 test cases


def _head(doc, name, kind, owner, col):
    return f"# {doc} — {name}\n\n| Document | Type | Revision | {col} |\n|---|---|---|---|\n| {doc} | {kind} | A | {owner} |\n\n## 1. Scope\n\nLarge.\n\n"


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    """The sample corpus plus an SSDD, an SRS and an STD of thousands of entries, loaded into a graph."""
    import shutil
    root = tmp_path_factory.mktemp("big")
    docs = root / "documents"
    shutil.copytree(settings.documents_dir, docs)
    s_count = N // 10
    (docs / "SSDD-BIG-001.md").write_text(_head("SSDD-BIG-001", "Big system design", "SSDD", "SYS-PWR", "System") + "## 6. System requirements\n\n" + "".join(
        f"- **SYS-SSDD-BIG-{n:03d}** The Power Package system shall provide function {n}.\n  Verification: T\n" for n in range(10, 10 + s_count)))
    (docs / "SRS-BIG-001.md").write_text(_head("SRS-BIG-001", "Big software requirements", "SRS", "SUB-ENG-ECM", "Subsystem") + "## 3. Requirements\n\n" + "".join(
        f"- **SW-SRS-BIG-{n:03d}** The software shall compute output {n} every {n % 50 + 5} ms.\n"
        f"  Verification: T | Traces to: SYS-SSDD-BIG-{10 + n % s_count:03d}\n" for n in range(10, 10 + N)))
    (docs / "STD-BIG-001.md").write_text(_head("STD-BIG-001", "Big test description", "STD", "SUB-ENG-ECM", "Subsystem") + "".join(
        f"## TC-BIG-{n:03d} — Output {n} timing\n\nVerifies: SW-SRS-BIG-{n:03d}.\nMethod: Test.\nPass criteria: within limit.\n\n"
        for n in range(10, 10 + N - N // 20)))
    lines = settings.baseline_yaml.read_text().rstrip("\n").split("\n")
    k = lines.index("artifacts:") + 1
    while k < len(lines) and (lines[k].startswith(" ") or not lines[k].strip()):
        k += 1
    while not lines[k - 1].strip():
        k -= 1
    lines[k:k] = [f'  - {{id: {i}, name: "{n}", type: {t}, revision: A, attached_to: {o}, file: {i}.md}}' for i, n, t, o in (
        ("SSDD-BIG-001", "Big system design", "ssdd", "SYS-PWR"), ("SRS-BIG-001", "Big software requirements", "srs", "SUB-ENG-ECM"),
        ("STD-BIG-001", "Big test description", "std", "SUB-ENG-ECM"))]
    (root / "baseline.yaml").write_text("\n".join(lines) + "\n")
    s = replace(settings, baseline_yaml=root / "baseline.yaml", documents_dir=docs, diagrams="local", vision_model="")
    graph = Graph()
    started = time.monotonic()
    loaded = intake.reload_graph(graph, s)
    return s, graph, loaded, time.monotonic() - started


def test_ids_run_to_five_digits():
    for good in ("SW-SRS-BRK-010", "SW-SRS-BRK-999", "SW-SRS-BRK-1000", "SYS-SSDD-LTV-99999", "SRS-BRK-12345"):
        assert trace._REQUIREMENT.match(good), good
    for bad in ("SRS-BRK-001", "SRS-BRK-009", "SW-SRS-BRK-0100", "SW-SRS-BRK-100000", "SW-SRS-BRK-01"):
        assert not trace._REQUIREMENT.match(bad), bad                       # 001-009 are documents; no leading zero on four digits
    text = ("- **SW-SRS-BRK-12345** The software shall do it.\n  Verification: T | Traces to: SYS-SSDD-SUSP-1040\n\n"
            "## TC-BRK-10011 — A test\n\nVerifies: SW-SRS-BRK-12345.\n")
    reqs = trace.read_requirements(text, "SRS-BRK-001", "SUB-BRK-ECU")
    assert reqs.vertices[0].props["id"] == "SW-SRS-BRK-12345"
    assert ("SW-SRS-BRK-12345", "SYS-SSDD-SUSP-1040", "DERIVED_FROM") in {(e.from_eid, e.to_eid, e.type) for e in reqs.edges}
    cases = trace.read_test_cases(text, "STD-BRK-001")
    assert cases.vertices[0].props["id"] == "TC-BRK-10011"
    assert ("TC-BRK-10011", "SW-SRS-BRK-12345", "VERIFIES") in {(e.from_eid, e.to_eid, e.type) for e in cases.edges}
    from esamkit.ontology import default_ontology
    onto = default_ontology().data["classes"]
    import re
    assert re.match(onto["Requirement"]["id_pattern"], "SW-SRS-BRK-12345") and re.match(onto["TestCase"]["id_pattern"], "TC-BRK-10011")


def test_thousands_of_requirements_load_and_link(big):
    s, graph, loaded, seconds = big
    snap = graph.snapshot()
    reqs = [v for v in snap["vertices"] if v["label"] == "Requirement"]
    assert sum(v["props"]["source_artifact"] == "SRS-BIG-001" for v in reqs) == N
    assert sum(v["props"]["source_artifact"] == "SSDD-BIG-001" for v in reqs) == N // 10
    derived = [e for e in snap["edges"] if e["type"] == "DERIVED_FROM" and e["from_eid"].startswith("SW-SRS-BIG-")]
    verifies = [e for e in snap["edges"] if e["type"] == "VERIFIES" and e["to_eid"].startswith("SW-SRS-BIG-")]
    assert len(derived) == N and len(verifies) == N - N // 20
    assert f"SW-SRS-BIG-{N + 9}" in {v["eid"] for v in reqs}                 # a four-digit id
    assert seconds < 20, f"loading took {seconds:.1f} s"


def test_the_review_of_a_large_document_is_quick_and_the_agents_get_a_summary(big):
    s, graph, _, _ = big
    text = (s.documents_dir / "SRS-BIG-001.md").read_text()
    started = time.monotonic()
    review = intake.review_document(text, read_header(text), graph, s)
    assert time.monotonic() - started < 30
    assert len(review["requirements"]) == N and review["issues"] == [] and review["without_parent"] == []
    whole = len(json.dumps(review, default=str))
    shown = compact.review_for_agent(review, where="work/runs/x/review.json")
    small = len(json.dumps(shown, default=str))
    assert whole > 1_000_000 and small < 40_000, (whole, small)             # megabytes on disk, a few pages for the model
    assert shown["summary"]["requirements"] == {"total": N, "by_level": {"software": N}, "with_verification_method": N,
                                                 "linked_to_the_other_level": N}
    assert len(shown["requirements"]) == compact.LIMIT + 1
    assert shown["requirements"][-1] == f"... {N - 40} more: {N} in all, the first 40 shown. All of them: work/runs/x/review.json"
    assert "This document is large" in shown["note"]

    std = (s.documents_dir / "STD-BIG-001.md").read_text()
    review = intake.review_document(std, read_header(std), graph, s)
    assert compact.review_summary(review)["test_cases"] == {"total": N - N // 20, "requirements_verified": N - N // 20}
    assert len(review["still_untested"]) >= N // 20                          # the 150 the test description leaves out


def test_issues_of_one_kind_are_counted_together():
    issues = [f"SW-SRS-RAW-{n:03d}: no system requirement above it (Traces to: names none)" for n in range(10, 3010)]
    issues += ["SW-SRS-RAW-020: no 'shall'", "the document names SUB-XYZ, which is not in the baseline"]
    groups = compact.group_issues(issues)
    assert groups[0] == {"issue": "<id>: no system requirement above it (Traces to: names none)", "count": 3000,
                         "examples": [f"SW-SRS-RAW-0{n}" for n in (10, 11, 12, 13, 14)]}
    assert {g["issue"]: g["count"] for g in groups[1:]} == {"<id>: no 'shall'": 1, "the document names SUB-XYZ, which is not in the baseline": 1}
    shown = compact.review_for_agent({"sections": [], "chunks": 1, "issues": issues})
    assert shown["summary"]["issues"] == {"total": 3002, "kinds": 3} and len(shown["issues"]) == 3
    short = compact.review_for_agent({"sections": [], "chunks": 1, "issues": issues[:5]})
    assert short["issues"] == issues[:5] and "note" not in short             # a normal review is handed over as it is


def test_long_lists_are_cut_for_the_agent_wherever_they_are():
    obj = {"checks": [{"check": "requirements in graph", "expected": list(range(5000)), "found": list(range(5000))}], "few": [1, 2, 3]}
    shown, cut = compact.for_agent(obj, where="run/tool_verify_ingestion_3.json")
    assert cut == 2 and shown["few"] == [1, 2, 3] and len(shown["checks"][0]["expected"]) == 41
    assert shown["checks"][0]["found"][-1] == "... 4960 more: 5000 in all, the first 40 shown. All of them: run/tool_verify_ingestion_3.json"
    assert compact.for_agent({"a": [1, 2]}) == ({"a": [1, 2]}, 0)


def test_restructure_numbers_thousands_of_statements(big):
    s, _, _, _ = big
    rows = "".join(f"| RAW-{n} | The software shall display item {n}. | Test |\n" for n in range(1, 12001))
    text = _head("SRS-RAW-001", "Raw", "SRS", "SUB-DCL", "Subsystem") + f"## 3. Requirements\n\n| Req ID | Requirement | Verification |\n|---|---|---|\n{rows}"
    started = time.monotonic()
    res = rs.restructure(text, read_header(text), rs.taken_ids(s))
    assert time.monotonic() - started < 30
    ids = [st.id for st in res["statements"]]
    assert len(ids) == len(set(ids)) == 12000 and res["problems"] == []
    assert ids[0] == "SW-SRS-RAW-010" and ids[-1] == "SW-SRS-RAW-12009" and all(trace._REQUIREMENT.match(i) for i in ids)
    got = trace.read_requirements(res["text"], "SRS-RAW-001", "SUB-DCL")
    assert len(got.vertices) == 12000 and got.vertices[-1].props["original_id"] == "RAW-12000"
