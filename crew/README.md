# ESAM crew (CrewAI)

Runs ESAM work without an interactive AI assistant session: an environment check, then pipelines of three agents
(Triage → Researcher/Author → SE Reviewer) that use **only** tested `esamkit` functions as tools.
Same 5-file structure as the RTOS crew (`aidev/crew/`): `main.py`, `crew.py`, `custom_tools.py`,
`config/agents.yaml`, `config/tasks.yaml`.

```bash
pip install -r requirements-crew.txt          # once; CrewAI 1.15.x (see the file for why not 1.10.1)
python -m esamkit.environment                 # step 0 probes only (no agent, no tokens)
python -m crew.main env                       # step 0 with the Environment Engineer agent
python -m esamkit.usage                       # tokens per model, calls per tool, last 7 days

python -m crew.main review path/to/STD-BRK-001.md   # Pipeline A: A1 + A2, then STOP for the SE
python -m crew.main review path/to/SRS-PWR-001.doc  # Word (.docx, .doc) works the same way
python -m crew.main review topology.png --set id=ICD-BRK-003 --set name="Brake bus topology" \
                           --set revision=A --set attached_to=SUB-BRK-ECU     # a picture diagram
python -m crew.main inbox                           # the same for every document in work/inbox/
python -m crew.main runs                            # runs and their state
python -m crew.main approve <run>                   # the SE's decision: A3 ingest + A4 verify
python -m crew.main reject <run> --note "why"
python -m crew.main undo <run>                      # reverse an ingest exactly
python -m crew.main ask "Which brake requirements have no test?"

python -m esamkit.standards                         # the standards library
python -m esamkit.standards show "MIL-STD-882E 4.4.2"
python -m crew.main author data/briefs/SRS-ENG-001.yaml   # Pipeline B → work/drafts/

python -m crew.main graph status                    # is the graph in step with the baseline?
python -m crew.main graph reload                    # rebuild the graph from the baseline and its documents
python -m crew.main graph reset --yes               # empty the graph

python -m crew.main baseline show                   # the vehicle tree: ids, names, WBS codes, documents
python -m crew.main baseline add system "Fire Control"      # add to the baseline without editing YAML

python -m crew.main ontology show                   # value sets, classes, document types, rules
python -m crew.main ontology add attribute Subsystem supplier      # change the ontology without editing YAML

python -m crew.main ingest status                   # is the search store in step with the baseline's documents?
python -m crew.main ingest reload                   # read, chunk, embed and store every listed document again
python -m crew.main ingest reload --with-graph      # ... and rebuild the graph afterwards

python -m crew.main tasks add review work/inbox/STD-BRK-001.md     # queue work in PostgreSQL
python -m crew.main tasks list
python -m crew.main worker [--once | --drain]                     # process the list
```

| Step | Status |
|---|---|
| 0. Environment: profiles, probes, capabilities, usage ledger, Environment Engineer | ✅ |
| 1. Pipeline A (ontology → document review → **stop for SE approval** → ingest → verify), interactive + inbox modes | ✅ |
| 2. Standards library (MIL-STD-882E) + Pipeline B (SRS authoring, verified, certification evidence pack) | ✅ |
| 3. Task list in the database + worker | ✅ |
| 4. Cockpit Tasks tab | ✅ |

## Step 0: environments

A profile in `config/environments/<name>.yaml` declares what a place offers; `ESAM_ENV=<name>` or `--env`
selects it. Shipped: `local` (this laptop), `pilot-il5` (gateway GPT-5.1 + Nemotron, VM-1 PostgreSQL,
air-gapped; template), `full-janusgraph` (template).

| Probe | Checks | Never does |
|---|---|---|
| host | CPU (warns without AVX2: the local-embedding SIGILL), cores, RAM, Python | |
| files | baseline, ontology, documents; baseline vs ontology | |
| database | connect, PostgreSQL + pgvector versions, latency; DSN shown masked | print the password |
| vector | chunks per collection; the collection's embedding model matches the profile's | load the model |
| graph | PostgreSQL CTE tables and counts; JanusGraph reachability (reported *not implemented in this build*) | |
| embeddings | local: model staged on disk, size, dimension. Endpoint: one real embedding call, dimension | load the local model; contact a public host from an air-gapped profile |
| llm.\<role\> | key variable set; endpoint lists the model; the same for each fallback (warns when only a fallback is usable) | spend tokens; contact a public host from an air-gapped profile |
| crewai | installed version; telemetry and memory off | |

