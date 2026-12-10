"""After an approved ingest there are two results, kept apart (esamkit.intake):
the ingestion (is the document in) and the health verification (is the baseline
healthy with it in). Stand-in health reports: no database."""

from esamkit.intake import health_verification, verification_state, verification_summary


def report(integrity=(), findings=(), rollup=50):
    """A health report with the given integrity findings (check 5) and other findings (check 1)."""
    return {"blocked": bool(integrity),
            "checks": [{"id": 1, "title": "required documents", "status": "report",
                        "findings": [{"where": s, "message": m} for s, m in findings]},
                       {"id": 5, "title": "integrity", "status": "blocked" if integrity else "pass",
                        "findings": [{"where": "graph", "message": m} for m in integrity]},
                       {"id": 6, "title": "roll-up", "status": "report", "findings": [],
                        "rollup": [{"name": "SYS-SUSP", "percent": rollup}]}]}


INGESTED = {"ok": True, "checks": [{"check": "chunks stored", "ok": True, "expected": 9, "found": 9},
                                   {"check": "search by title finds it", "ok": True, "expected": "STD-BRK-001", "found": ["STD-BRK-001"]}]}
NOT_INGESTED = {"ok": False, "checks": [{"check": "chunks stored", "ok": False, "expected": 9, "found": 0},
                                        {"check": "search by title finds it", "ok": True, "expected": "STD-BRK-001", "found": ["STD-BRK-001"]}]}


def test_health_passes_and_says_what_the_ingest_changed():
    before = report(findings=[("SUB-BRK-ECU", "no std")])
    hv = health_verification(report(rollup=75), before)
    assert hv["ok"] and hv["integrity"] == "pass" and hv["blocking"] == [] and hv["blocked_before"] is False
    assert len(hv["closed"]) == 1 and hv["opened"] == []
    assert hv["rollup"] == [{"name": "SYS-SUSP", "before": 50, "after": 75}]


def test_a_finding_the_ingest_opened_is_reported_but_does_not_block():
    hv = health_verification(report(findings=[("SW-SRS-ENG-010", "no test verifies it")]), report())
    assert hv["ok"] and len(hv["opened"]) == 1


def test_health_is_blocked_only_by_the_integrity_check():
    hv = health_verification(report(integrity=["STD-BRK-001 has no searchable chunks"]), report())
    assert not hv["ok"] and hv["integrity"] == "blocked" and hv["blocking"] == ["STD-BRK-001 has no searchable chunks"]
    assert hv["blocked_before"] is False
    already = health_verification(report(integrity=["x"]), report(integrity=["x"]))
    assert not already["ok"] and already["blocked_before"] is True
    assert health_verification(report())["blocked_before"] is None          # no report from before the ingest


def test_the_three_outcomes_are_three_states():
    ok, blocked = health_verification(report(), report()), health_verification(report(integrity=["x"]), report())
    assert verification_state({"ingestion": INGESTED, "health": ok}) == "verified"
    assert verification_state({"ingestion": INGESTED, "health": blocked}) == "ingested_health_blocked"
    assert verification_state({"ingestion": NOT_INGESTED, "health": ok}) == "ingestion_failed"
    assert verification_state({"ingestion": NOT_INGESTED, "health": blocked}) == "ingestion_failed"


def test_the_summary_is_two_lines_one_per_result():
    ok = health_verification(report(rollup=75), report(findings=[("SUB-BRK-ECU", "no std")]))
    a, b = verification_summary({"ingestion": INGESTED, "health": ok}, "STD-BRK-001")
    assert a == "Ingestion:           SUCCEEDED  STD-BRK-001 is in the baseline, the search store and the graph (2 of 2 checks)"
    assert b == "Health verification: PASSED     the integrity check passes; findings closed: 1, opened: 0; SYS-SUSP 50% -> 75%"

    # the document is in, the baseline is not healthy: the first line still says SUCCEEDED
    blocked = health_verification(report(integrity=["graph and baseline differ"]), report())
    a, b = verification_summary({"ingestion": INGESTED, "health": blocked}, "STD-BRK-001")
    assert a.startswith("Ingestion:           SUCCEEDED")
    assert b == ("Health verification: BLOCKED    the integrity check fails with 1 finding(s) "
                 "(it passed before this ingest); findings closed: 0, opened: 1")

    # the document is not in, the baseline is healthy
    a, b = verification_summary({"ingestion": NOT_INGESTED, "health": ok}, "STD-BRK-001")
    assert a == "Ingestion:           FAILED     STD-BRK-001 is not fully in (1 of 2 checks; failed: chunks stored)"
    assert b.startswith("Health verification: PASSED")

    already = health_verification(report(integrity=["x"]), report(integrity=["x"]))
    assert "(it was already blocked before this ingest)" in verification_summary({"ingestion": INGESTED, "health": already}, "X")[1]


def test_a_run_summary_carries_the_two_results(tmp_path):
    import json
    from esamkit import runs
    folder = tmp_path / "20261208_140100_review_STD-BRK-001"
    folder.mkdir()
    blocked = health_verification(report(integrity=["x"]), report())
    (folder / "state.json").write_text(json.dumps({"run_id": folder.name, "kind": "intake", "state": "ingested_health_blocked",
                                                   "entry": {"id": "STD-BRK-001"}, "verification": {"ingestion": INGESTED, "health": blocked}}))
    s = runs.summary(folder)
    assert (s["state"], s["ingestion"], s["health"]) == ("ingested_health_blocked", True, False)
    (folder / "state.json").write_text(json.dumps({"run_id": folder.name, "kind": "intake", "state": "awaiting_approval"}))
    s = runs.summary(folder)
    assert s["ingestion"] is None and s["health"] is None          # not approved yet: neither result exists
