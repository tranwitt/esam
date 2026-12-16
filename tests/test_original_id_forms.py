"""The forms a document's own id for a requirement can take, and where it can stand
(esamkit.restructure._id_within, original_id_in, find)."""

import pytest

from esamkit import restructure as rs
from esamkit.traceability import read_requirements

HEAD = "# SRS-BRK-002 — Brake ECU software requirements\n\n## 3. Requirements\n\n"
S = "The controller shall hold the brake."


@pytest.mark.parametrize("statement, own", [
    (f"<REQ-87> {S}", "REQ-87"),                               # other brackets
    (f"[req-88] {S}", "req-88"),                               # lower case
    (f"[REQ 90] {S}", "REQ 90"),                               # a space for the dash
    (f"[12345] {S}", "12345"),                                 # a number in a tag at the start
    (f"[3.2.1-4] {S}", "3.2.1-4"),
    ("The controller shall hold the brake - REQ-83", "REQ-83"),   # bare, after a dash at the end
    (f"Requirement ID BRK-91: {S}", "BRK-91"),                 # a label without a colon
    (f"ID BRK-92 {S}", "BRK-92"),
    (f"REQ-81 {S}", "REQ-81"),                                 # bare at the start
    (f"[BRK-1234] {S}", "BRK-1234"),                           # a tag at the start, whatever its stem
])
def test_the_id_is_found_and_taken_off_the_words(statement, own):
    for strict in (False, True):                               # converting, and already in ESAM's form
        got, words, flags = rs._id_within(statement, strict=strict)
        assert (got, words.rstrip("."), flags) == (own, S.rstrip("."), [])


@pytest.mark.parametrize("statement, own, others", [
    (f"[REQ-96, REQ-97] {S}", "REQ-96", "REQ-97"),
    (f"[REQ-98/REQ-99] {S}", "REQ-98", "REQ-99"),
    (f"{S} [REQ-94] [REQ-95]", "REQ-94", "REQ-95"),
])
def test_of_several_ids_the_first_is_its_own_and_the_rest_are_noted(statement, own, others):
    got, words, flags = rs._id_within(statement)
    assert (got, words) == (own, S) and others in flags[0]
    assert [(st.own_id, st.text) for st in rs.find(HEAD + statement + "\n")] == [(own, S)]


@pytest.mark.parametrize("statement", [
    "The controller shall hold the brake as in [3].",          # a reference
    "The controller shall hold the brake (see REQ-85).",
    "The controller shall hold the brake as required by REQ-86.",
    "The controller shall comply with (ISO-26262).",
    "[SYS-SSDD-BRK-001] The controller shall hold the brake.",  # an id ESAM follows
    "Identifier X-1 of the frame shall be reserved.",          # the id is what the sentence is about
])
def test_what_is_not_its_own_id_is_left(statement):
    assert rs._id_within(statement) == ("", statement, [])
    assert rs.original_id_in(statement) == ("", [])


def test_a_thing_the_requirement_speaks_of_is_not_the_id_of_one_already_in_esams_form():
    assert rs.original_id_in("The controller shall report to the unit (ECU-1).") == ("", [])


def found(body: str) -> list[tuple]:
    return [(st.layout, st.own_id, st.text) for st in rs.find(HEAD + body)]


def test_the_id_in_the_heading_above_the_one_requirement():
    assert found(f"### REQ-202 Brake hold\n\n{S}\n") == [("heading", "REQ-202", S)]
    assert found(f"### [REQ-11] Brake hold\n\n{S}\n") == [("heading", "REQ-11", S)]
    assert found(f"### Requirement 12: Brake hold\n\n{S}\n") == [("heading", "Requirement 12", S)]
    for title in ("Phase2 Overview", "CAN-FD2 Bus", "ISO-26262 Compliance"):    # not ids
        assert found(f"### {title}\n\n{S}\n") == [("paragraph", "", S)]


def test_ids_that_stand_below_their_statements():
    other = "The controller shall release it."
    assert found(f"{S}\n\n[REQ-201]\n") == [("numbered", "REQ-201", S)]
    assert found(f"{S}\n\n[REQ-1]\n\n{other}\n\n[REQ-2]\n") == [("numbered", "REQ-1", S), ("numbered", "REQ-2", other)]
    # ... and ids that stand above theirs are not given to the paragraph before them
    intro = "Each function shall be stated below."
    assert found(f"{intro}\n\nREQ-1\n\n{S}\n\nREQ-2\n\n{other}\n") == [
        ("paragraph", "", intro), ("numbered", "REQ-1", S), ("numbered", "REQ-2", other)]


