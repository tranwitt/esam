"""
Change the vehicle baseline or the ontology by answering questions, instead of typing options.

    python -m crew.main baseline edit
    python -m crew.main ontology edit

A menu, then one question at a time: pick from numbered lists (the choices come from the
baseline and the ontology, so only what is allowed is offered), see exactly the lines that
would be written, and confirm. Nothing is written before you say yes, and "Undo" takes the
last change back.

Every change goes through the same commands as `baseline add | set | remove | undo` and
`ontology add | set | remove | undo` (crew/baseline_admin.py, crew/ontology_admin.py): the
same checks, the same file, the same undo history. After each change the equivalent command
is printed, so a session can be repeated or scripted.

At any question: Enter skips an optional answer, x leaves the action and goes back to the
menu, Ctrl-D (or q at the menu) ends the session. No agent, no model, no extra packages.
"""

import argparse
import os
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from esamkit import baseline_edit as be  # noqa: E402
from esamkit import ontology_edit as oe  # noqa: E402
from esamkit.ontology import load_ontology  # noqa: E402


class Cancelled(Exception):
    """The SE typed x: leave the action, write nothing, back to the menu."""


class Console:
    """Questions and answers. `ask` and `out` are replaceable so a session can be tested."""

    def __init__(self, ask=None, out=None, color: bool | None = None):
        self.ask_line = ask or input
        self.out = out or print
        self.color = (out is None and sys.stdout.isatty() and not os.environ.get("NO_COLOR")) if color is None else color

    def paint(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def say(self, text: str = "") -> None:
        self.out(text)

    def title(self, text: str) -> None:
        self.out("\n" + self.paint(f"── {text} " + "─" * max(3, 72 - len(text)), "1;36"))

    def note(self, text: str) -> None:
        self.out(self.paint(text, "2"))

    def _line(self, prompt: str) -> str:
        answer = self.ask_line(self.paint(prompt, "1") + " ").strip()
        if answer.lower() == "x":
            raise Cancelled
        return answer

    def text(self, prompt: str, required: bool = False, hint: str = "") -> str | None:
        """One line of text. Optional: Enter gives None."""
        while True:
            skip = "" if required or hint.startswith("Enter") else " [Enter to skip]"
            answer = self._line(f"{prompt}{' (' + hint + ')' if hint else ''}{skip}:")
            if answer or not required:
                return answer or None
            self.say("  This one is needed (x to go back to the menu).")

    def words(self, prompt: str, required: bool = False) -> list[str]:
        """Several values on one line, separated by commas."""
        answer = self.text(prompt, required, "separate with commas")
        return [w.strip() for w in (answer or "").split(",") if w.strip()]

    def yes_no(self, prompt: str, default: bool | None = None, optional: bool = False) -> bool | None:
        tail = " [Enter to skip]" if optional else {True: " [Y/n]", False: " [y/N]", None: " [y/n]"}[default]
        while True:
            answer = self._line(f"{prompt}{tail}:").lower()
            if answer in ("y", "yes"):
                return True
            if answer in ("n", "no"):
                return False
            if not answer and optional:
                return None
            if not answer and default is not None:
                return default
            self.say("  Answer y or n.")

    def choose(self, prompt: str, options: list[tuple], optional: bool = False, typed: bool = False):
        """Pick one of `options` [(value, label)] by its number, or by typing its value.
        `typed`: an answer that is no option is returned as it is (an id not in the list)."""
        width = len(str(len(options)))
        for n, (_, label) in enumerate(options, 1):
            self.out(f"  {self.paint(str(n).rjust(width), '1;33')}  {label}")
        by_text = {str(v).lower(): v for v, _ in options}
        while True:
            answer = self._line(f"{prompt}{' [Enter to skip]' if optional else ''}:")
            if not answer:
                if optional:
                    return None
            elif answer.isdigit() and 1 <= int(answer) <= len(options):
                return options[int(answer) - 1][0]
            elif answer.lower() in by_text:
                return by_text[answer.lower()]
            elif typed:
                return answer
            self.say(f"  Give a number from 1 to {len(options)}" + (", or the id" if typed else "") + " (x to go back).")

    def choose_many(self, prompt: str, options: list[tuple], required: bool = True) -> list:
        """Several of `options` by their numbers: "1 3" or "1,3"."""
        for n, (_, label) in enumerate(options, 1):
            self.out(f"  {self.paint(str(n), '1;33')}  {label}")
        while True:
            answer = self._line(f"{prompt} (numbers, e.g. 1 3){'' if required else ' [Enter for none]'}:")
            picks = answer.replace(",", " ").split()
            if not picks and not required:
                return []
            by_text = {str(v).lower(): v for v, _ in options}
            if picks and all((p.isdigit() and 1 <= int(p) <= len(options)) or p.lower() in by_text for p in picks):
                return list(dict.fromkeys(by_text[p.lower()] if p.lower() in by_text else options[int(p) - 1][0] for p in picks))
            self.say(f"  Give one or more numbers from 1 to {len(options)} (x to go back).")


class _Session:
    """The menu loop, and running a change: preview, confirm, write."""

    name = ""                 # "baseline" | "ontology": the command the changes go through
    admin = None              # the module with add_arguments() and run()

    def __init__(self, s, console: Console | None = None, graph=None):
        self.s, self.c, self.graph = s, console or Console(), graph
        self.changes = 0

    def run_command(self, argv: list[str]) -> int:
        ap = argparse.ArgumentParser(prog=f"{self.name}", exit_on_error=False)
        self.admin.add_arguments(ap)
        args = ap.parse_args(argv)
        args.env = None
        kw = {"graph": self.graph} if self.name == "baseline" else {}
        return self.admin.run(args, s=self.s, **kw)

    def change(self, argv: list[str], question: str = "Write this to the file?") -> bool:
        """Show what `argv` would do, ask, then do it. True when the file was changed."""
        self.c.title("What would change")
        if self.run_command(argv + ["--dry-run"]) != 0:
            self.c.say(self.c.paint("Nothing was written. Start the action again with other answers.", "1;31"))
            return False
        if not self.c.yes_no("\n" + question, default=False):
            self.c.say("Left as it was.")
            return False
        self.c.title("Written")
        if self.run_command(argv) != 0:
            return False
        self.changes += 1
        self.c.note(f"The same from the command line: python -m crew.main {self.name} {shlex.join(argv)}")
        return True

    def undo(self) -> None:
        self.change(["undo"], "Take this change back?")

    def menu(self) -> list[tuple]:
        raise NotImplementedError

    def header(self) -> None:
        raise NotImplementedError

    def loop(self) -> int:
        self.header()
        while True:
            self.c.title(f"{self.name.capitalize()}: what would you like to do?")
            items = self.menu()
            try:
                pick = self.c.choose("Your choice (q to finish)",
                                     [(f"#{i}", label) for i, (label, _) in enumerate(items)] + [("q", "Finish")])
                if pick == "q":
                    break
                items[int(pick[1:])][1]()
            except Cancelled:
                self.c.say("Back to the menu; nothing was written.")
            except EOFError:
                self.c.say("")
                break
        self.c.say(f"\n{self.changes} change(s) written this session."
                   + (f" Each can be taken back: python -m crew.main {self.name} undo" if self.changes else ""))
        return 0


# ── The vehicle baseline ─────────────────────────────────────────────────────

_KIND_HELP = {"vehicle": "a ground vehicle system of its own (comes with a family and a lead variant)",
              "family": "a family of vehicles, in a vehicle", "variant": "a variant, in a family",
              "system": "a system (Fire Control, Vehicle Electronics ...), in a variant",
              "subsystem": "a subsystem (an ECU, a controller, a bus), in a system",
              "function": "something a subsystem does, in a subsystem"}
_FLAG = {"safety_critical": "--safety-critical", "os_class": "--os", "safety_classification": "--safety-classification",
         "j1939_source_address": "--j1939-address", "description": "--description", "role": "--role",
         "universality": "--universality"}


class BaselineSession(_Session):
    name = "baseline"

    def __init__(self, s, console=None, graph=None):
        from crew import baseline_admin
        self.admin = baseline_admin
        super().__init__(s, console, graph)

    # what is in the files now (read again each time: the session changes them)
    @property
    def onto(self):
        return load_ontology(self.s.ontology_yaml)

    def data(self) -> dict:
        return yaml.safe_load(Path(self.s.baseline_yaml).read_text())

    def header(self) -> None:
        self.c.title(f"Vehicle baseline: {self.s.baseline_yaml}")
        self.show_tree()
        self.c.note("Pick by number. Enter skips an optional answer, x goes back to the menu. "
                    "Nothing is written until you confirm.")

    def menu(self):
        return [("Add a vehicle, family, variant, system, subsystem or function", self.add),
                ("Change an entry: its name, attributes, id, or where it sits", self.edit),
                ("Remove an entry", self.remove),
                ("Look at one entry: what it has, and which documents it needs", self.look),
                ("Show the tree", self.show_tree),
                ("Undo the last change", self.undo),
                ("History: the changes that can be undone", lambda: self.run_command(["history"])),
                ("Check the baseline against the ontology", lambda: self.run_command(["check"]))]

    def show_tree(self) -> None:
        self.c.say("\n".join(be.tree(self.data())))

    def pick_entry(self, prompt: str, classes: list[str] | None = None, documents: bool = False) -> str:
        data = self.data()
        options = [(n["id"], f"{'  ' * n['depth']}{n['id']:<14} {n['name']}" + (f"  (WBS {n['wbs_code']})" if n["wbs_code"] else ""))
                   for n in be.nodes(data) if not classes or n["class"] in classes]
        if documents:
            options += [(a["id"], f"{a['id']:<14} {a.get('name', '')}  (document on {a.get('attached_to')})")
                        for a in data.get("artifacts") or []]
        if not options:
            raise Cancelled
        return self.c.choose(prompt, options, typed=True)

    def ask_attribute(self, key: str, spec: dict, current=None):
        """One attribute, asked the way its type calls for. None: skipped."""
        about = f"{key.replace('_', ' ')}" + (f": {spec['description']}" if spec.get("description") else "")
        if current is not None:
            about += f" (now: {', '.join(current) if isinstance(current, list) else current})"
        required, kind = bool(spec.get("required")) and current is None, spec.get("type")
        if kind == "boolean":
            answer = self.c.yes_no(about, optional=not required)
            return None if answer is None else ("yes" if answer else "no")
        if kind == "enum":
            self.c.say(about + ":")
            values = self.onto.value_sets.get(spec.get("values"), {})
            return self.c.choose("Which", [(v, f"{v:<18} {meaning}") for v, meaning in values.items()], optional=not required)
        if kind == "text_list":
            return self.c.words(about, required) or None
        hint = " ".join(filter(None, [f"a whole number {spec.get('min', '')}..{spec.get('max', '')}" if kind == "integer" else "",
                                      f"form {spec['pattern']}" if spec.get("pattern") else ""]))
        return self.c.text(about, required, hint)

    @staticmethod
    def attribute_args(key: str, value) -> list[str]:
        if key == "aliases":
            return [x for v in value for x in ("--alias", v)]
        if key in _FLAG:
            return [_FLAG[key], str(value)]
        return ["--set", f"{key}={value}"]

    def add(self) -> None:
        self.c.title("Add")
        kind = self.c.choose("What to add", [(k, f"{k:<10} {_KIND_HELP[k]}") for k in be.KINDS])
        cname, argv = be.KINDS[kind], ["add", kind]
        parent = None
        if cname in be.PARENT:
            above = be.PARENT[cname][0]
            found = [n for n in be.nodes(self.data()) if n["class"] == above]
            if not found:
                self.c.say(f"There is no {above} to put a {kind} in yet: add that first.")
                return
            if len(found) == 1:
                parent = found[0]["id"]
                self.c.say(f"It goes in {parent} ({found[0]['name']}), the only {above} there is.")
            else:
                self.c.say(f"Which {above} does it go in?")
                parent = self.pick_entry("In", [above])
        name = self.c.text(f"Name of the {kind}", required=True,
                           hint="a short form in brackets becomes its id: \"Turret Drive Controller (TDC)\"" if kind == "subsystem" else "")
        argv.append(name)
        if parent:
            argv += ["--in", parent]
        if kind == "vehicle":
            for flag, what in (("--family-name", "Name of its first family"), ("--variant-name", "Name of its lead variant")):
                if answer := self.c.text(what, hint="Enter: named after the vehicle"):
                    argv += [flag, answer]
        # what the ontology requires of it is asked; the rest is offered as one list to pick from
        specs = {k: v for k, v in (self.onto.classes[cname].get("attributes") or {}).items()
                 if k != "wbs_code" and k not in be._NOT_SETTABLE}
        optional = [k for k, v in specs.items() if not v.get("required")]
        wanted = [k for k in specs if k not in optional]
        if optional:
            self.c.say(f"A {kind} can also have:")
            wanted += self.c.choose_many("Set which of these", [
                (k, f"{k.replace('_', ' '):<24} {specs[k].get('description', '')}") for k in optional], required=False)
        for key in wanted:
            value = self.ask_attribute(key, dict(specs[key], required=True))
            if value is not None:
                argv += self.attribute_args(key, value)
        if answer := self.c.text("Id", hint="Enter: made from the name"):
            argv += ["--id", answer]
        self.change(argv)

    def edit(self) -> None:
        self.c.title("Change an entry")
        eid = self.pick_entry("Which entry (number or id)", documents=True)
        if self.run_command(["show", eid]) != 0:
            return
        node = next((n for n in be.nodes(self.data()) if n["id"] == eid), None)
        argv, pending = ["set", eid], []
        while True:
            options = [("name", "Its name")]
            if node:
                specs = {k: v for k, v in (self.onto.classes[node["class"]].get("attributes") or {}).items()
                         if k != "wbs_code" and k not in be._NOT_SETTABLE}
                options += [(("attr", k), f"{k.replace('_', ' ')}"
                             + (f"  (now: {node['node'][k]})" if k in node["node"] else "  (not set)")) for k in specs]
                if any(k in node["node"] for k in specs):
                    options.append(("unset", "Take an attribute off"))
                if node["class"] in be.PARENT:
                    options.append(("parent", f"Move it to another {be.PARENT[node['class']][0]}"))
                options += [("id", "Its id (references to it follow)")]
                if node["wbs_code"] and node["class"] != "Vehicle":
                    options.append(("wbs", f"Its WBS code (now {node['wbs_code']})"))
            else:
                options += [("parent", "What it is attached to"), ("part", "Which part of a multi-part document it is")]
            options.append(("done", "Done: show what would change" if pending else "Nothing after all"))
            self.c.say("\nWhat to change" + (f" (so far: {', '.join(pending)})" if pending else "") + "?")
            pick = self.c.choose("Change", options)
            if pick == "done":
                break
            if pick == "name":
                argv += ["--name", self.c.text("New name", required=True)]
            elif pick == "id":
                argv += ["--id", self.c.text("New id", required=True)]
            elif pick == "wbs":
                argv += ["--wbs", self.c.text("New WBS code", required=True, hint="the whole code, or just its last number")]
            elif pick == "part":
                argv += ["--part", self.c.text("Part", required=True, hint='e.g. "2 of 3"')]
            elif pick == "parent":
                argv += ["--in", self.pick_entry("Into", [be.PARENT[node["class"]][0]] if node else None)]
            elif pick == "unset":
                key = self.c.choose("Which attribute", [(k, k) for k in specs if k in node["node"]])
                argv += ["--unset", key]
            else:
                key = pick[1]
                value = self.ask_attribute(key, dict(specs[key], required=True), node["node"].get(key))
                if value is None:                         # Enter: keep what it has
                    continue
                argv += self.attribute_args(key, value)
            pending.append(pick if isinstance(pick, str) else pick[1])
        if pending:
            self.change(argv)

    def remove(self) -> None:
        self.c.title("Remove an entry")
        self.c.note("Only an entry with nothing under it and nothing attached to it can be removed.")
        self.change(["remove", self.pick_entry("Which entry (number or id)")], "Remove it from the file?")

    def look(self) -> None:
        self.run_command(["show", self.pick_entry("Which entry (number or id)", documents=True)])


# ── The ontology ─────────────────────────────────────────────────────────────

class OntologySession(_Session):
    name = "ontology"

    def __init__(self, s, console=None, graph=None):
        from crew import ontology_admin
        self.admin = ontology_admin
        super().__init__(s, console, graph)

    @property
    def onto(self):
        return load_ontology(self.s.ontology_yaml)

    def header(self) -> None:
        o = self.onto
        self.c.title(f"Ontology v{o.data.get('metadata', {}).get('version', '?')}: {self.s.ontology_yaml}")
        self.c.say(f"{len(o.value_sets)} value sets, {len(o.classes)} classes, {len(o.document_types)} document types, "
                   f"{len(o.rules.get('required_documents', []))} required-document rules.")
        self.c.note("Pick by number. Enter skips an optional answer, x goes back to the menu. "
                    "Nothing is written until you confirm; a change the baseline would fail is refused.")

    def menu(self):
        return [("Show the ontology, or one part of it", self.show),
                ("Add a required-documents rule", self.add_rule),
                ("Add a document type", self.add_document_type),
                ("Add an attribute to a class", self.add_attribute),
                ("Change an attribute: type, limits, whether it is required", self.set_attribute),
                ("Add a value to a value set", self.add_value),
                ("Add words: what marks a requirement as system or software, or points to a document type", self.add_words),
                ("Remove something: a rule, value, attribute, document type or word", self.remove),
                ("Undo the last change", self.undo),
                ("History: the changes that can be undone", lambda: self.run_command(["history"])),
                ("Check the ontology, and the baseline against it", lambda: self.run_command(["check"]))]

    # pick lists built from what the ontology holds now
    def pick_class(self, prompt: str = "Which class") -> str:
        return self.c.choose(prompt, [(c, c) for c in self.onto.classes])

    def pick_value_set(self, prompt: str = "Which value set", optional: bool = False):
        return self.c.choose(prompt, [(k, f"{k:<26} {', '.join(map(str, v))}") for k, v in self.onto.value_sets.items()],
                             optional=optional)

    def pick_document_type(self, prompt: str = "Which document type") -> str:
        return self.c.choose(prompt, [(k, f"{k.upper():<6} {t.get('name', '')}") for k, t in self.onto.document_types.items()])

    def pick_attribute(self, cls: str) -> str:
        specs = self.onto.classes[cls].get("attributes") or {}
        if not specs:
            self.c.say(f"{cls} has no attributes.")
            raise Cancelled
        return self.c.choose("Which attribute", [(k, f"{k:<26} {v.get('type', '')}" + ("  REQUIRED" if v.get("required") else ""))
                                                 for k, v in specs.items()])

    def show(self) -> None:
        part = self.c.choose("Show", [(None, "all of it"), ("rules", "the required-document rules"),
                                      ("documents", "the document types"), ("values", "the value sets"),
                                      ("classes", "the classes and their attributes"), ("words", "the word lists")])
        self.run_command(["show"] + ([part] if part else []))

    def add_rule(self) -> None:
        self.c.title("Add a required-documents rule")
        owners = self.onto.relationships.get("HAS_ARTIFACT", {}).get("from", ["Subsystem"])
        self.c.say("What is the rule about?")
        cls = self.c.choose("About", [(c, {"Subsystem": "a subsystem, when it is …", "System": "every system (or those where …)",
                                           "Vehicle": "every vehicle (or those where …)"}.get(c, c)) for c in owners])
        self.c.say("When must it hold?" + ("" if cls == "Subsystem" else " (for a system or vehicle: when it holds for a subsystem under it)"))
        meaning = {"software": "it is software (has an operating-system class)", "has_interfaces": "it has an interface",
                   "safety_critical": "it is safety-critical"}
        when = self.c.choose_many("When", [(k, f"{k:<16} {meaning.get(k, '')}") for k in oe.CONDITIONS], required=cls == "Subsystem")
        fits = [(k, f"{k.upper():<6} {t.get('name', '')}") for k, t in self.onto.document_types.items()
                if cls in self.onto.attach_classes(k)]
        self.c.say(f"Which documents must it have? (the types that can be attached to a {cls})")
        require = self.c.choose_many("Require", fits)
        why = self.c.text("Why (one sentence, shown wherever the document is reported missing)", required=True)
        argv = ["add", "rule"] + (["--applies-to", cls] if cls != "Subsystem" else []) + (["--when", *when] if when else []) \
            + ["--require", *require, "--why", why]
        self.change(argv)

    def add_document_type(self) -> None:
        self.c.title("Add a document type")
        code = self.c.text("Its short code", required=True, hint="2 to 8 letters, e.g. sss")
        name = self.c.text("Its full name", required=True)
        argv = ["add", "document-type", code, name]
        if standard := self.c.text("The standard the name comes from"):
            argv += ["--standard", standard]
        owners = self.onto.relationships.get("HAS_ARTIFACT", {}).get("from", ["Subsystem"])
        self.c.say("What may it be attached to?")
        if attach := self.c.choose_many("Attached to", [(c, c) for c in owners], required=False):
            argv += ["--attaches-to", *attach]
        else:
            self.c.say("  Subsystem, then.")
        if answers := self.c.words("Words in a question that mean this document would answer it"):
            argv += ["--answers", *answers]
        if synonyms := self.c.words("Other names people use for it"):
            argv += ["--synonyms", *synonyms]
        self.change(argv)

    def attribute_details(self, adding: bool) -> list[str]:
        argv = []
        kinds = [("text", "text"), ("integer", "a whole number"), ("boolean", "yes or no"),
                 ("enum", "one value from a value set"), ("text_list", "a list of text values")]
        kind = self.c.choose("Its type" if adding else "A new type", kinds, optional=True)
        if adding and kind is None:
            self.c.say("  text, then.")
        if kind:
            argv += ["--type", kind]
        if kind == "enum" or (kind == "text_list" and self.c.yes_no("Must its values come from a value set?", default=False)):
            argv += ["--values", self.pick_value_set()]
        if kind == "integer" or (not adding and kind is None):
            for flag, what in (("--min", "Lowest value allowed"), ("--max", "Highest value allowed")):
                if answer := self.c.text(what):
                    argv += [flag, answer]
        if kind in ("text", None) and (pattern := self.c.text("A pattern the value must match", hint="a regular expression")):
            argv += ["--pattern", pattern]
        if description := self.c.text("One sentence on what it is for"):
            argv += ["--description", description]
        required = self.c.yes_no("Must every entry of the class have it?", default=False if adding else None, optional=not adding)
        if adding and required:
            argv.append("--required")
        elif not adding and required is not None:
            argv += ["--required", "yes" if required else "no"]
        return argv

    def add_attribute(self) -> None:
        self.c.title("Add an attribute")
        cls = self.pick_class("Of which class")
        name = self.c.text("Name of the attribute", required=True, hint="lower case with _, e.g. supplier")
        self.change(["add", "attribute", cls, name] + self.attribute_details(adding=True))

    def set_attribute(self) -> None:
        self.c.title("Change an attribute")
        cls = self.pick_class("Of which class")
        name = self.pick_attribute(cls)
        self.run_command(["show", cls])
        self.c.note("Answer only what should change; Enter leaves the rest as it is.")
        details = self.attribute_details(adding=False)
        if details:
            self.change(["set", "attribute", cls, name] + details)
        else:
            self.c.say("Nothing to change.")

    def add_value(self) -> None:
        self.c.title("Add a value")
        self.c.say("To which value set? (Enter: start a new one)")
        value_set = self.pick_value_set("Value set", optional=True)
        argv = ["add", "value", value_set or self.c.text("Name of the new value set", required=True, hint="lower case with _"),
                self.c.text("The value", required=True), self.c.text("What it means", required=True)]
        self.change(argv + ([] if value_set else ["--new-set"]))

    def word_target(self) -> list[str]:
        kind = self.c.choose("Which words", [("word", "words that mark a requirement's subject as system or software"),
                                             ("answer", "words in a question that point to a document type"),
                                             ("synonym", "other names for a document type")])
        if kind == "word":
            subjects = self.onto.requirement_classification().get("subjects", {})
            return [kind, self.c.choose("For which level", [(k, f"{k:<10} {', '.join(v[:8])} …") for k, v in subjects.items()])]
        return [kind, self.pick_document_type()]

    def add_words(self) -> None:
        self.c.title("Add words")
        self.change(["add"] + self.word_target() + self.c.words("The words", required=True))

    def remove(self) -> None:
        self.c.title("Remove")
        kind = self.c.choose("Remove", [("rule", "a required-documents rule"), ("value", "a value from a value set"),
                                        ("attribute", "an attribute of a class"), ("document-type", "a document type"),
                                        ("words", "words from a word list")])
        if kind == "rule":
            rules = self.onto.rules.get("required_documents", [])
            number = self.c.choose("Which rule", [(i, f"{oe._rule_text(r)}  — {r.get('why', '')}") for i, r in enumerate(rules, 1)])
            argv = ["remove", "rule", str(number)]
        elif kind == "value":
            value_set = self.pick_value_set()
            argv = ["remove", "value", value_set,
                    str(self.c.choose("Which value", [(k, f"{str(k):<18} {v}") for k, v in self.onto.value_sets[value_set].items()]))]
        elif kind == "attribute":
            cls = self.pick_class("Of which class")
            argv = ["remove", "attribute", cls, self.pick_attribute(cls)]
        elif kind == "document-type":
            argv = ["remove", "document-type", self.pick_document_type()]
        else:
            target = self.word_target()
            o = self.onto
            have = (o.requirement_classification().get("subjects", {}).get(target[1], []) if target[0] == "word"
                    else o.document_types[target[1]].get("answers" if target[0] == "answer" else "synonyms", []))
            if not have:
                self.c.say("There are none to remove.")
                return
            argv = ["remove"] + target + self.c.choose_many("Which", [(w, w) for w in have])
        self.change(argv, "Remove it from the file?")


def baseline(s, console: Console | None = None, graph=None) -> int:
    return BaselineSession(s, console, graph).loop()


def ontology(s, console: Console | None = None) -> int:
    return OntologySession(s, console).loop()


