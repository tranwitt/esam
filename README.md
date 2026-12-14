# ESAM — learning embeddings, vector stores and graph queries

A slow, hands-on walk through the three ideas behind the ESAM knowledge layer:

1. **Embeddings**: turning text into vectors whose *direction* encodes meaning.
2. **Vector stores**: storing those vectors and finding the nearest ones fast.
3. **Graph queries**: following *relationships* (what connects to what), which similarity
   search cannot do.

Everything is built on a **synthetic** military light tactical vehicle (SYNTH-LTV): a
**Brake Control ECU on an RTOS** and a **Driver Digital Cluster on Linux**, linked by a SAE J1939
message (EBC1). The structure uses real **MIL-STD-881F Appendix G** WBS codes. All content below
that level is invented.

> **Coming back after a break or a reboot?** See [`HOW_TO_START.md`](HOW_TO_START.md).

## Release 0.1.0: what ESAM does

The lessons grew into a working system an SE can use (learning build, synthetic data):

| Part | What it gives an SE | Read |
|---|---|---|
| **SE baseline + ontology** | The vehicle structure in YAML, checked against the programme vocabulary (MIL-STD-498 document names, MIL-STD-882E criticality, rules for which documents each subsystem needs) | SE manual §1, §8 |
| **Hybrid answers** | Questions answered from the documents *and* the graph, with **MISSING** when a needed document or test doesn't exist | §7, `docs/how_esam_finds_answers.html` |
| **Traceability + health report** | System requirements read from each SSDD (`SYS-SSDD-…`) and software requirements from each SRS (`SW-SRS-…`; an SRS holds software requirements only); a software requirement sits one level below the system requirement it is traced to; and test cases, all read from the documents; six checks on the baseline, only integrity blocks | §5, §10 |
| **SE Cockpit** | Dashboard, Graph, Ontology and Tasks tabs (`uvicorn cockpit.app:app --port 8080`) | `cockpit/README.md` |
| **The agents (CrewAI)** | Review a document → **SE approves** → ingest + verify; ask questions; draft an SRS from an SE brief with an evidence pack; a task list and worker; full run logs | §11, §12, `crew/README.md` |
| **Standards library** | MIL-STD-882E (extract) and the MIL-STD-498 data item descriptions for every document type reviewed (SRS, SDD, SSDD, IRS, IDD, STP, STD, STR), cited only by real clause | §11.4 |

**For SEs:** [`docs/ESAM_SE_User_Manual.md`](docs/ESAM_SE_User_Manual.md) (§12: working with the agents).
**For whoever runs it:** [`HOW_TO_START.md`](HOW_TO_START.md) and [`crew/README.md`](crew/README.md).

## Built for the ESAM pilot's constraints

| Constraint (from `ESAM_Pilot_Implementation_v1.0.md`) | How this code handles it |
|---|---|
| No internet on the pilot network | Model loaded from a pre-staged folder; HF offline mode forced; no runtime downloads |
| LLM gateway has chat models but **no embeddings endpoint** | Local CPU embedder (`BAAI/bge-base-en-v1.5`, 768-dim) behind a swappable interface |
| PostgreSQL 16 + pgvector on VM-1 | Same Postgres 16 + pgvector locally, in Docker (`docker-compose.yml`); only the connection string differs |
| No GPU | Everything runs on CPU |
| Neo4j not available; recursive CTEs now, JanusGraph later | Graph lessons use SQL recursive CTEs, then the Gremlin equivalent |

## Layout

