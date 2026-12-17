"""A requirement a document states more than once becomes one requirement (esamkit.restructure.unique):
in a summary and the body, in the body and a table that lists the requirements again, in the contents, in
a sentence that points back. What may be two requirements is kept apart and flagged."""

import time
from esamkit import restructure as rs
from esamkit.traceability import read_requirements

HEAD = "# SRS-BRK-002 — Brake ECU software requirements, increment 2\n\nRevision: A\n\n"
HOLD = "The software shall hold the brake on a slope."
ENTRY = {"id": "SRS-BRK-002", "type": "SRS", "revision": "A"}


def found(body: str) -> tuple[list, list]:
    kept, dropped = rs.find_all(HEAD + body, weak=True)
    return [(st.layout, st.own_id, st.text) for st in kept], [(d["statement"].line, d["why"]) for d in dropped]


def test_a_summary_and_the_body_state_one_requirement():
    kept, dropped = found(f"## 1 Summary\n\n{HOLD}\n\n## 3 Requirements\n\nREQ-1: {HOLD}\n")
    assert kept == [("numbered", "REQ-1", HOLD)]                    # the one the document marks, not the summary's
    assert dropped == [(7, "the same words are stated again")]
    (st,) = rs.find(HEAD + f"## 1 Summary\n\n{HOLD}\n\n## 3 Requirements\n\nREQ-1: {HOLD}\n", weak=True)
    assert st.repeats == [{"line": 7, "layout": "prose"}] and st.flags == []     # where else it is; nothing for the SE to look at


def test_a_table_that_lists_the_requirements_again_adds_what_it_knows():
    doc = (HEAD + f"## 3 Requirements\n\nREQ-1: {HOLD}\n\nREQ-2: The software shall release the brake when the driver accelerates.\n\n"
           "## 5 Traceability\n\n| ID | Requirement | Parent | Method |\n|---|---|---|---|\n"
           f"| REQ-1 | {HOLD} | SYS-SSDD-SUSP-040 | Test |\n| REQ-2 | The software shall release the brake… | SYS-SSDD-SUSP-041 | Analysis |\n")
    res = rs.restructure(doc, ENTRY)
    assert [(st.id, st.own_id, st.attrs) for st in res["statements"]] == [
        ("SW-SRS-BRK-010", "REQ-1", {"Verification": "T", "Traces to": "SYS-SSDD-SUSP-040"}),
        ("SW-SRS-BRK-020", "REQ-2", {"Verification": "A", "Traces to": "SYS-SSDD-SUSP-041"})]
    assert res["statements"][1].text.endswith("when the driver accelerates.")            # the full words, not the table's cut ones
    assert [(r["original_id"], r["why"], r["same_as"]) for r in res["repeats"]] == [
        ("REQ-1", "REQ-1 is stated again", "SW-SRS-BRK-010"), ("REQ-2", "REQ-2 is stated again, cut short", "SW-SRS-BRK-020")]
    assert res["problems"] == []
    got = read_requirements(res["text"], "SRS-BRK-002", "BRK", doc_type="srs").vertices
    assert [v.props["id"] for v in got] == ["SW-SRS-BRK-010", "SW-SRS-BRK-020"]         # two in the graph, not four


def test_the_contents_a_pointer_and_a_change_of_case_are_not_second_requirements():
    kept, dropped = found("## Contents\n\n3.1 The software shall hold the brake on a slope ........ 4\n\n"
                          f"## 3 Requirements\n\n### 3.1 Brake hold\n\n{HOLD}\n")
    assert kept == [("heading", "3.1", HOLD)] and dropped == [(7, "an entry of the table of contents")]
    kept, dropped = found(f"## 3 Requirements\n\n| ID | Requirement |\n|---|---|\n| REQ-1 | {HOLD} |\n\nAs stated in REQ-1, the software shall hold the brake on a slope.\n")
    assert kept == [("table", "REQ-1", HOLD)] and dropped == [(11, "it points back at a requirement stated elsewhere")]
    kept, dropped = found(f"## 1 Overview\n\nAs required by the customer, the software shall hold the brake on a slope.\n\n## 3 Requirements\n\n- {HOLD}\n")
    assert kept == [("list", "", HOLD)] and [why for _, why in dropped] == ["it points back at a requirement stated elsewhere"]
    kept, dropped = found(f"## 3 Requirements\n\n- {HOLD}\n- The Software shall  hold the brake on a slope\n- “the software shall hold the brake on a slope”;\n")
    assert kept == [("list", "", HOLD)] and len(dropped) == 2