def test_one_id_for_a_paragraph_of_several_sentences_is_the_paragraphs():
    two = f"{S} It shall release it on request."
    for body in (f"{two} [REQ-204]\n", f"[REQ-204] {two}\n"):
        (st,) = rs.find(HEAD + body)
        assert (st.own_id, st.text) == ("REQ-204", two) and "2 requirement sentences" in st.flags[0]
    assert found(f"The brake matters. {S} [REQ-7]\n") == [("numbered", "REQ-7", S)]
    assert found(f"[REQ-8] Brake hold. {S}\n") == [("numbered", "REQ-8", f"Brake hold. {S}")]
    # each sentence with its own id stays its own requirement
    assert [x[1] for x in found("The controller shall hold the brake [REQ-9]. It shall release it [REQ-10].\n")] == ["REQ-9", "REQ-10"]


def test_a_requirement_already_in_esams_form_keeps_the_id_its_statement_carries():
    doc = HEAD + "\n".join(f"- **SW-SRS-BRK-00{n}** {text}\n  Verification: T" for n, text in enumerate([
        f"REQ-81 {S}", "The controller shall release the brake - REQ-83", "[BRK-1234] The controller shall log faults.",
        "<req 88> The controller shall beep.", "The controller shall report to the unit (ECU-1)."], 1)) + "\n"
    got = {v.props["id"][-1]: v.props.get("original_id") for v in read_requirements(doc, "SRS-BRK-002", "BRK", doc_type="srs").vertices}
    assert got == {"1": "REQ-81", "2": "REQ-83", "3": "BRK-1234", "4": "req 88", "5": None}


# ── What is not the requirement's id is left in its words ──

def drafted(body: str) -> list[tuple]:
    sts = rs.find(HEAD + body)
    rs.number(sts, "SRS-BRK-002", "srs")
    return [(st.own_id, st.text, st.attrs.get("Traces to", "")) for st in sts]


@pytest.mark.parametrize("statement", [
    "The controller shall report to the unit (ECU-1).", "The controller shall use AES-256 (FIPS-197).",
    "The controller shall respond within 50 ms [T-1].", "The controller shall drive the output (PWM-2).",
])
def test_a_tag_at_the_end_that_does_not_say_it_is_an_id_stays_in_the_words(statement):
    assert rs._id_within(statement) == ("", statement, [])
    assert drafted(statement + "\n") == [("", statement, "")]


def test_such_a_tag_is_the_id_when_the_document_uses_such_ids():
    a, b, c = "The gateway shall route frames", "The gateway shall drop bad frames", "The gateway shall count frames"
    unit = "It shall log to the unit (ECU-1)."
    # three statements tagged alike
    sts = rs.find(HEAD + f"{a} (GW-1).\n\n{b} (GW-2).\n\n{c} (GW-3).\n\n{unit}\n")
    assert [(st.own_id, st.text) for st in sts] == [("GW-1", a), ("GW-2", b), ("GW-3", c), ("", unit)]
    assert all("uses such ids" in st.flags[0] for st in sts[:3])
    # or the stem stands elsewhere where only an id can
    assert drafted(f"GW-1: {a}.\n\n{b} (GW-2).\n")[1][:2] == ("GW-2", b)
    # two units named once each are not ids, nor is one named again and again
    assert [x[0] for x in drafted("The controller shall report to the unit (ECU-1).\n\nIt shall wake the unit (ECU-2).\n")] == ["", ""]


def test_an_id_that_is_the_subject_of_the_sentence_is_not_its_id():
    assert drafted("ECU-1 shall hold the brake.\n") == [("", "ECU-1 shall hold the brake.", "")]
    assert drafted("REQ-5 shall be superseded by the next revision.\n")[0][0] == ""
    assert drafted("| Requirement |\n|---|\n| ECU-1 shall hold the brake. |\n") == [("", "ECU-1 shall hold the brake.", "")]
    assert drafted(f"BRK-7 {S}\n") == [("BRK-7", S, "")]           # set apart from the sentence: its id
    assert drafted("REQ-6: shall hold the brake when parked.\n")[0][0] == "REQ-6"


def test_another_documents_esam_id_is_not_the_original_id():
    (own, text, traces), = drafted(f"SYS-SSDD-BRK-010\n\n{S}\n")      # the level above: its parent
    assert (own, text, traces) == ("", S, "SYS-SSDD-BRK-010")
    sts = rs.find(HEAD + f"SW-SRS-ABS-031\n\n{S}\n")                   # the same level, another document
    rs.number(sts, "SRS-BRK-002", "srs")
    assert (sts[0].own_id, sts[0].attrs, sts[0].id) == ("", {}, "SW-SRS-BRK-010") and "another document's" in sts[0].flags[0]