**Capabilities**: each crew tool lists the services it needs (`TOOL_NEEDS` in `esamkit/environment.py`);
a tool is handed to agents only if all of them are OK. **Secrets**: profiles name environment variables,
never values. **Telemetry**: CrewAI/OpenTelemetry telemetry is switched off; crew memory is off (it needs
an embeddings API the pilot doesn't have).

**Usage ledger** (`esamkit/usage.py`): one row per LLM call (model, agent, tokens), tool call (duration,
success) and run, in PostgreSQL `esam_usage` or `work/usage/usage.jsonl` when there is no database. Cost is
shown only if a profile has `llm.pricing` with your own rates.

Run folders: `work/runs/<timestamp>_<name>/` (gitignored).

### Model endpoints: fallbacks and the Responses API

A role in the profile has one primary endpoint and, optionally, fallbacks:

```yaml
llm:
  roles:
    reasoning:
      model: gpt-5.1
      model_env: ESAM_REASONING_MODEL          # when this variable is set in .env it replaces the line above
      base_url_env: ESAM_REASONING_BASE_URL
      api_key_env: ESAM_REASONING_API_KEY
      api: chat                                # chat | responses | auto (chat, then responses on the same endpoint)
      api_env: ESAM_REASONING_API
      fallbacks_env: ESAM_REASONING_FALLBACK   # numbered variables in .env, see below
    coding:                                    # its own endpoint: nothing is shared with reasoning
      model: nemotron-4-15b
      model_env: ESAM_CODING_MODEL
      base_url_env: ESAM_CODING_BASE_URL
      api_key_env: ESAM_CODING_API_KEY
      api_env: ESAM_CODING_API
      fallbacks_env: ESAM_CODING_FALLBACK
```

**The environment file and the profiles.** Any profile key may have a sibling `<key>_env` naming a variable;
when that variable is set (in `esam/.env` or the environment) it is used, otherwise the value written in the
profile. The shipped profiles name exactly the variables in `.env.example`, so `.env` is the one place to set
URLs, models and keys, and `python -m crew.main env` shows what is in effect:

| Role | Variables | Notes |
|---|---|---|
| `reasoning` (all the crew's agents, lessons 05/06) | `ESAM_REASONING_BASE_URL`, `_API_KEY`, `_MODEL`, `_API`, `ESAM_REASONING_FALLBACK_<n>_BASE_URL` / `_API_KEY` / `_MODEL` / `_API` | `ESAM_CHAT_*` is the older name and is still read |
| `coding` (the model approved for writing code) | `ESAM_CODING_BASE_URL`, `_API_KEY`, `_MODEL`, `_API`, `ESAM_CODING_FALLBACK_<n>_…` | Separate from reasoning: no URL or key is shared. Off when it has no model. `crew.crew.coding_llm(profile)` returns its model; no agent of this crew writes code yet |
| `vision` (describes picture diagrams) | `ESAM_VISION_MODEL`, `_BASE_URL`, `_API_KEY`, `_API`, `ESAM_VISION_FALLBACK_<n>_…` | Off until `ESAM_VISION_MODEL` is set. What it leaves unset comes from reasoning |

A fallback states only what differs from the role's primary endpoint (`ESAM_REASONING_FALLBACK_1_API=responses`
is the same endpoint over the Responses API). `ESAM_GATEWAY_URL` / `ESAM_GATEWAY_KEY`, which used to serve both
roles, are still read for whichever of the two has no URL or key of its own. Also set from `.env`:
`ESAM_COLLECTION`, `ESAM_DIAGRAMS`, `ESAM_EMBED_MODEL`, `ESAM_EMBED_BASE_URL`, `ESAM_EMBED_API_KEY`,
`ESAM_EMBED_MODEL_DIR`, `ESAM_PG_DSN`, `ESAM_GREMLIN_URL`. A profile may still list `fallbacks:` itself.

With one route the crew uses a plain CrewAI `LLM` (`api: responses` selects CrewAI's Responses API support).
With several it uses `FailoverLLM` (`crew/llm.py`): a call that fails because the endpoint is unreachable, does
not offer that API or model (404/405), is overloaded (408/429/5xx) or rejects the key is made again on the next
route, and the failed route is skipped for `ESAM_LLM_FAILOVER_COOLDOWN` seconds (300). Errors that would repeat
anywhere (context too long, content filter) are raised unchanged. Which routes served a run is printed at the
end of it. A fallback whose URL or key variable is unset is left out and reported by `python -m crew.main env`.
With no fallback variable set a role has one route and nothing changes.

## The graph: status, reload, reset

The graph is derived: its structure comes from the baseline, its requirements and test cases from the SRS and
STD documents the baseline lists. `crew/graph_admin.py` rebuilds or empties it without an agent, a model or
the lessons folder (it replaces `lessons/04_graph/load_graph.py --reset` for day-to-day use).

| Command | Does |
|---|---|
| `graph status` | Counts by kind, and whether the graph holds exactly what the baseline and documents say; lists what is missing or extra. Exit code 1 when out of step |
| `graph reload` | Reads and checks everything first (the baseline loads, passes the ontology check, documents are readable), then empties the graph and loads it. A baseline with errors is refused and the graph is left as it was; `--force` loads one that only fails the ontology check |
| `graph reset --yes` | Empties the graph and leaves it empty until the next `reload` |

Use `reload` after editing the baseline by hand, after a `git checkout`, after restoring a database, or when
health check 5 says "reload the graph". None of the three touches the baseline, the documents or the search
store. All take `--env <profile>`; `python -m crew.graph_admin …` is the same without the crew's other
dependencies.

## The vehicle baseline: show, check, standard, add, set, remove, undo

`crew/baseline_admin.py` adds to `data/baseline/vehicle_decomposition.yaml` from simple inputs: a name, and
where it goes. No agent and no model; the work is in `esamkit/baseline_edit.py`.

```bash
python -m crew.main baseline show
python -m crew.main baseline standard
python -m crew.main baseline add system "Fire Control"
python -m crew.main baseline add subsystem "Turret Drive Controller (TDC)" --in SYS-FC --safety-critical yes --os rtos --alias "turret ECU"
python -m crew.main baseline add function "Turret slew control" --in SUB-TDC --description "Drives the turret to the commanded bearing."
python -m crew.main baseline add vehicle "SYNTH-MTV Medium Tactical Vehicle"
python -m crew.main baseline add variant "Ambulance" --in FAM-001
python -m crew.main baseline show SUB-TDC
python -m crew.main baseline set SUB-TDC --name "Turret Drive Unit" --set supplier=Acme
python -m crew.main baseline set SUB-TDC --in SYS-VETR
python -m crew.main baseline remove FN-TDC-TSC
python -m crew.main baseline undo
python -m crew.main baseline history
python -m crew.main baseline check
```

| You add | It goes in (`--in`) | Worked out when left out | Options |
|---|---|---|---|
| `vehicle` | nothing (the top) | id `V-002`, WBS `1.0`; its family `FAM-002` (`1.1`) and lead variant `VAR-002` (`1.1.1`) come with it | `--family-name`, `--variant-name`, `--bare` (the vehicle alone) |
| `family` | a vehicle | id `FAM-00n`; WBS `1.1` (Family of Vehicles), then `1.2` (Secondary Vehicle) | `--wbs` |
| `variant` | a family | id `VAR-00n`; WBS `1.1.1` and role `lead` for the first, `1.1.2`, `1.1.3` … and `derivative` after | `--role`, `--wbs` |
| `system` | a variant | id from the name (`SYS-FC`); the WBS number the standard gives that name, `universality: universal` | `--wbs`, `--universality` |
| `subsystem` | a system | id from the name (`SUB-TDC`; an acronym in brackets is used as it is) | `--safety-critical yes\|no` (**required**), `--alias` (repeatable), `--os`, `--safety-classification`, `--j1939-address` |
| `function` | a subsystem | id from the subsystem's code and the name (`FN-TDC-TSC`) | `--description`, `--safety-classification` |

For all of them: `--in` may be left out when only one entry could be meant (one variant, say), otherwise the
command lists the choices; `--id` gives the id yourself; `--set key=value` sets any other attribute the ontology
has for that kind of entry; `--dry-run` shows the lines and writes nothing; `--reload-graph` rebuilds the graph
afterwards.

- **What is added is told which documents it needs.** After a system, subsystem or vehicle is written, the
  command lists what the ontology's rules require of it and whether it is there: `SSDD  MISSING`, `has
  SSDD-SUSP-001`, or `covered by SSDD-LTV-001 (on V-001)` when what it is part of has one. Every system and
  every vehicle needs an SSDD; a subsystem needs what its attributes bring (software: SRS and SDD;
  safety-critical software: STD; an interface: ICD). `baseline show ID` says the same for any entry. The entry
  is not refused for lacking them: the health report (check 1, and the roll-up, where a system and the vehicle
  now count their own documents) and the Cockpit ("System-level documents") list them as missing until they
  are ingested with `python -m crew.main review <file>`. One function decides it for all of them:
  `esamkit.coverage.document_needs`.
- **The file stays yours.** The entry is written as text at the end of the list it belongs to, in the form an SE
  would type. No other line moves and every comment stays, so `git diff` shows exactly the addition.
- **Checked before it is written.** The result must be valid YAML, the entry must sit where it was meant to, the
  ontology check must find no new error (id form, duplicate id, WBS nesting, allowed values), the WBS code must
  follow the standard, and the baseline must load. Otherwise nothing is written and the reason is printed.
- **WBS codes follow MIL-STD-881F Appendix G** (the G.3 table, held in the ontology as `wbs_standard`;
  `python -m crew.main baseline standard` prints it):

  | Code | The standard's element | In the baseline |
  |---|---|---|
  | `1.0` | Ground Vehicle System | a vehicle: always `1.0` |
  | `1.1`, `1.2` | Family of Vehicles, Secondary Vehicle | a family. There is no third: `1.3`–`1.13` are the common elements (Systems Engineering, Program Management, Test, Training, Data …), which are not parts of the vehicle |
  | `1.1.1` | Lead Variant | the family's first variant, role `lead` |
  | `1.1.2` … | Variant 2…n | the other variants |
  | `1.1.n.1`–`.14` | Integration/Assembly/Test/Checkout, Hull/Frame/Body/Cab, System Survivability, Turret Assembly, Suspension/Steering, Vehicle Electronics, Power Package/Drive Train, Auxiliary Automotive, Fire Control, Armament, Automatic Ammunition Handling, Navigation and Remote Piloting Systems, Special Equipment, Communications | a system **of that name** (or a part of it: "Hull", "Drive Train", "Turret") |
  | `1.1.n.15` | Software Release 1…n | a system whose name says software release |
  | `1.1.n.16` … | Other Subsystems 1…n (Specify) | any system the table does not name: `16`, `17`, … |

  So `add system "Fire Control"` gets `1.1.1.9` and `add system "Recovery Crane"` gets `1.1.1.16`, with a note
  saying which rule applied. If the standard's number for a name is already taken, the command names the system
  that has it and suggests adding yours as a subsystem of it. `--wbs` is still accepted (a whole code or its last
  number) but a code that departs from the table is refused: a number from 1 to 14 under another name, a named
  element placed at 16 or above, a family at `1.3`, a lead variant that is not `.1`, a number used twice.
  Subsystems and functions have no WBS code of their own.
- **`baseline check`** reports the same departures in a baseline typed by hand, as warnings (the baseline still
  loads). A candidate system read from a diagram that has no code yet is passed over.
- **Where the standard gives no number**, ESAM does this, and says so when it applies: further "Other
  Subsystems" are numbered 16, 17, …; a second software release needs `--wbs` (the table writes "1…n"); a
  Secondary Vehicle (`1.2`) is given variants `1.2.1` … with the same element numbers, because the G.3 table
  does not break it down (it points to a note at G.4.3, which is not in `docs/reference/`). Equipment Kits
  (`1.1.3` in the table, after the variants) are not held in the baseline.
- **More than one vehicle.** The first vehicle stays under `vehicle:`; others are listed under `vehicles:`,
  written the same way. Each is a ground vehicle system of its own, so each WBS starts at `1.0` and the codes
  repeat from one vehicle to the next. Ids, not WBS codes, tell their entries apart.
- **`set ID …` changes an entry that is already there**, with the same checks as `add`:

  | Option | Does |
  |---|---|
  | `--name "…"` | renames it (a system at a standard WBS number can only take a name the standard gives that number) |
  | the attribute options of `add`, `--set key=value` | sets attributes; `--alias` replaces the list |
  | `--unset key` | takes an attribute off (a required one is refused) |
  | `--wbs CODE` | family, variant, system: a new code; the codes of what is under it follow |
  | `--id NEW-ID` | a new id; `from:` / `to:` in interfaces and `attached_to:` of documents follow. Documents that mention the old id in their text are not changed |
  | `--in PARENT` | moves it, with everything under it, to another parent of the right kind; a system keeps its number under the new variant's code |
  | on a document: `--name`, `--attached-to ID`, `--part "1 of 2"`, `--unset part` | only those fields of its line are rewritten |

  `show ID` prints one entry with its attributes, parent, children, documents and interfaces. A requirement or a
  test case is refused with the reason: it is read out of its document, so the document is what changes
  (`review` / `approve`), and the graph follows. Interfaces are still typed in the file.
- **`remove`** takes out an entry only when nothing is under it, no document is attached to it and no interface
  uses it. Documents leave through the intake pipeline's undo, not here.
- **`undo`** takes the last `add` or `remove` back, putting the file exactly as it was; run it again for the
  change before. `history` lists what can be undone. It is refused when the file was edited since (`--force`
  restores the earlier file anyway). `--dry-run` and `--reload-graph` work here too.
- **The graph and the search store are not touched.** Run `python -m crew.main graph reload` (or add
  `--reload-graph`). A new subsystem then shows in the coverage report with the documents it still needs.

Interfaces and documents are not added here: interfaces are still typed into the YAML, documents arrive through
`review` / `approve`.

## Answering questions instead: `baseline edit`, `ontology edit`

```bash
python -m crew.main baseline edit      # add, change, remove, look, undo: from a menu
python -m crew.main ontology edit      # rules, document types, attributes, values, words: from a menu
```

`crew/interactive.py` asks one question at a time and builds the command for you. No agent, no model, no
extra packages (plain terminal input; colour when the terminal has it, off with `NO_COLOR=1`).

- **Only what is allowed is offered.** Parents, classes, value sets, document types and rules are numbered
  lists read from the files as they are now; a number or the id itself picks one. For a new entry, what the
  ontology requires of it is asked (a subsystem: is it safety-critical?), and its optional attributes are one
  list to pick from. An enum shows its values with their meanings.
- **Preview, then confirm.** The lines that would be written are shown first (the command's own `--dry-run`).
  Only `y` writes. A change the command refuses is refused here with the same reason, and no question follows.
- **Keys.** Enter skips an optional answer; `x` leaves the action and writes nothing; `q` at the menu, or
  Ctrl-D, ends the session.
- **The same commands underneath.** Every change runs `baseline add | set | remove | undo` or `ontology add |
  set | remove | undo`, so the checks, the undo history and the output are the same, and the equivalent command
  line is printed after each change. The menus cover what those commands cover; `--force`, `--wbs` on a new
  entry and `--reload-graph` remain command-line options.

## The ontology: show, check, add, set, remove, undo

`crew/ontology_admin.py` changes `data/ontology/esam_ontology.yaml` from the command line. No agent and no
model; the work is in `esamkit/ontology_edit.py`.

```bash
python -m crew.main ontology show                # all of it; or: show rules | documents | words | Subsystem | os_class
python -m crew.main ontology check               # the ontology's own consistency, and the baseline against it

python -m crew.main ontology add value os_class hypervisor "Separation kernel hosting several partitions"
python -m crew.main ontology add value supplier_tier tier1 "Delivers to the prime" --new-set
python -m crew.main ontology add attribute Subsystem supplier --description "Who builds it"
python -m crew.main ontology add attribute Subsystem tier --type enum --values supplier_tier
python -m crew.main ontology add document-type sss "System/Subsystem Specification" --attaches-to Vehicle System
python -m crew.main ontology add rule --when software has_interfaces --require icd --why "Interfaced software has an ICD."
python -m crew.main ontology add rule --applies-to System --require ssdd --why "Each system has a design description."
python -m crew.main ontology add word software bootloader
python -m crew.main ontology add answer icd "can bus" "baud rate"
python -m crew.main ontology add synonym icd "interface sheet"

python -m crew.main ontology set attribute Subsystem j1939_source_address --max 255
python -m crew.main ontology set attribute Subsystem os_class --required yes

python -m crew.main ontology remove value os_class hypervisor
python -m crew.main ontology remove attribute Subsystem supplier
python -m crew.main ontology remove document-type sss
python -m crew.main ontology remove rule 4
python -m crew.main ontology remove word software bootloader

python -m crew.main ontology undo
python -m crew.main ontology history
```

| What | `add` | `set` | `remove` |
|---|---|---|---|
| `value` | a value and its meaning in a value set; `--new-set` starts a set | | refused while it is the set's last value or the baseline uses it |
| `attribute` | on a class: `--type text\|integer\|boolean\|enum\|text_list`, `--values SET`, `--pattern`, `--min`, `--max`, `--required`, `--description` | the same options; only what you give changes, `--required yes\|no`, `--pattern ""` takes the pattern off | refused while baseline entries have it |
| `document-type` | code and name, `--standard`, `--answers`, `--synonyms`, `--attaches-to`; its code joins the form of a document id (`ICD\|SRS\|…`) | | refused while a document of the type is listed or a rule requires it |
| `rule` | `--when` (`software`, `has_interfaces`, `safety_critical`), `--require` (document types), `--why` | | by its number in `ontology show rules` |
| `word` | words that mark the subject of a "shall" as `software` or `system` | | |
| `answer`, `synonym` | words in a question that point to a document type; other names for it | | |

- **Rules cover subsystems, systems and vehicles.** A rule is about subsystems unless `--applies-to System`
  (or `Vehicle`) says otherwise; `--when` may then be left out, meaning every system. The shipped rules require
  an SSDD of every system and every vehicle. A condition on a system or vehicle holds when it holds for a
  subsystem under it (`--applies-to System --when safety_critical`: systems with a safety-critical subsystem).
  A rule that could never be met is refused: one about a class documents cannot be attached to, or requiring
  a type that cannot be attached to that class (an ICD of every system, while ICDs attach to subsystems only).
- **The file stays yours.** Only the line or block concerned is added, rewritten or taken out; every other line
  and every comment stays, so `git diff` shows exactly the change.
- **Checked before it is written.** The result must be valid YAML, the change must be where it was meant to be,
  and the ontology's own check must find nothing new (an unknown value set, a rule for an unknown document type …).
- **The baseline is checked against the result.** A change that would make the baseline fail (an attribute made
  required that entries lack, a value removed that entries use) is refused with the entries named. `--force`
  writes it anyway and lists what now fails, for when the baseline is fixed next.
- **The version goes up one step** (`0.15` → `0.16`) with each change; `--keep-version` leaves it. `--dry-run`
  shows the change and writes nothing.
- **`undo`** takes the last change back (the version with it); run it again for the one before. `history` lists
  what can be undone. It is refused when the file was edited since, or when a baseline entry now uses what the
  change added; `--force` restores the earlier file anyway.
- **A new attribute is usable at once.** `baseline add subsystem "…" --set supplier=Acme` accepts it, the
  ontology check validates it, and for systems, subsystems and functions the graph loader copies it onto the
  vertex at the next `graph reload` (the loader now copies every attribute an entry has, not a fixed list).
- **A new document type** is recognised by the intake pipeline and the coverage report through the ontology; a
  rule makes it required. A type ESAM reads requirements or test cases out of (SRS, STD) needs code as well.
- **Not from here:** classes and relationships (ESAM's code knows the ones there are), the `wbs_standard` table,
  id forms other than the document id, the `placement` section. Edit those in the file, then `ontology check`.

## The search store: status, reload, reset

The search store (the embedded chunks) is derived too: every chunk comes from a document the baseline lists.
`crew/ingest_admin.py` re-ingests those documents or empties the store without an agent, a chat model or the
lessons folder (it replaces `lessons/03_vector_store/ingest.py` for day-to-day use). The embedding model is called.

| Command | Does |
|---|---|
| `ingest status` | Chunks stored per document against what a reload would store, chunks of documents the baseline no longer lists, and the embedding model the store was built with. Compares counts only, so reload after editing a document. Exit code 1 when out of step. No model is loaded |
| `ingest reload` | Reads and chunks every listed document first and asks the embedding model for one vector; only then replaces the documents one at a time (old chunks out, new chunks in), and removes chunks of documents the baseline no longer lists. A listed document whose file is missing stops it before anything changes; `--force` skips that document |
| `ingest reload --only ID …` | The same for the named documents; nothing else is touched |
| `ingest reload --fresh` | Empties the store first. Needed after changing the embedding model or its dimension, which the store otherwise refuses (`ModelMismatchError`) |
| `ingest reload --with-graph` | Runs `graph reload` afterwards: both derived stores rebuilt in one command |
| `ingest reset --yes` | Empties the store and leaves it empty until the next `reload` |

If the embedding endpoint fails part-way, the reload stops and says which documents were stored again and which
are still as they were; each document is whole either way. Run it again. Documents in `data/documents/` that the
baseline does not list are reported and not stored: bring those in through the intake pipeline (`review` /
`approve`). `python -m crew.ingest_admin …` is the same without the crew's other dependencies.

## Step 1: Pipeline A (a document → verified ingestion)

Every pipeline command first runs the step 0 probes (no tokens) and refuses to start if a tool it needs is
disabled in this environment.

| Step | Agent | Tools | Decides |
|---|---|---|---|
| A1 ontology check | Triage | `ontology_check`, `ontology_lookup`, `check_coverage` | the tool: the findings adding the document would introduce; ONTOLOGY OK/FAIL |
| A2 document review | Researcher | `review_document`, `verified_by`, `search_documents`, `walk_graph` | the agent compares each test case's pass criteria with the requirement it verifies (MATCHES / STRICTER / WEAKER / UNCLEAR) |
| A2 approval request | SE Reviewer | `ontology_check`, `review_document` | RECOMMENDATION: INGEST / DO NOT INGEST |
| **STOP** | **the SE** | `approve` / `reject` | **a person; nothing is ingested before this** |
| A3 ingest | Researcher | `ingest_document` | the tool refuses without a recorded approval, and re-runs the ontology check first |
| A4 verify | SE Reviewer | `verify_ingestion`, `health_report` | the tool: chunks stored, attached in the graph, test cases + VERIFIES links, search finds it, integrity passes, health before vs after; VERIFIED / NOT VERIFIED |

**Every document type is reviewed, not only test descriptions.** Whatever arrives in `work/inbox/` is found, read,
classified by its id and header, checked against the ontology and then reviewed. `review_document` reads the text
and sets it against the baseline and the graph, with no model involved; the Researcher reports those facts and
judges the wording. A type the ontology does not have (say `OCD-…`) is stopped at the ontology check; add it with
`ontology add document-type` and it is reviewed like the rest.

| Type | What the review sets against the baseline and the graph |
|---|---|
| every type | Has it sections and text? Every system, subsystem and function id it names is in the baseline; every document and requirement it cites exists. Requirements already derived from it (`SOURCED_FROM`) with the sections they cite: a new revision that no longer has a cited section is an issue |
| `srs` | Every requirement with its level (system / software), what it traces to and derives from, duplicates, missing "shall" |
| `std` | Every test case with its method and pass criteria beside the text of each requirement it verifies; what stays untested |
| `icd` | The owner's interfaces in the baseline and whether the text defines each message; messages (PGNs) it defines that the baseline has no interface for. An interface the baseline says this document defines, and it does not mention, is an issue |
| `sdd` | The subsystem's functions the design mentions and does not; which of the subsystem's requirements it cites |
| `ssdd` | The systems and subsystems under what it is attached to (a system, or the vehicle) that it mentions and does not |
| `stp` | Which of the subsystem's requirements the plan speaks of, which it does not, and which have no test today |
| `str` | A result per test case (pass / fail / not run) with the requirements each verifies; requirements with a failed test; test cases of the subsystem with no result. A result for a test case no STD defines is an issue |

"Issues" are what makes a document wrong about the baseline; the other lists are for the reviewer to weigh (a
design need not name every function). A failed test in a test report does not stop its ingestion: the report is
a fact, and the approval request says which requirements it leaves failed.

**Against the type's specification.** The standards library holds the MIL-STD-498 data item description (DID)
of every type reviewed, and the review returns `specification`: per DID, its top-level paragraphs and the heading
of the document named like each, with `not_found` for those with none.

| Type | DID | Top-level paragraphs it gives the document |
|---|---|---|
| SRS | DI-IPSC-81433A | Scope, Referenced documents, Requirements, Qualification provisions, Requirements traceability, Notes |
| SDD | DI-IPSC-81435 | Scope, Referenced documents, CSCI-wide design decisions, CSCI architectural design, CSCI detailed design, Requirements traceability, Notes |
| SSDD | DI-IPSC-81432 | Scope, Referenced documents, System-wide design decisions, System architectural design, Requirements traceability, Notes |
| ICD | DI-IPSC-81434 (IRS) and DI-IPSC-81436 (IDD) | IRS: Scope, Referenced documents, Requirements, Qualification provisions, Requirements traceability, Notes. IDD: Scope, Referenced documents, Interface design, Requirements traceability, Notes |
| STP | DI-IPSC-81438 | Scope, Referenced documents, Software test environment, Test identification, Test schedules, Requirements traceability, Notes |
| STD | DI-IPSC-81439 | Scope, Referenced documents, Test preparations, Test descriptions, Requirements traceability, Notes |
| STR | DI-IPSC-81440 | Scope, Referenced documents, Overview of test results, Detailed test results, Test log, Notes |

This list is advice, never an issue, and it does not stop an approval: the DIDs let the contract allow developer
format, and a document may cover a paragraph under another name. The match is on the words of the headings (a
comparison ESAM defines, not a rule of the DID), and only the top-level paragraphs are compared. The review
agents are told to say, from the text, whether each paragraph without a heading is covered elsewhere, and can
quote what a paragraph must contain with `standard_clause` (`DI-IPSC-81439 4.x.y.4`).

**Word documents and pictures.** `review` and `inbox` take `.md .txt .docx .doc .rtf` and picture files.
The file is converted to markdown once, when it arrives (`esamkit/readers.py`); the agents review that
markdown, the approval request says it was converted and by what, and lists every picture with how it was
read (described by a model: compare with the picture; not described: its content is not searchable). On
approval the markdown becomes `data/documents/<ID>.md` and the delivered file is kept as
`data/documents/originals/<ID>.<ext>`; `undo` removes both. A picture states nothing about itself, so it
needs `--set id=…` (and normally `name`, `revision`, `attached_to`). `documents.diagrams` in the profile
(`auto | local | off`) decides whether pictures may go to the vision role's model; the pilot templates say
`local`. Pictures are numbered in the order they stand in the document, including floating pictures, pictures
in table cells and diagrams drawn with Word shapes (their text is read as "text in the drawing"); pictures in
page headers and footers are left out. Two delivered `.doc` files of this kind are part of the sample corpus
(`data/documents/originals/SSDD-SUSP-001.doc`, `SSDD-PWR-001.doc`, both already ingested as revision A);
`python -m esamkit.readers <file>` prints what the pipeline reads from one.

What the document must state (SE manual §2.5): a title line `# <ID> — <name>` and the table
`| Document | Type | Revision | Subsystem |`. Missing fields are ontology findings; the SE can supply them
with `--set revision=A --set attached_to=SUB-…`.

**Populating the vehicle baseline from a diagram.** An architecture or block diagram shows which systems the vehicle
has and which subsystems sit in each. As an option, a picture that is ingested (a picture file, or one inside a Word
document) is also analysed for that, and what the baseline lacks is proposed or added:

| Mode | What happens |
|---|---|
| `off` (default) | Pictures are only described, as before |
| `propose` | The systems and subsystems the diagram shows that the baseline lacks are listed in the review (and in the run's `baseline_proposal.md`). Nothing is changed |
| `apply` | As `propose`; when the SE approves the run they are written to the baseline as candidates. `undo` takes them out again |

```bash
python -m crew.main review architecture.png --set id=SSDD-LTV-002 --set name="Vehicle architecture" \
       --set revision=A --set attached_to=V-001 --diagram-baseline propose
python -m crew.main approve <run> --apply-baseline        # add what a propose run listed
python -m crew.main approve <run> --no-apply-baseline     # ingest only, whatever the mode was
python -m esamkit.diagram_baseline architecture.png       # the proposal for one file, outside a pipeline (--apply to write it)
```

Set it per run with `--diagram-baseline`, or as the default with `ESAM_DIAGRAM_BASELINE` in `.env`
(`documents.diagram_baseline` in a profile). What to expect:

- **It uses the vision model**, with one more call per picture than a description, and only under the same
  conditions: `ESAM_VISION_MODEL` set and `ESAM_DIAGRAMS=auto`. Otherwise nothing is sent and the review says the
  picture was not analysed.
- **Existing entries are never changed.** The model is given the baseline's systems and subsystems; a name the
  picture shows that matches one by id, name or alias is left alone. A subsystem the picture puts under a
  different system than the baseline is reported, not moved.
- **Additions are candidates.** Each gets an id in the ontology's form (`SYS-…`, `SUB-…`), `status: candidate` and
  `derived_from: "<document> picture <n> (<file>)"`. The health report lists them under *Awaiting SE review* until
  an SE checks them and deletes the `status` line.
- **ESAM does not invent what the picture does not say.** A new system gets a WBS code only if the picture prints
  one (a candidate without it is a warning, for the SE to fill in). A new subsystem is written
  `safety_critical: true` unless the picture says otherwise, so an unreviewed unit is held to the stricter rules
  until an SE decides. A subsystem the picture does not place in a system is listed, not added.
- **The file stays yours.** Entries are inserted as text where they belong; no existing line moves. If the result
  would not load or would fail the ontology check, the baseline is left exactly as it was and the document is
  still ingested.
- The document itself must be attached to something already in the baseline: it cannot be attached to a
  subsystem its own diagram proposes.

**Several documents of one type; documents in parts.** A subsystem (or the vehicle, for an SSDD) may have more
than one document of a type. Each is its own baseline entry with its own id (`SSDD-LTV-001`, `SSDD-LTV-002`, …;
ids run 001–009 per type and owner code) and is reviewed, approved, ingested and undone on its own: a document
replaces another only when it has the **same id** at a later revision. When they are parts of one document,
each says which part it is with a `Part` column in its header table (`2 of 3`), or `--set part="2 of 3"`:

```
| Document | Type | Revision | System | Part |
|---|---|---|---|---|
| SSDD-LTV-002 | SSDD | A | V-001 | 2 of 3 |
```

The ontology check then knows the set: a missing part is a warning (parts can arrive in any order, and the
approval request says which are still missing), two documents claiming the same part is an error. Requirements
split over several SRS parts all land on the subsystem. The required-documents rules are met by any document of
the type; an incomplete set shows as a warning in health check 5 and beside the document in the Cockpit.
Documents without `part` (two ICDs for one ECU) are simply two documents.

**System requirements and software requirements.** Both are written in the SRS, and a marker in front of `SRS-` in the
**id** says which a requirement is:

| Id | It is | Meaning |
|---|---|---|
| `SYS-SRS-BRK-050` | a **system** requirement | what the subsystem as a whole must do, whatever mix of hardware and software does it |
| `SW-SRS-BRK-060` | a **software** requirement | what the software itself must do |
| `SRS-BRK-011` | a **system** requirement, first | no marker: accepted and read as a system requirement. If its wording reads as software ("the software shall"), the review says so and gives the id it should have (`SW-SRS-BRK-011`) |

```
- **SYS-SRS-BRK-050** The Brake Control ECU shall prevent sustained lock-up of any braked wheel above 8 km/h.
  Safety: SwCI 1 | Verification: T, A

- **SW-SRS-BRK-060** The software shall command pressure release within 20 ms of detecting incipient lock-up.
  Timing: 20 ms max | Verification: T | Traces to: SYS-SRS-BRK-050
```

The two example specifications show both kinds: `data/documents/SRS-BRK-001.md` and `SRS-DCL-001.md` each end with
a *System requirements* section (`SYS-SRS-BRK-040` … `043`, `SYS-SRS-DCL-040` … `042`); their software requirements
are `SW-SRS-BRK-010` … `032` and `SW-SRS-DCL-010` … `031`, and every one traces to one of them. `SYS-SRS-BRK-043` is deliberately traced to by nothing, so the flow-down gap shows.

**A software requirement sits one level below a system requirement.** The ontology gives the order
(`requirement_classification.order: [system, software]`). System requirements are the top level (`tier` 1): they
derive from documents, an SSDD or ICD section on their `Traces to:` line. Every software requirement (`tier` 2)
names on its `Traces to:` line the system requirement it derives from, one of the same document or one already in
the graph, and hangs under it by a `TRACES_TO` link. Both levels stay `ALLOCATED_TO` the subsystem, so coverage by
subsystem is unchanged. A software requirement that names no system requirement that exists is reported:

| Where | How |
|---|---|
| Document review (`review`, `inbox`) | an issue per requirement, and the list `without_parent`; each requirement shows its `tier` and `parents` |
| Check of a drafted SRS (Pipeline B) | an **error** (`flow-down`): the draft does not pass |
| Health report | a finding under check 4 (traceability) |
| Cockpit | "N software requirements with no system requirement above them" under the flow-down summary, and on the requirement itself |

Tracing only to a safety function, a document section, or another software requirement does not count as a parent.

Each requirement in the graph carries `level`, `tier` (and `level_source: id`). `Traces to:` from a software requirement
to a system requirement becomes a `TRACES_TO` link.

**From a requirement back to the document it came from.** A document named on a `Traces to:` line, with or
without a section (`SSDD-LTV-001 §4`, `ICD-BRK-001 §3.1`, `SSDD-PWR-001`), becomes a `SOURCED_FROM` link from the
requirement to that document, carrying the sections cited. This is how a requirement written for one subsystem
points back to the system-level or vehicle-level SSDD it was derived from:

```
- **SYS-SRS-BRK-042** The Brake Control ECU shall report its anti-lock state and its faults to
  the vehicle over the J1939 backbone.
  Verification: T | Traces to: SSDD-SUSP-001 §4, ICD-BRK-001 §3.1
```

gives `SYS-SRS-BRK-042 —SOURCED_FROM→ SSDD-SUSP-001` (§4) and `→ ICD-BRK-001` (§3.1), beside its
`ALLOCATED_TO → SUB-BRK-ECU`. So the graph answers both ways: `verified_by SYS-SRS-BRK-042` lists
`derived_from_documents` (each with what it is attached to: a subsystem, a system or the vehicle), and
`verified_by SSDD-SUSP-001` lists the requirements derived from that document and the subsystem each is
allocated to. The Cockpit shows "Derived from" on a requirement and "Requirements derived from it" on a
document. In Pipeline B, list the SSDD under `sources:` in the brief; the draft's `Traces to:` entries then
become these links when the SRS is ingested.

- The link is made only to a document the baseline lists. One that is cited but not ingested yet is named by the
  review of the SRS, by the health report (check 4) and by `graph reload` ("not linked: …"), and is linked by
  the reload that follows its ingestion (every ingest reloads the graph).
- `TRACES_TO` stays requirement-to-requirement; a requirement id, a safety function (`SSF-…`) and the SRS itself
  on a `Traces to:` line are not sources.
- **A source from the wrong part of the vehicle is pointed out.** A system-level or vehicle-level document
  describes what is under it, so citing one the subsystem is *not* under (the power package's SSDD for the driver
  display) gets a warning from the brief check, an issue in the SRS review and a finding in health check 4, each
  naming where the document is attached and where the subsystem sits. The link is still made: the SE decides.
  The vehicle's own SSDD never warns (everything is under the vehicle), nor does a document attached to another
  subsystem (a receiver rightly cites the sender's ICD).
- **Worked example: a requirement linked to the vehicle-level SSDD.** The authoring example
  (`data/briefs/SRS-ENG-001.yaml`) names the vehicle's `SSDD-LTV-001` as a source, and its reference draft
  (`tests/fixtures/SRS-ENG-001_reference.md`) has:

  ```
  - **SYS-SRS-ENG-041** The Engine Control Module shall keep controlling the engine, in a defined degraded mode, when it loses the J1939 backbone.
    Verification: T | Traces to: SSDD-LTV-001 §2
  ```

  `SSDD-LTV-001 §2` is the vehicle-wide decision that a subsystem losing the backbone keeps its own function.
  With both documents ingested the graph holds `SYS-SRS-ENG-041 —SOURCED_FROM→ SSDD-LTV-001` (§2, attached to
  `V-001`) and `—ALLOCATED_TO→ SUB-ENG-ECM`, and the software requirement `SW-SRS-ENG-021` reaches the vehicle
  document through it (`TRACES_TO SYS-SRS-ENG-041`). `SSDD-LTV-001` is one of lesson 06's staged documents, so
  it is not in the sample graph until ingested:
  `python -m crew.main review lessons/06_missing_document/staged/SSDD-LTV-001.md`, then `approve`.
- Each requirement is still allocated to the one subsystem its SRS belongs to. A vehicle SSDD that allocates
  functions to several subsystems flows down through one SRS per subsystem, each citing its section. The review of an SRS lists the two levels apart with counts,
shows each parent's text, and says which system requirements no software requirement traces to. The health
report, `verified_by`, `graph reload` and the Cockpit's requirement coverage show the two apart as well. Test
cases cite either kind on their `Verifies:` line.

So that a requirement numbered as the wrong kind is noticed, the review cross-checks every id against the
requirement itself and gives the id it should have: an optional `Level: system` / `Level: software` on its
attribute line, and the subject of its "shall" ("… the software shall" reads as software, "The Brake Control ECU
shall" as system; a software word wins). An id that is not an `SRS-` id is reported and classified by that same
check. The markers and the word lists are in the ontology (`requirement_classification` in
`data/ontology/esam_ontology.yaml`).

**System-level documents (SSDD).** Every document type is attached to a subsystem except the SSDD, which the
ontology lets sit on the vehicle system, one system or a subsystem (`document_types.ssdd.attaches_to:
[Vehicle, System, Subsystem]` in `data/ontology/esam_ontology.yaml`). The last header column then holds
`V-001` or `SYS-…` and may be headed System, Vehicle or Attached to. A sample to try:
`python -m crew.main review lessons/06_missing_document/staged/SSDD-LTV-001.md`. Its chunks carry the
owner's own WBS code (`1.0` for the vehicle) and the graph gets `V-001 ─HAS_ARTIFACT→ SSDD-LTV-001`.
To let another type sit higher up, add `attaches_to` to that type; the class must also be in
`relationships.HAS_ARTIFACT.from`.

**What "ingest" changes**: copies the file into `data/documents/`, appends one line to the baseline's
`artifacts:` (as text, so the YAML's comments survive), stores the chunks, and reloads the graph with its
traceability. A later revision replaces the earlier file and line (kept in the run's `replaced/`). Each ingest
writes `manifest.json`; `undo` reverses exactly that. These are real edits to the SE baseline: review them
with `git diff` and commit them, or `undo`.

**Approving against the recommendation** needs `--against-recommendation` and a `--note`; it is recorded.
Ontology errors can't be approved past: the document is fixed and reviewed again.

Run folder of an intake: `state.json` (state, entry, ontology result, review, approval, health before/after,
verification), `incoming/<ID>.md` (and `incoming/original/<file>` when it was converted), one `.md` per task, `approval_request.md`, `manifest.json`,
`verification_report.md`. Inbox originals move to `work/inbox/done/`.

**Interactive** (`ask`): Triage pins down the entities and the documents that would answer (present or
MISSING), the Researcher answers from tools only with citations, the SE Reviewer re-runs the coverage and
traceability checks and keeps the MISSING section. Read-only: `ask` never changes anything.

## Step 2: standards library and Pipeline B (an SRS from an SE's brief)

**Standards library** (`data/standards/`, `esamkit/standards.py`): only clauses ESAM holds can be cited.

| Standard | Held | From |
|---|---|---|
| MIL-STD-882E (2012) | 74 clauses: 3.2 definitions, section 4 with Tables I–VI, Appendix B | `pdftotext` of the public PDF; `python -m esamkit.standards extract-882e <pdf>` rebuilds it and refuses a PDF with a different SHA-256 |
| DI-IPSC-81433A (1999) | Full text, 39 clauses (the SRS outline + the DID's instructions as I.0–I.4) | Transcribed from the scanned PDF (no text layer) |
| DI-IPSC-81432 SSDD, -81434 IRS, -81435 SDD, -81436 IDD, -81438 STP, -81439 STD, -81440 STR (1994) | Full text of each, 14 to 34 clauses (the document's outline + the form's blocks as I.3, I.7, I.10.1, I.10.2) | `pdftotext` of the PDF version (text layer; Distribution Statement A); `python -m esamkit.standards extract-did docs/<number>.pdf` rebuilds one and refuses a PDF with a different SHA-256. These are the 1994 issues: the 1999 revisions (…A) superseded them, are scans, and are not held |
| ISO/IEC/IEEE 29148 (2018) | Name and its requirement characteristics only | Copyrighted: no text |

Tables I, IV, V and VI are also held as data (`library.yaml`), and `tests/test_standards.py` checks every Table V
cell against the extracted text. `resolve("<standard> <clause>")` never returns a near miss. Change 1 of 882E (2023)
is not held.

**Pipeline B** (`python -m crew.main author <brief.yaml>`): the SE's brief names the document, its sources and the
safety assessment (severity and control category per safety-significant function). ESAM computes the SwCI and never
assesses safety itself.

The draft uses the same id convention as every SRS: `SYS-SRS-<code>-0NN` for what the unit as a whole must do,
`SW-SRS-<code>-0NN` for what the software must do, and every software requirement lists the system requirement it
sits under in its `Traces to`. The system requirements are written first, from the sources: list the system-level
or vehicle-level SSDD under `sources:` in the brief and the authoring agents can read it (`read_source`), a system
requirement may cite any of its sections (`Traces to: SSDD-LTV-001 §2`; a section it does not have is an error),
and the check lists the SSDD sections no requirement was written from (a warning each). The reference draft has
two system requirements from the vehicle SSDD (`SYS-SRS-ENG-041`, `-043`). The lint (`check_srs`) holds the draft to it:

| Finding | Level |
|---|---|
| An id that is not this document's, or not in either form | error |
| `Level:` on the attribute line disagrees with the id (or is neither `system` nor `software`) | error |
| The wording disagrees with the id ("the software shall" under a `SYS-` id), with the id it should have | warning |
| An id with no marker: accepted, read as a system requirement, and asked to take its marker | warning |
| A software requirement whose `Traces to` names no system requirement of the draft or the graph (it sits one level below one) | error |
| A system requirement no software requirement of the draft traces to | warning |
| A system requirement that traces to a software requirement | error |

The drafting agent is told to write a system requirement only where a source or the brief states one, and the
verifier checks each requirement's kind. `traceability_matrix.csv` has a `level` column and the evidence index
counts the two kinds. `tests/fixtures/SRS-ENG-001_reference.md` is a draft in this form that passes.

| Step | Agent | Tools | Decides |
|---|---|---|---|
| brief check | (none) | `esamkit.srs.check_brief` | SwCI per SSF (Table V); brief vs baseline (e.g. 882E 3.2.31) |
| B1 gather basis | Triage | `read_brief`, `read_source`, `check_coverage`, `walk_graph`, `search_standards`, `standard_clause`, `ontology_lookup` | |
| B2 draft | Researcher | `read_brief`, `read_source`, `standard_clause`, `search_standards`, `save_draft`, `check_draft` | every save is linted at once (`esamkit.srs.check_srs`); errors must reach 0 |
| B3 verify | SE Reviewer | `check_draft`, `read_source`, `standard_clause`, `save_draft` | the lint; the agent confirms values against sources and that each cited clause *supports* the requirement; VERDICT |
| B4 evidence pack | SE Reviewer | `build_evidence_pack` | the pack; the runner rebuilds it from the final draft regardless |

Output in `work/drafts/<doc>_<timestamp>/`: the candidate SRS, `compliance_matrix.md`, `traceability_matrix.csv`,
`lint.md`/`lint.json`, `evidence_pack.md` (provenance and open items) and `se_reviewer_memo.md`. The draft enters
the baseline only through Pipeline A (`review` → SE `approve`). The pack is supporting evidence; certification is
the certifying authority's decision.

## Step 3: the task list (PostgreSQL) and the worker

`esam_tasks` holds queued crew work; `python -m crew.main worker` claims the highest-priority, oldest task, runs the
same command an SE would, and records the outcome. Several workers can run at once: a claim is
`UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED)`, so no two take the same task (`tests/test_tasks.py`).

| Kind | Runs | Ends as |
|---|---|---|
| `review <file>` | Pipeline A, A1 + A2 | `done`, outcome "awaiting SE approval: crew.main approve <run>" |
| `approve <run> [--note]` | A3 ingest + A4 verify | `done` (verified) or `failed` |
| `author <brief>` | Pipeline B | `done` with lint counts, reviewer verdict and the evidence pack path |
| `ask "<question>"` | the interactive crew | `done` with the answer file |
| `env` | step 0 with the Environment Engineer | `done` (GREEN LIGHT) or `failed` (NOT READY) |

**The worker never approves.** A review ends waiting for a person. An `approve` task is the SE's own decision,
queued by them and recorded with their login (`--by`); the same refusals apply as for `crew.main approve`
(no approval against the reviewer's recommendation without `--against-recommendation` and a note).

Each task records its worker, attempts, start and finish times, the run id (whose folder and usage-ledger rows
hold the detail), a one-line outcome, and on failure the reason and traceback. A refusal (`sys.exit` in a
command, e.g. "NOT READY: this environment disables save_draft") fails the task with that reason; the worker
carries on. `tasks cancel <id>` removes a queued task; `tasks requeue <id>` puts back a failed one, or one left
`running` by a worker that was stopped.

## Run logs (same mechanism as the aidev RTOS crew)

Every command that runs agents or changes the stores (`env`, `review`/`inbox`, `approve`, `undo`, `author`, `ask`,
and the same commands run by the worker) captures everything it prints, CrewAI's agent and tool panels included:

| File (in the run folder) | What |
|---|---|
| `terminal.log` | the raw output, ANSI colour codes kept (`TeeLogger`, as in `aidev/crew/main.py`) |
| `terminal.html` | the same rendered by `ansi2html` (dark background); the Cockpit links to it |
| `error.log` | on a failure: the traceback, or the reason a command stopped |
| `terminal_<command>.log/.html` | a second command on the same run (`approve`, `undo`) |

Capture starts in `work/logs/` and moves into the run folder when the command ends (the folder is named after the
run, so it exists only part-way through). A command that stops before making a run keeps its log in `work/logs/`.
Colours appear when run from a terminal; output piped to a file is plain, as in the aidev crew.

## Step 4: the Cockpit Tasks tab

`uvicorn cockpit.app:app --port 8080`, tab **Tasks**:

- **Waiting for your decision**: reviews stopped for SE approval (the count shows on the tab), with the approval
  request and the run log. *Approve* queues an `approve` task under the name the SE typed (a worker ingests and
  verifies); *Reject* needs a note and records it at once. Approving against the reviewer's recommendation needs the
  box ticked and a note, as on the command line.
- **Task list**: every task with its status, who added it, the outcome, a link to its run log, and *Cancel* while queued.
- **Recent runs**: each run folder with its state, reviewer verdict, lint counts, decision, and links to the terminal
  log, the reports and the evidence pack.
- **Add a task**: ask a question, review a document (from `work/inbox/` or lesson 06's staged files), draft an SRS
  from a brief in `data/briefs/`, check the environment. Only files the Cockpit lists can be queued; run files are
  served only from `work/runs/` and `work/drafts/` (no `..`, only `.html .md .json .log .csv`).
- In a snapshot the tab is read-only.

The Cockpit listens on 127.0.0.1 here. Before others can reach it (the pilot), these endpoints need the pilot's
sign-on: a decision records the name typed, and nothing checks who the person is.
