"""`baseline edit` and `ontology edit`: the same changes as the commands, made by answering questions.

A session is driven here by a list of answers. Every question must be answered and every answer
used, so a question added, dropped or reordered fails a test. The files are copies in a temp folder."""

import argparse
import shutil
from dataclasses import replace

import pytest
import yaml

from crew import baseline_admin, interactive, ontology_admin
from esamkit import baseline_edit as be
from esamkit.config import settings
from esamkit.ontology import load_ontology


@pytest.fixture
def s(tmp_path):
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    shutil.copy2(settings.ontology_yaml, tmp_path / "ontology.yaml")
    return replace(settings, baseline_yaml=tmp_path / "baseline.yaml", ontology_yaml=tmp_path / "ontology.yaml")


def session(kind, s, answers):
    """Run a session on `answers`; returns everything it printed, the questions included."""
    left, seen = list(answers), []

    def ask(prompt):
        assert left, f"asked with no answer left: {prompt!r}\n" + "\n".join(seen[-12:])
        seen.append(prompt + left[0])
        return left.pop(0)

    console = interactive.Console(ask=ask, out=lambda text="": seen.append(str(text)), color=False)
    assert getattr(interactive, kind)(s, console) == 0
    assert not left, f"answers not used: {left}"
    return "\n".join(seen)


def ids(s):
    return [n["id"] for n in be.nodes(yaml.safe_load(s.baseline_yaml.read_text()))]


def node(s, eid):
    return next(n["node"] for n in be.nodes(yaml.safe_load(s.baseline_yaml.read_text())) if n["id"] == eid)


# ── the baseline ─────────────────────────────────────────────────────────────

def test_a_system_and_a_subsystem_are_added_by_answering_questions(s, capsys):
    session("baseline", s, [
        "1", "4", "Fire Control", "", "", "y",                                   # a system: no extras, id from the name
        "1", "5", "SYS-FC", "Fire Control Computer (FCC)", "1 3",                # a subsystem, with aliases and an OS class
        "y", "fire computer, turret brain", "1", "", "y",
        "q"])
    out = capsys.readouterr().out                                                # the commands' own output: preview, then written
    assert "Would add System SYS-FC (Fire Control), WBS 1.1.1.9, in VAR-001" in out and "Added System SYS-FC" in out
    assert "Documents the ontology's rules require of SYS-FC:\n  SSDD  MISSING" in out
    assert "Documents the ontology's rules require of SUB-FCC:\n  SRS   MISSING" in out
    assert node(s, "SYS-FC")["wbs_code"] == "1.1.1.9"
    assert {k: v for k, v in node(s, "SUB-FCC").items()} == {
        "id": "SUB-FCC", "name": "Fire Control Computer (FCC)", "safety_critical": True,
        "aliases": ["fire computer", "turret brain"], "os_class": "rtos"}
    assert len(be.history(s.baseline_yaml)) == 2                                 # both can be undone, like the commands' changes


def test_the_session_says_what_it_did_and_how_to_repeat_it(s, capsys):
    said = session("baseline", s, ["1", "4", "Fire Control", "", "", "y", "q"])
    assert "It goes in VAR-001 (Lead Variant (Utility)), the only Variant there is." in said
    assert "The same from the command line: python -m crew.main baseline add system 'Fire Control' --in VAR-001" in said
    assert "1 change(s) written this session. Each can be taken back: python -m crew.main baseline undo" in said
    assert "Nothing was written (--dry-run)" in capsys.readouterr().out          # the preview came before the question


def test_nothing_is_written_without_a_yes(s):
    before = s.baseline_yaml.read_bytes()
    said = session("baseline", s, [
        "1", "4", "Fire Control", "", "", "n",                                   # previewed, then declined
        "1", "4", "Armament", "x",                                               # left half way
        "1", "x",
        "3", "SYS-SUSP",                                                         # refused: it has subsystems; no question follows
        "q"])
    assert s.baseline_yaml.read_bytes() == before
    assert "Left as it was." in said and said.count("Back to the menu; nothing was written.") == 2
    assert "Nothing was written. Start the action again with other answers." in said
    assert "0 change(s) written this session." in said