```
esam/
├── SESSION_HANDOFF.md        status, local credentials/DBs, resume steps, pending tasks
├── docker-compose.yml        local PostgreSQL 16 + pgvector 0.8 (127.0.0.1:5433, volume esam-pgdata)
├── esamkit/                  the reusable, swappable parts
│   ├── config.py             all settings from env vars / .env
│   ├── factory.py            the ONLY place that picks concrete backends
│   ├── baseline.py           SE YAML baseline -> vertices + edges (no DB code)
│   ├── baseline_edit.py      add a vehicle, system, subsystem or function to the baseline from simple inputs
│   ├── ontology_edit.py      change the ontology's values, attributes, document types, rules and word lists
│   ├── chunking.py           documents -> heading-labelled chunks
│   ├── chat.py               the chat model for lessons 05/06 (a thin wrapper over llm.py)
│   ├── llm.py                model endpoints: Chat Completions + Responses API, fallback endpoints
│   ├── readers.py            any supported file -> markdown (.md .txt .docx .doc .rtf .odt .pdf, pictures)
│   ├── word_docx.py, word_doc.py, docmodel.py   built-in Word readers (.docx and legacy .doc), no dependencies
│   ├── office.py             optional LibreOffice conversion for .doc / .rtf / .odt
│   ├── diagrams.py           picture diagrams -> searchable text (vision model, SVG labels, OCR)
│   ├── diagram_baseline.py   optional: the systems and subsystems a diagram shows -> baseline candidates
│   ├── embedders/
│   │   ├── base.py           Embedder interface (embed_documents / embed_query)
│   │   ├── local_st.py       sentence-transformers, from local folder, offline
│   │   ├── openai_compat.py  any OpenAI-compatible /v1/embeddings endpoint (ESAM_EMBED_BASE_URL)
│   │   └── prefixes.py       query/passage prefixes by model family (BGE, E5)
│   ├── vectorstores/
│   │   ├── base.py           VectorStore interface + model-mismatch guard
│   │   └── pgvector_store.py PostgreSQL + pgvector, HNSW + iterative filtered scans
│   └── graphstores/
│       ├── base.py           GraphStore interface
│       └── postgres_cte.py   pilot graph schema + recursive-CTE queries (commented SQL)
│   ├── ontology.py, health.py, traceability.py, coverage.py, hybrid.py   ontology, checks, answers
│   ├── intake.py, srs.py, standards.py      document intake, SRS checks + evidence pack, standards library
│   ├── environment.py, usage.py, tasks.py, runs.py   environments, usage ledger, task list, run folders
├── cockpit/                  SE Cockpit (FastAPI + one offline HTML page; snapshot export)
├── crew/                     the agents: main.py, crew.py, llm.py (fallback endpoints), custom_tools.py, config/*.yaml;
│                             baseline_admin.py (`python -m crew.main baseline show | check | add | remove`),
│                             ontology_admin.py (`python -m crew.main ontology show | check | add | set | remove`),
│                             graph_admin.py (`python -m crew.main graph status | reload | reset`),
│                             ingest_admin.py (`python -m crew.main ingest status | reload | reset`)
├── config/environments/      environment profiles (local, pilot-il5, full-janusgraph); secrets by name only
├── data/
│   ├── baseline/vehicle_decomposition.yaml   SE-owned structure (ESAM YAML format)
│   ├── documents/*.md                        synthetic ICD / SDD / SRS / SSDD documents (MIL-STD-498 names)
│   ├── documents/originals/                  Word / picture files as delivered (kept by the intake pipeline);
│   │                                         two sample .doc files with pictures and drawn diagrams
│   ├── ontology/esam_ontology.yaml           the SE vocabulary and rules
│   ├── standards/                            standards library (clause text + catalogue with source hashes)
│   └── briefs/                               SE authoring briefs for SRS drafting
├── docs/                     SE manual, SE/PM briefing page, source PDFs of the standards, MIL-STD-881F excerpt
├── work/                     (not in git) inbox, runs with their logs, drafts, task logs
├── lessons/
│   ├── 00_setup/             install, stage the model, air-gap transfer bundle
│   ├── 01_corpus/            what we're embedding and why it's shaped this way
│   ├── 02_embeddings/        vectors and cosine similarity, by hand
│   ├── 03_vector_store/      chunk -> embed -> store -> search, and its blind spot
│   ├── 04_graph/             recursive CTEs (+ Gremlin / Cypher equivalents)
│   ├── 05_hybrid/            vector entry point -> graph reach -> chat model answer
│   ├── 06_missing_document/  "that document doesn't exist" -> ingest -> right answer
│   └── 07-09/                ontology, traceability, health report
└── tests/                    pytest (DB tests use database esam_test)
```

## Quick start