def test_what_the_document_already_has_in_esams_form_is_not_converted_again():
    formed = f"- **SW-SRS-BRK-050** {HOLD}\n  Verification: T | Original id: REQ-1\n\n"
    res = rs.restructure(HEAD + f"## 1 Overview\n\nthe software shall hold the brake on a slope\n\n## 3 Requirements\n\n{formed}"
                         "REQ-1: The software shall keep the brake applied on a gradient.\n\nREQ-2: The software shall release the brake.\n", ENTRY, weak=True)
    assert [(st.id, st.own_id) for st in res["statements"]] == [("SW-SRS-BRK-010", "REQ-2")] and res["already"] == ["SW-SRS-BRK-050"]
    assert [(r["why"], r["same_as"]) for r in res["repeats"]] == [
        ("already a requirement of this document", "SW-SRS-BRK-050"),
        ("already a requirement of this document (original id REQ-1), there with other words", "SW-SRS-BRK-050")]
    again = rs.restructure(res["text"], ENTRY, weak=True)                              # converting the converted text finds nothing new
    assert again["statements"] == [] and sorted(again["already"]) == ["SW-SRS-BRK-010", "SW-SRS-BRK-050"]


def test_what_may_be_two_requirements_is_kept_apart_and_flagged():
    # a refinement is its own requirement
    kept, dropped = found("## 3 Requirements\n\n- The software shall hold the brake.\n- The software shall hold the brake within 200 ms.\n")
    assert len(kept) == 2 and not dropped
    # two ids, one wording
    sts = rs.find(HEAD + f"## 3 Requirements\n\nREQ-1: {HOLD}\n\nREQ-9: {HOLD}\n")
    assert [st.own_id for st in sts] == ["REQ-1", "REQ-9"]
    assert sts[0].flags == ["same wording as REQ-9 (line 9): one requirement or two?"] and "same wording as REQ-1" in sts[1].flags[0]
    # one id, two wordings
    sts = rs.find(HEAD + f"## 3 Requirements\n\nREQ-1: {HOLD}\n\nREQ-1: The software shall log every fault.\n")
    assert len(sts) == 2 and all("uses REQ-1 for two different statements" in st.flags[0] for st in sts)
    # row numbers start again in each table: not a clash
    table = "| No | Requirement |\n|---|---|\n| 1 | {} |\n"
    sts = rs.find(HEAD + "## 3 Requirements\n\n" + table.format(HOLD) + "\n## 4 More requirements\n\n" + table.format("The software shall log every fault."))
    assert [(st.own_id, st.flags) for st in sts] == [("1", []), ("1", [])]
    # the same words listed as a requirement in two sections: the front axle's and the rear axle's
    sts = rs.find(HEAD + "## 3 Requirements\n\n### Front axle requirements\n\n- The controller shall limit the torque.\n- The controller shall report a fault.\n\n"
                  "### Rear axle requirements\n\n- The controller shall limit the torque.\n- The controller shall report its state.\n")
    assert len(sts) == 4 and sum("one requirement or two?" in " ".join(st.flags) for st in sts) == 2
    # ... but twice in one list is once
    kept, dropped = found("## 3 Requirements\n\n- The controller shall limit the torque.\n- The controller shall report a fault.\n- The controller shall limit the torque.\n")
    assert len(kept) == 2 and len(dropped) == 1


def test_ten_thousand_statements_half_of_them_repeats_are_settled_quickly():
    body = "".join(f"REQ-{n}: The software shall do thing number {n} within {n} ms.\n\n" for n in range(5000))
    matrix = "| ID | Requirement |\n|---|---|\n" + "".join(f"| REQ-{n} | The software shall do thing number {n} within {n} ms. |\n" for n in range(5000))
    t = time.time()
    kept, dropped = rs.find_all(HEAD + "## 3 Requirements\n\n" + body + "## 9 Matrix\n\n" + matrix)
    assert (len(kept), len(dropped)) == (5000, 5000) and time.time() - t < 20