def test_an_entry_is_changed_undone_and_removed(s, capsys):
    session("baseline", s, ["1", "5", "SYS-PWR", "Winch Controller (WC)", "", "n", "", "y", "q"])
    start = s.baseline_yaml.read_bytes()
    session("baseline", s, ["2", "SUB-WC", "1", "Winch Control Unit", "6", "30", "5", "2", "13", "y", "q"])
    assert {k: node(s, "SUB-WC")[k] for k in ("name", "j1939_source_address", "os_class")} == {
        "name": "Winch Control Unit", "j1939_source_address": 30, "os_class": "gpos"}
    assert "Would change Subsystem SUB-WC" in capsys.readouterr().out

    said = session("baseline", s, ["6", "y", "q"])                              # undo
    assert s.baseline_yaml.read_bytes() == start and "Take this change back?" in said

    session("baseline", s, ["2", "SUB-WC", "13", "q"])                          # looked, changed nothing
    assert s.baseline_yaml.read_bytes() == start
    session("baseline", s, ["3", "SUB-WC", "y", "q"])                           # remove
    assert "SUB-WC" not in ids(s)
    assert s.baseline_yaml.read_text() == settings.baseline_yaml.read_text()


def test_a_wrong_answer_is_asked_again_and_the_end_of_input_ends_the_session(s):
    said = session("baseline", s, ["0", "seven", "", "5", "4", "sub-dcl", "q"])  # then the tree, then one entry by its id
    assert said.count("Give a number from 1 to 9") == 3

    def eof(prompt):
        raise EOFError
    out = []
    assert interactive.baseline(s, interactive.Console(ask=eof, out=lambda t="": out.append(t), color=False)) == 0
    assert "0 change(s) written this session." in out[-1]


# ── the ontology ─────────────────────────────────────────────────────────────

def test_a_rule_and_a_value_set_are_added_then_taken_back(s, capsys):
    start = s.ontology_yaml.read_text()
    n = len(load_ontology(s.ontology_yaml).rules["required_documents"])
    said = session("ontology", s, [
        "6", "", "supplier_tier", "tier1", "Delivers to the prime", "y",         # a value in a new value set
        "2", "2", "3", "1", "Safety-critical systems plan their tests.", "y",    # a rule about systems
        "q"])
    onto = load_ontology(s.ontology_yaml)
    assert onto.value_sets["supplier_tier"] == {"tier1": "Delivers to the prime"}
    assert onto.rules["required_documents"][-1] == {
        "applies_to": ["System"], "when": ["safety_critical"], "require": ["ssdd"], "why": "Safety-critical systems plan their tests."}
    assert ("The same from the command line: python -m crew.main ontology add rule --applies-to System --when safety_critical "
            "--require ssdd --why 'Safety-critical systems plan their tests.'") in said
    assert f"Would change: rule {n + 1} added: a system when safety_critical: require ssdd" in capsys.readouterr().out

    session("ontology", s, ["8", "1", str(n + 1), "y", "q"])                     # remove the rule by picking it
    assert len(load_ontology(s.ontology_yaml).rules["required_documents"]) == n
    session("ontology", s, ["9", "y", "9", "y", "9", "y", "q"])                  # undo all three
    assert s.ontology_yaml.read_text() == start


def test_what_the_ontology_command_refuses_is_refused_here_too(s, capsys):
    before = s.ontology_yaml.read_bytes()
    said = session("ontology", s, ["2", "2", "", "1", "Again.", "q"])           # every system: require ssdd is rule 5
    assert s.ontology_yaml.read_bytes() == before
    assert "already says that" in capsys.readouterr().out and "Nothing was written. Start the action again" in said


def test_an_attribute_and_words_through_the_menus(s, capsys):
    said = session("ontology", s, [
        "4", "Subsystem", "supplier", "1", "", "Who builds it", "n", "y",        # text, no pattern, not required
        "5", "Subsystem", "supplier", "", "", "", "", "", "y",                   # make it required: refused, entries lack it
        "7", "1", "software", "bootloader, kernel", "y",
        "q"])
    onto = load_ontology(s.ontology_yaml)
    assert "the baseline would no longer pass the ontology check" in capsys.readouterr().out
    assert said.count("Nothing was written. Start the action again") == 1
    assert onto.classes["Subsystem"]["attributes"]["supplier"] == {"type": "text", "description": "Who builds it"}
    assert onto.requirement_classification()["subjects"]["software"][-2:] == ["bootloader", "kernel"]


# ── reached from the commands ────────────────────────────────────────────────

@pytest.mark.parametrize("admin", [baseline_admin, ontology_admin])
def test_edit_is_an_action_of_both_commands(admin, s, monkeypatch, capsys):
    ap = argparse.ArgumentParser()
    admin.add_arguments(ap)
    args = ap.parse_args(["edit"])
    args.env = None
    monkeypatch.setattr("builtins.input", lambda prompt="": "q")
    assert admin.run(args, s=s) == 0
    assert "what would you like to do?" in capsys.readouterr().out