```bash
cd esam
python3 -m venv .venv && source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt                 # requirements.txt + pytest
python lessons/00_setup/stage_model.py              # once, needs internet (~440 MB)
docker compose up -d --wait                         # local Postgres + pgvector

python lessons/02_embeddings/embeddings_by_hand.py
python lessons/03_vector_store/ingest.py --reset
python lessons/03_vector_store/search.py --demo
python lessons/04_graph/load_graph.py --reset
python lessons/04_graph/queries.py
python lessons/05_hybrid/hybrid.py "If we change the EBC1 message period, what is affected?"

pytest -q                                           # ~200 tests (those needing the database or CrewAI skip without them)

pip install -r requirements-crew.txt                # the agents (CrewAI) and run logs
uvicorn cockpit.app:app --port 8080                 # SE Cockpit at http://127.0.0.1:8080
python -m crew.main env                             # the agents' environment check
```

## Moving to the pilot / swapping backends

Nothing in `lessons/` imports a backend. Change environment variables only:

```bash
# Local Docker database (default, nothing to set)
ESAM_PG_DSN=postgresql://esam_user:esam_local_only@127.0.0.1:5433/esam_pilot

# ESAM pilot VM-1
ESAM_PG_DSN=postgresql://esam_user:***@<vm-1>:5432/esam_pilot

```

## Choosing the embeddings model and where it runs

Two settings decide it (`.env`, or the environment):

| Setting | Meaning | Default |
|---|---|---|
| `ESAM_EMBED_MODEL` | **which model**: a Hugging Face id when it runs locally, or the name the endpoint serves | `BAAI/bge-base-en-v1.5` |
| `ESAM_EMBED_BASE_URL` | **where it runs**: the URL of an OpenAI-compatible endpoint, e.g. `https://host/v1`; requests go to `<URL>/embeddings`, as on main (a URL already ending in `/embeddings` means the same). Unset = on this machine, from `models/` | unset |
| `ESAM_EMBED_API_KEY` | the endpoint's key, if it wants one | unset |

```bash
# Local model (default). Another local model: stage it, then name it.
# folder: models/bge-small-en-v1.5 (or ESAM_EMBED_MODEL_DIR)
ESAM_EMBED_MODEL=BAAI/bge-small-en-v1.5

# An endpoint: setting the URL is the switch. Ollama, TEI, vLLM, OpenAI, a gateway route:
ESAM_EMBED_BASE_URL=http://127.0.0.1:11434/v1
ESAM_EMBED_MODEL=nomic-embed-text
```

`python -m esamkit.environment` shows the model and URL in effect and, for an endpoint, makes one real
embedding call to confirm the model answers and report its dimension. The crew's profiles carry the same two
settings by name (`embeddings.model_env`, `embeddings.base_url_env` in `config/environments/*.yaml`).
Optional: `ESAM_EMBED_DIMENSIONS`, `ESAM_EMBED_BATCH_SIZE`, `ESAM_EMBED_QUERY_PREFIX` / `_DOC_PREFIX`
(all in `.env.example`). The older names (`ESAM_EMBED_MODEL_ID`, `ESAM_OPENAI_BASE_URL`,
`ESAM_OPENAI_EMBED_MODEL`, `ESAM_EMBED_BACKEND=openai`) still work.

**Changing the embedding model means re-embedding everything.** Each collection records the
model id and dimension it was built with and refuses to open with a different one
(`ModelMismatchError`). Use a new `ESAM_COLLECTION` or `ingest.py --reset`.

## Word documents and picture diagrams

Everything that reads a document goes through `esamkit/readers.py`, which turns the file into the same
markdown the rest of ESAM already understands:

| File | Read by |
|---|---|
| `.md` | as is |
| `.docx` | built-in reader (headings, lists, tables, bold requirement ids, captions, pictures, diagrams drawn with Word shapes) |
| `.doc` (Word 97-2003) | LibreOffice when installed (`ESAM_DOC_CONVERTER=auto`), otherwise the built-in binary reader; both give the same requirements, test cases, pictures and drawings on the test corpus |
| `.rtf` | LibreOffice, otherwise text only |
| `.odt` | LibreOffice (required) |
| `.pdf` | text only, by `pdftotext` (poppler-utils) or the `pypdf` package; no pictures, no table layout, nothing from a scan |
| `.txt` | as it is; numbered headings and a first line with the document id are marked as headings |
| `.png .jpg .gif .webp .bmp .tif .svg` | a picture diagram, see below |

```bash
python -m esamkit.readers path/to/SRS-PWR-001.doc     # print the markdown ESAM would index
```

A **picture diagram** (a picture file, or one embedded in a Word document) becomes a quoted block in the
markdown, so it is chunked, embedded and searchable with its section. `ESAM_DIAGRAMS` sets how it is read:
`auto` (a vision model describes it **if** `ESAM_VISION_MODEL` is set; results are cached by picture
content), `local` (never sent to a model: SVG labels, text typed in Word shapes, OCR if `tesseract` is
installed), `off` (name and caption only). With no vision model configured, no picture leaves the machine.

**Complex Word files.** Both Word readers keep a picture where it stands in the text, whatever way Word holds
it: inline, floating (the text wraps around it), inside a table cell (the cell then says `(Picture 3, below)`
and the picture follows the table), or used several times. A diagram **drawn in Word** with shapes and text
boxes becomes one drawing whose text is read row by row, left to right, not in the order the file happens to
store the shapes. Logos in page headers and footers are left out, and the built-in `.doc` reader says so. From a
`.doc` it also takes out EMF/WMF drawings and bitmaps (a vision model or OCR needs LibreOffice to render EMF/WMF).
If the drawing layer of a `.doc` cannot be followed, its pictures are still found by scanning and placed at the
end, with a note in the conversion report. Not tried: a `.doc` written by Microsoft Word itself (the fixtures
are written by LibreOffice) and embedded OLE objects such as Visio drawings.

The sample corpus has two such documents: `data/documents/originals/SSDD-SUSP-001.doc` and `SSDD-PWR-001.doc`,
system-level design descriptions attached to `SYS-SUSP` and `SYS-PWR`, with the markdown Pipeline A read from
them beside the other documents. Try `python -m esamkit.readers data/documents/originals/SSDD-SUSP-001.doc`.

A diagram can also **populate the vehicle baseline**: with `ESAM_DIAGRAM_BASELINE=propose` (or `--diagram-baseline
propose` on a review) the systems and subsystems a picture shows that the baseline lacks are listed for the SE;
with `apply` they are added on ingest as `status: candidate` entries. Off by default. See `crew/README.md`,
"Populating the vehicle baseline from a diagram".

What a Word document must contain to be recognised is the same as for markdown: a title
`<ID> — <name>` (Title or Heading 1 style) and the `Document | Type | Revision | Subsystem` table.

## Changing the baseline and the ontology from the command line

Two commands edit ESAM's two source files for you. They change the YAML file **on disk**, straight away; there
is no separate save step, and no agent or model is involved.

| Command | The file it edits | Variable that points it elsewhere |
|---|---|---|
| `python -m crew.main baseline …` | `data/baseline/vehicle_decomposition.yaml` | `ESAM_BASELINE_YAML` |
| `python -m crew.main ontology …` | `data/ontology/esam_ontology.yaml` | `ESAM_ONTOLOGY_YAML` |

```bash
# the vehicle baseline: vehicles, families, variants, systems, subsystems, functions
python -m crew.main baseline show
python -m crew.main baseline add system "Fire Control"
python -m crew.main baseline add subsystem "Turret Drive Controller (TDC)" --in SYS-FC --safety-critical yes
python -m crew.main baseline add function "Turret slew control" --in SUB-TDC
python -m crew.main baseline show SUB-TDC                              # one entry, with all it has
python -m crew.main baseline set SUB-TDC --name "Turret Drive Unit" --os rtos --set supplier=Acme
python -m crew.main baseline set SUB-TDC --in SYS-VETR                 # move it (and its functions) to another system
python -m crew.main baseline remove FN-TDC-TSC
python -m crew.main baseline undo                    # take the last change back

# the ontology: values, attributes, document types, required-document rules, word lists
python -m crew.main ontology show
python -m crew.main ontology add value os_class hypervisor "Separation kernel hosting several partitions"
python -m crew.main ontology add attribute Subsystem supplier --description "Who builds it"
python -m crew.main ontology set attribute Subsystem j1939_source_address --max 255
python -m crew.main ontology remove value os_class hypervisor
python -m crew.main ontology undo                    # take the last change back
```

**Rather answer questions than type options?** `python -m crew.main baseline edit` and
`python -m crew.main ontology edit` open a menu in the terminal. You pick from numbered lists built from the
baseline and the ontology (so only what is allowed is offered), see exactly the lines that would be written,
and confirm with `y`. Nothing is written before that.

```text
── Add ─────────────────────────────────────────────────────────────────────
  4  system     a system (Fire Control, Vehicle Electronics ...), in a variant
  5  subsystem  a subsystem (an ECU, a controller, a bus), in a system
What to add: 5
Which System does it go in?
In: SYS-FC
Name of the subsystem: Fire Control Computer (FCC)
safety critical: Can its failure contribute to a hazard? [y/n]: y
── What would change ───────────────────────────────────────────────────────
Would add Subsystem SUB-FCC (Fire Control Computer (FCC)), in SYS-FC: …
Write this to the file? [y/N]: y
```

Enter skips an optional answer, `x` leaves the action without writing, `q` at the menu ends the session. Each
change is made by the same command you could have typed (it is printed afterwards, so a session can be
repeated or scripted), with the same checks, and "Undo the last change" in the menu takes it back.

**What you add is held to the ontology's document rules.** The rules in `data/ontology/esam_ontology.yaml`
(`ontology show rules`) say which documents each entry must have, and they cover systems and variants as well
as subsystems:

| Applies to | When | Must have |
|---|---|---|
| a subsystem | it is software | SRS, SDD |
| a subsystem | it is safety-critical software | STD |
| a subsystem | it has an interface | ICD |
| every system | always | SSDD |
| every variant | always | SSDD |

`baseline add` ends by listing what the new system, subsystem or variant must have (`SSDD  MISSING …`), and
`baseline show ID` says for any entry which it has, which are covered and which are missing. A document of the
type on what the entry is part of counts: a variant-level SSDD covers the variant's systems, which then read
`covered by SSDD-LTV-001 (on VAR-001)`. Adding an entry is never refused for lacking documents (they come later,
through the inbox); until then the health report (check 1 and the roll-up) and the Cockpit dashboard list them
as missing. To change what is required: `ontology add rule --applies-to System --require ssdd --why "…"`, or
`ontology remove rule N`.

**How to tell that the file was changed.** Every command ends by saying what happened to the file, with its
full path:

| The last lines say | What happened |
|---|---|
| `Added …` / `Changed: …` / `Removed …`, the lines written, then `Written to <path>` | The file was changed. The lines shown are the ones now in it. |
| `Would add …` / `Would change: …`, then `Nothing was written (--dry-run): <path>` | You asked for a preview with `--dry-run`. The file is untouched. |
| `NOT CHANGED: <reason>` | The change was refused, or the file could not be written. The file is untouched, and the command exits with an error. |
| `Undone: <the change> …`, then `Written to <path>` | The last change was taken back. The file is as it was before it. |

To see it for yourself: `git diff data/` shows exactly the lines added or removed (nothing else in the file
moves, and every comment stays), and `baseline show` / `ontology show` read the file again.

**If the file you are looking at did not change**, check these in order:

1. The path on the `Written to` line. If `ESAM_BASELINE_YAML` or `ESAM_ONTOLOGY_YAML` is set (in `.env` or the
   shell), the command edits that file, not the one under `data/`.
2. `--dry-run` was not on the command.
3. The output does not start with `NOT CHANGED`. A change is refused when the result would not be valid, would
   break a rule (a WBS code against MIL-STD-881F, an id already used, a value the ontology does not allow), or
   would make the baseline fail the ontology check; the reason and what to give instead follow on the same line.

**Changing a node that is already in the graph.** The graph is built from these files, so a node is changed by
changing its entry and reloading the graph:

| The node is | Change it with |
|---|---|
| a vehicle, family, variant, system, subsystem or function | `baseline set ID …`: `--name`, any attribute (`--safety-critical`, `--os`, `--alias`, `--description` …, `--set key=value`, `--unset key`), `--wbs`, `--id NEW-ID` (interfaces and documents' attachments follow), `--in PARENT` (moves it with everything under it) |
| a document | `baseline set ID --name "…" --attached-to ID --part "1 of 2"`. Its text, revision and type change by bringing a new revision in through `review` / `approve` |
| a requirement or a test case | Not here: it is read out of its document. Edit the SRS or STD and bring the new revision in; the command says so if you try |
| an interface (a link, not a node) | Still typed under `interfaces:` in the baseline file |

The graph is reloaded automatically after each change (`--no-reload-graph` leaves it). `baseline show ID` prints one entry
with its attributes, where it sits, and the documents and interfaces that hang on it. `set` makes the same checks
as `add`, appears in `history`, and is taken back by `undo`.

**Undoing a change.** Every change these commands write is remembered, so it can be taken back:

```bash
python -m crew.main baseline history     # the changes that can be undone, newest first
python -m crew.main baseline undo        # take the newest back; run it again for the one before
python -m crew.main ontology history
python -m crew.main ontology undo
```

- `undo` puts the file back exactly as it was before that change, whatever the change was (an `add`, a `set` or
  a `remove`), and for the ontology the version number goes back with it. `undo --dry-run` says what would be
  undone and writes nothing.
- Changes are undone newest first, one per `undo`. To take back an older change and keep the newer ones, use the
  matching `remove` (or `add`) instead.
- **Your own edits are safe.** If the file was edited after the last command (by hand, by the diagram reader or
  by the intake pipeline), `undo` is refused, because it would throw that edit away. `undo --force` restores the
  earlier file all the same.
- An ontology change that the baseline now depends on is not undone from under it: if you added an attribute and
  then set it on a subsystem, undo the baseline change first (the refusal names the entries).
- The record is kept beside each file, in `.history/` (the last 100 changes, not under version control). It
  covers only what these two commands wrote; for anything else, and for older states, use `git`.
- After undoing a baseline change, rebuild the graph as below.

**What these commands do not change.** The graph and the search store are built *from* these files and stay as
they were until rebuilt:

```bash
python -m crew.main graph reload         # after editing a file by hand (the baseline and ontology commands reload it themselves)
python -m crew.main graph status         # says whether the graph is behind the baseline
```

The Cockpit and the agents read the graph, so a new system appears there after the reload, not before. The
checks (`baseline check`, `ontology check`) read the files directly and see a change at once.

Every option, what is worked out for you (ids, WBS codes by MIL-STD-881F Appendix G), and what cannot be changed
from the command line: `crew/README.md`, "The vehicle baseline" and "The ontology". Without CrewAI installed,
`python -m crew.baseline_admin …` and `python -m crew.ontology_admin …` are the same commands.

## Model endpoints: Responses API and fallbacks

The chat model (`esamkit/llm.py`) speaks Chat Completions (`ESAM_REASONING_API=chat`, default), the Responses
API (`responses`), or tries chat and then responses on the same endpoint (`auto`). Fallback endpoints are
tried in order when a call fails in a way another endpoint could fix (unreachable, 404/405, 408/429, 5xx,
rejected key); each inherits what it leaves unset:

```bash
# same endpoint, the Responses API
ESAM_REASONING_FALLBACK_1_API=responses
# another endpoint
ESAM_REASONING_FALLBACK_2_BASE_URL=https://second-gateway/v1
```

The coding model is separate, with its own endpoint: `ESAM_CODING_BASE_URL`, `ESAM_CODING_API_KEY`,
`ESAM_CODING_MODEL`, `ESAM_CODING_API` and `ESAM_CODING_FALLBACK_<n>_*`. The crew's profiles
(`config/environments/*.yaml`) name these same variables, so `.env` is the one place to set them
(`crew/README.md`, "Model endpoints"). `ESAM_CHAT_*`, the older name of `ESAM_REASONING_*`, is still read.

To add a backend, implement the interface and add one branch to `factory.py`. For a different
vector database, that's the five methods of `VectorStore`; for JanusGraph, the methods of
`GraphStore`, using the Gremlin in `lessons/04_graph/gremlin_equivalents.md`.
