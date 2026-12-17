# ESAM learning project: session handoff

**Status (2026-10-18):** resumed on a fast connection. Everything is installed, every lesson
runs end to end on the real stack, and **131/131 tests pass**. What's left is in
[§5 Pending tasks](#5-pending-tasks-in-order): mainly pushing to GitHub and connecting a chat model.

History: paused 2026-10-17 at ~15–75 KB/s, resumed 2026-10-18 at ~8.5 MB/s.

## ▶ Next session: start here

Day-to-day restart steps for the user are in [`HOW_TO_START.md`](HOW_TO_START.md). The user may keep notes in `esam/notes/` (gitignored).

1. **Ask the user for their notes on Lesson 01** (`lessons/01_corpus/README.md`). They're working
   through the lessons in order (01 → 05) and will bring feedback. Fold those notes into the
   lesson or corpus before moving on.
2. Bring the database back: `docker compose up -d --wait` (stopped at the end of the 2026-10-18
   session to save resources; data is kept in volume `esam-pgdata`).
3. Sanity check: `source .venv/bin/activate && pytest -q` (expect no failures; DB and CrewAI tests skip without them).

### Session 2026-11-15: Word + picture ingestion, embeddings endpoint, fallback endpoints, Responses API

Branch `feature/word-diagrams-endpoint-failover` (not merged).

- **Documents**: `esamkit/readers.py` is the one way in. `.docx` and legacy `.doc` have built-in readers
  (`word_docx.py`, `word_doc.py`); LibreOffice is used for `.doc`/`.rtf` when installed. Pictures become text
  blocks (`diagrams.py`): vision model if `ESAM_VISION_MODEL` is set, else SVG labels / shape text / OCR.
  Intake converts once at `receive`, reviews the markdown, keeps the original in `data/documents/originals/`.
- **Embeddings**: `ESAM_EMBED_MODEL` + `ESAM_EMBED_BASE_URL` (old names still read). Endpoint client is stdlib.
- **Models**: `esamkit/llm.py` (chat | responses | auto, fallbacks with cooldown); `crew/llm.py` `FailoverLLM`.
- **Cockpit at scale** (`cockpit/static/index.html`): `viewModel(focus)` -> `V` folds a document's requirements/test
  cases into a `Stack` pseudo-node when it has more than `BIG` (12), keeping the selection and what it links to
  (`inFocus`); tree, combined and network draw from `V` (network from an unfocused model, links re-pointed at stacks).
  `paged()` for long lists, `kinds()` groups health findings, `find()` + `#finder` search, link indexes on `M`
  (`tracesTo`, `tracedBy`, `verifiedBy`, `verifiesOf`), flow-down per-SSDD `<tbody>` opened on demand. Checked in Chrome with
  a 10,296-vertex snapshot: load 0.7 s (was 2.6 s), 1,900 DOM nodes (was 102,780), no console errors.
- **The finder is wider** (`restructure.find`): layouts `table` (also without a heading row, and one two-column
  table per requirement), `numbered` (own id at the start, at the end `[REQ-77]`, on the line above or below, or
  "Requirement 12:"; attribute paragraphs below are taken with it, `_attributes_below`), `heading` (the only
  statement under a numbered heading), `list` / `paragraph` ('shall' sentences under a heading path that says
  "requirement"), `prose` ('shall' elsewhere), `weak` (must/should/is required to/needs to/has to/"The … will",
  only with `find(text, weak=True)`). At review `convert_stated_requirements` converts everything but `prose`
  (unless the document has nothing else) and `weak`; those go to `left_as_text` with `why`;
  `receive(convert_candidates=True)` / `review --convert-candidates` converts them too. Compound statements are
  flagged, not split. The document's own id is looked for inside each statement (`_id_within`: tag or label at
  the start or end is stripped, mid-sentence stays; `_own` rejects ids ESAM follows, baseline nodes, standards;
  a mid-sentence tag needs a requirement stem or a label; first of several wins, rest flagged), in a fragment
  after the sentence (`_id_only`), on a labelled line below, and in a table's requirement cell or an id column
  with an unknown heading. Fixture `tests/fixtures/word/requirements_loose.doc` (+ `make_loose_requirements.py`);
  tests `tests/test_find_requirements.py`. `restructure` CLI output shows the new layout names.
- **Automatic linking** (`trace_work.auto_link`): for each untraced requirement the best of its two top
  candidates is linked when it passes `RULES[level]` (score, margin over the runner-up, and for strict/standard
  a shared fact: a number both state, same subsystem, or `branches()`: the requirement's subsystem is part of
  the System/Subsystem the candidate is allocated to). Recorded with `td.record_many` as `confirmed`, `origin:
  auto`, `batch: auto-YYYYMMDD-HHMMSS`, `rule`; `td.apply` marks the edge `origin: auto` and lists it under
  `traces_linked_automatically` (counted by `load_traceability`). `measure()` hides document-stated parents and
  reports precision/reach; `describe()` puts it in the task outcome. `undo_batch` / `td.remove_batch` take a batch
  back except pairs an SE re-decided. Task kind `autolink` (payload `only`, `level`, `preview`), CLI `traces
  autolink|undo-batch`, `POST /api/traces/undo-batch`, page options `autolink-preview` / `autolink` with
  `#tf-level`. With the stand-in embedder the sample baseline links nothing at strict/standard and measures 50%
  at loose; the real model was not run here. A page-wide `[hidden] { display: none !important }` was added
  (labels and chips with their own display ignored `hidden`).
- **Linking at scale, and cards that close**: `trace_work.overview(s, document=, min_score=, limit=)` is a view
  (counts `total/open/matching/decided`, `documents`, capped `decisions` + `decisions_total`); `decide_many`
  (filter -> batch `bulk-…`, origin `bulk`, an SE's decision; or explicit `pairs`, no batch); `batches()` lists
  auto and bulk; `saved()`/`td._read` cache by file stamp (C YAML loader); `suggest` ranks in `_BLOCK`s;
  `remembering(embed)`. CLI `traces confirm-all|reject-all`; `GET /api/tasks?trace_document&trace_min_score&
  trace_limit`, `POST /api/traces/decide-many`. Page: `traceView`, `traceGone` (card closes on click, comes back
  with the reason on failure), `kept()` details, `decideShown` (two clicks), "None of these".
- **A confirmation always has its link**: `trace_work.decide` / `decide_many` / `auto_link` refuse a confirm whose
  document cannot be rebuilt (`_cannot_rebuild`) and, after the rebuild, look for each link in the graph
  (`_not_linked`); a missing one is dropped from the decisions (`td.discard`, no record) and reported (`ValueError`
  for one, `not_linked` + examples for many).
- **Running output**: `say=` through `suggest` / `make_suggestions` / `auto_link` / `decide_many` /
  `link_and_refresh` / `run_task` / `run_autolink_task`; CLI prints it (`--quiet` off); a worker writes it with
  `esamkit/task_output.py` (`work/tasks/<id>.log`, `writer/read/summary/prune`), Cockpit `t.output`,
  `GET /api/tasks/{id}/output`, page `outputOpen` / `followOutput`.
- **Each requirement converted once** (branch `requirement-fixes`): `restructure.find_all` -> `unique(found,
  existing)` drops repeats (same words by `_key`, same own id, contents entries `_LEADERS`, pointers `_restates`,
  already in ESAM's form), keeps the best-marked one (`_STRENGTH`), merges attributes, records `Statement.repeats`;
  ambiguous pairs are kept and flagged. `restructure()["repeats"]`, conversion `repeats` / `also_at`,
  "Stated more than once" in both reports. Tests: `tests/test_requirement_repeats.py`.
- **Suggested traces are a job with decisions and undo**: task kind `traces` (`tasks.KINDS`; payload `only`, `k`,
  `min_score`; worker handler `_suggest_traces` -> `esamkit/trace_work.run_task`). `esamkit/trace_work.py` is
  shared by the CLI (`crew/traces_admin.py`, new `traces undo`), the worker and the Cockpit: `make_suggestions`,
  `decide`, `undo`, `overview`. `trace_decisions.remove` takes a decision back and logs it under `undone:`
  (`record` keeps that key). Cockpit: `tasks_payload()["traces"]`, `POST /api/traces/decide|undo`, add-task kind
  `traces` (document list in `choices.requirement_documents`), `renderTraces()` panel, and the version
  fingerprint's `work` part covers the suggestions and decisions files. Checked in Chrome with a stand-in server
  (`/tmp/ck/traces.py`, not in the repo). Tests: `tests/test_trace_work.py`. Not run: the worker and endpoints
  against PostgreSQL / FastAPI.
- **Every reviewed requirement is analysed for an original id**: `read_requirements` sets `original_id` from the
  `Original id:` line, else from the statement (`restructure.original_id_in`, the strict form of `_id_within`:
  a tag at the end must have a requirement stem or a label; one at the start counts as it is). Forms read
  (`tests/test_original_id_forms.py`): brackets `[] () {} <>`, loose ids `[req-88]` `[REQ 90]`, a number in a
  tag at the start `[12345]`, a label without a colon `Requirement ID BRK-91:` / `ID BRK-92`, a bare
  requirement-like id at the start or after a dash at the end, several ids in or beside one tag (first taken,
  rest noted), an id in the heading above the one requirement, ids on the line below (`ids_stand_below`), one id
  for a paragraph of several sentences. Not taken: a tag at the end that neither says it is a requirement's id nor is
  one of the document's (`_families`: stem used elsewhere as an id, or three tags alike; flagged when taken), an id
  that is the sentence's subject (`_is_subject`), another document's ESAM id (`number`: level above -> `Traces to`), with `original_id_from` ("its Original id: line" | "its
  statement") and `original_id_note` when several ids are named. The text is not changed. `review_document` rows
  carry `original_id` (None when there is none), the result has `original_ids` counts and a note naming those
  read from the statement. It is a graph property; the Cockpit labels it. Tests in `tests/test_find_requirements.py`.
- **Decision reasons are listed in the Cockpit**: `runs.record_decision(state, decision)` (used by `cmd_approve`
  and `runs.reject`) sets `state["approval"]` and appends to `state["decisions"]`; `runs.decisions_of` /
  `summary()["decisions"]` give who, when, which, note, against_recommendation (old runs with only `approval`
  still list it). The page's `decisionsOf(r)` renders them in Recent runs and on decision cards; approve tasks
  show `payload.note` in the task list and on the pending card. Before, the page said only "approved by X".
  Checked in Chrome (`/tmp/ck/reasons.py`, not in the repo). Tests: `tests/test_decision_reasons.py`.
- **Candidates are converted by default** (`settings.convert_candidates`, `ESAM_CONVERT_CANDIDATES`, default on;
  `review --no-convert-candidates` / `--convert-candidates`; `receive(convert_candidates=None)` follows the
  setting). A converted `weak` statement, or a `prose` one in a document with other requirements, has
  `"candidate": True` and a `look_at` reason; `conversion_summary` names them and the report lists them under
  "Candidates, converted". Effect on a well-formed document: its stray 'shall' sentences become requirements on
  the next review (SSDD-LTV-001 gains one). The tests' fixtures set `convert_candidates=False` except where the
  default is the subject.
- **Other formats and types** (`esamkit/readers.py`): `.odt` (LibreOffice to .docx), `.pdf` (`_pdf_text`: pdftotext,
  else pypdf, else UnsupportedDocument; text only) and `.txt` now pass through `plain_structure` (first line with
  a document id -> `# title`, "3. Requirements" lines -> headings, one-line paragraphs, PDF paragraph splitting).
  Fixtures `tests/fixtures/word/requirements_loose.{doc,docx,rtf,odt,pdf,txt}` are the same document; all give
  the same 11 requirements. For a type with no requirement level (ICD, SDD, STD, STP, STR)
  `convert_stated_requirements` converts nothing and returns the marked statements in `left_as_text` with
  `states_requirements: False` (summary and report say why). `_a_sentence` keeps table headings ("Shall
  Statement") from counting as statements.
- **Approving with a note left the Cockpit stuck** (fixed): `typing()` counted any decision note with text, and an
  approval against the recommendation needs one, so neither `renderTasks` nor `loadLive` ran again. Now
  `typing()` is the finder only; notes and the "against" tick live in `drafts` (run id -> values) and are restored
  with focus and caret on each `renderTasks`; after a decision the draft is dropped, `refreshTasks()` awaited and
  `watch()` kicked. A run with a queued or running `approve` task shows a status line instead of the form
  (`decisionCard(r, pending)`). Reproduced on the old page and checked on the new one in Chrome
  (`/tmp/ck/approve.py`, not in the repo).
- **Clicking a stack opens it** (Cockpit): `openStack(doc)` adds `STEP` (24) to `opened[doc]`, selects the document
  and redraws; `viewModel` keeps the first `opened` entries beside the ones in focus and drops the stack when
  nothing is hidden; `closeStack` (panel button "Fold them into a stack") undoes it and `drawAll`. Before, a click
  only selected the document, so nothing changed in the drawing. Checked in Chrome on the 10,250-entry corpus in
  all three views (`/tmp/ck/stack.py`, not in the repo).
- **Requirements in another layout are converted at review** (`intake.convert_stated_requirements`, called by
  `receive`; `settings.convert_requirements` / `ESAM_CONVERT_REQUIREMENTS`, `review --no-convert`). It runs
  `restructure.restructure` on the staged markdown with the current revision (no bump), writes the converted
  text over `incoming/<ID>.md`, keeps `incoming/as_received/<ID>.md` (becomes the run's `original` when the
  delivery was markdown) and `requirement_conversion.md`. Prose "shall" sentences are converted only when the
  document has no structured requirements (`left_as_text` otherwise). Stable ids: `restructure.ids_before`
  (previous revision in the documents folder: by `Original id`, else by words; retired ids not reused) passed as
  `before=` to `number`. Shown by `conversion_summary` in the terminal, appended to `approval_request.md`, in
  the review tool result (`requirements_converted_to_esam_form`), `runs.summary()["converted_requirements"]`
  and the Cockpit decision card. Tests: `tests/test_convert_at_review.py`. Not verified: the agents' wording
  about conversions, a Word file written by Word.
- **The Cockpit follows changes without a page reload**: `GET /api/version` (`cockpit/version.py`, no FastAPI in
  it so it is tested) gives `data` (graph `fingerprint()`, baseline, ontology, documents, chunks) and `work`
  (tasks, runs). The page's `watch()` polls every 4 s (not for snapshots or hidden tabs), reloads via
  `loadLive(true)` once `data` has settled and the SE is not `typing()`, and `render(data, again)` keeps the place
  (`place()`: details open/closed, scroll; selection, view, tab, and `netPos` when the nodes are the same).
  `GraphStore.fingerprint()` defaults to a hash of the snapshot; Postgres answers with counts and newest
  `created_at`. `app.current_ontology()` re-reads the ontology when the file changes (clears the
  `default_ontology` cache in the Cockpit process), so no restart. Verified in Chrome with a stand-in server
  (`/tmp/ck/live.py`, not in the repo). Tests: `tests/test_cockpit_follows_changes.py`.
- **The graph is reloaded after every baseline or ontology edit** (`graph_admin.after_edit`, called by
  `baseline_admin._after` and `ontology_admin._after`; interactive sessions go through the same commands).
  `--no-reload-graph`, `ESAM_GRAPH_AUTO_RELOAD=0` (`settings.graph_auto_reload`; `tests/conftest.py` sets 0 so
  tests editing copies never reload the real graph), `--reload-graph` still forces. Store unreachable: said,
  exit 0. Reload refused: said, exit 1. Hand edits of the YAML still need `graph reload`.
  Tests: `tests/test_graph_follows_edits.py`.
- **Ingest is all or nothing** (`intake.ingest`): any failure after the first change raises `IngestRefused` after
  `_put_back` (baseline YAML restored from a snapshot first; file and Word original; chunks and graph only if the
  store was touched, per `ingest_file(..., stage=)`). The tool records `state["ingest_refusal"]` and returns
  `REFUSED: …`; the run is `ingest_refused` and `runs.awaits_decision` lets it be approved or rejected again (CLI,
  Cockpit API, decisions list). `intake.undo_failed_ingestion` undoes an `ingestion_failed` run automatically
  (`state["undo"]`, by "automatic…"); health-blocked runs stay ingested. `runs.verification_lines` holds the
  report lines. Tests: `tests/test_ingest_all_or_nothing.py`. Before this, a refused embedding left the
  document's line in the baseline YAML and its file in the documents folder.
- **"max input length is 8192 tokens" from the embeddings endpoint**: `chunk_markdown` no longer emits a chunk far
  over the size (a table row was kept whole whatever its length; a document laid out in one table cell became one
  120 000-character chunk): anything over `max(4*size, 2000)` characters is cut (`_cut`). `OpenAICompatEmbedder`
  on a 400/413/422 that speaks of tokens or length (`too_long`) halves the request (some endpoints count the whole
  request), remembers the size that fits (`_batch`), and embeds a single over-long text in parts, averaged
  (`_embed_long`); `emb.notes` says what it did. Tests: `tests/test_input_too_long.py`. Not handled: a chat model
  with an 8k window refusing an agent's prompt.
- **Requirements written nearly in form are read** (`esamkit/traceability.py`): `requirement_line()` (strict
  `_REQ_LINE` first, then `_LOOSE_LINE`: other bullets, no bold, `__bold__`, brackets, lower case, `_`/non-breaking
  hyphens in the id; a line without bold needs shall/must/will), `read_attributes()` (aliases in `_KEYS`, `;`/`,`
  between attributes, `=`/` - ` for the colon, bold keys, `Test` -> `T`), `_attributes_at_end()` (attributes on the
  requirement's own line), unindented or after-one-blank-line attribute lines only when `_plausible()`. Two attribute
  lines of one requirement now add up for list attributes. `Extracted.loose` -> review `read_loosely` + a note.
  `restructure.find` skips what the reader reads. Tables, numbered paragraphs and foreign ids stay `restructure`'s.
  Tests: `tests/test_loose_requirements.py`. Test cases (`## TC-…` headings in an STD) are still read strictly.
- **Scale (thousands of requirements per document)**: requirement and test-case numbers are 3–5 digits (010–99999;
  `ID_FORM`, `_REQUIREMENT`, `_TC_HEAD`, `DOC_ID`, ontology v0.22). `esamkit/compact.py` cuts what tools hand to agents
  (`review_for_agent`: summary, grouped issues, lists cut to 40; `_dump` in crew/custom_tools.py does the same for every
  tool and writes the whole result to the run folder). `PostgresGraphStore.load` uses `executemany` (NOT run here: no
  database). `ingest_file` embeds before deleting the old chunks. `tests/test_large_documents.py`.
- **`restructure <ID | file> [--choose] [--revision R] [--dry-run]`** (`esamkit/restructure.py`, no model): `find()`
  reads requirement statements from tables, id'd/numbered paragraphs and prose "shall" sentences; `number()` gives
  ESAM ids; `build()` inserts the drafted lines after their source; `check()` proves the candidate is the original plus
  those lines and every text is verbatim. Candidate + report in `work/drafts/<ID>_restructured/`; baseline untouched.
  New attribute line key `Original id:` (-> `original_id`). Review adds `unread_requirements` and a hint.
  Requirement numbers were widened here to 010–999 (ontology v0.21), then to five digits (see Scale above). Not built: a model pass for statements that
  need rewording.
- **Large documents**: `diagrams.decorative()` (size from the header via `size_of`, 20:1 lines, flat colour via Pillow)
  keeps icons/rules/blank images away from the model and OCR (`ESAM_PICTURE_MIN_SIDE`, default 32; tests run with 0,
  set in `tests/conftest.py`); `ESAM_PICTURE_MODEL_LIMIT` sends only the largest N to the model;
  `conversion_attention` groups pictures by kind beyond 20.
- **Pictures read ahead in parallel**: `diagrams.read_ahead` (thread pool, `ESAM_PICTURE_WORKERS`, default 4; each
  different picture once) runs from `readers._word` before `to_markdown`; `_asked` keeps read-ahead answers (and
  failures) for the document, `new_document()` clears it. OCR text cached by content (`ocr_<sha>.json` in the diagram
  cache, `_ocr_memo`). `diagram_baseline.for_document` analyses in parallel too. `tests/test_pictures_fast.py`.
- **Damaged `.doc`**: `word_doc.CompoundFile(data, salvage=True)` (also automatic) finds the directory by its "Root
  Entry" sector and reads streams as contiguous when the FAT is unusable (note added); "no directory" / "damaged or
  incomplete" errors carry `describe()` facts and a zero-bytes hint; `python -m esamkit.word_doc <file>` prints the
  structure without text. Fuzzed with 4,000 damaged files: read or DocError, no hang.
- **No hang on outside programs**: `esamkit/proc.py` `run()` (no stdin, output to files, own process group, whole group
  ended on timeout) is used for LibreOffice and tesseract; `ESAM_SOFFICE_TIMEOUT` (60 s); after one timeout LibreOffice
  is skipped for the rest of the process (`office._stalled`). `proc.say()` / `proc.reporting()` carry progress lines that
  `review_one` prints. `tests/test_no_hang.py` uses a stand-in soffice that never finishes.
- **`.doc` through the inbox** (`tests/test_inbox_word.py`, both readers): `intake.read_header` also reads a title block
  (label/value rows), a row of labels (`Doc No. | Rev | Attached to`), `Label: value` lines (first 80 lines; values must
  look like the field), titles `ID: name` / `ID name` / `Name (ID)`. `readers._word` cross-checks LibreOffice against
  the built-in .doc reader and falls back when LibreOffice lost table rows. `intake.sweep_inbox`: a file moves to
  `done/` only when its review ran; others stay, exit code 1.
- **Approve reports two results, kept apart**: `intake.verify_ingestion` returns `ingestion` (is the document in) and
  `health` (integrity check 5 with it in, plus closed/opened/rollup; `health_verification`). States: `verified`,
  `ingested_health_blocked`, `ingestion_failed` (`verification_failed` is only in older run folders).
  `verification_summary` gives the two lines printed by `approve` and put at the top of `verification_report.md`.
- **`tasks clear --reset-numbers`** / `TaskQueue.reset_numbers()` / `POST /api/tasks/clear {reset_numbers: true}`: next
  task id = highest remaining + 1 (1 when the list is empty), via `setval` under a table lock. DB tests not run here.
- **`tasks clear [--status S] [--older-than DAYS] --yes`** removes finished tasks (`TaskQueue.clear`, never queued or
  running; run folders stay). Cockpit: `POST /api/tasks/clear`, button "Clear history…". DB tests written, not run here.
- **The top-level SSDD belongs to the VARIANT, not the vehicle** (ontology v0.19; v0.20 adds "variant" to the words that mark a system requirement; supersedes the "SSDD on the
  vehicle system" and "System or Vehicle" wording in older bullets below): `document_types.ssdd.attaches_to:
  [Variant, System, Subsystem]`, `HAS_ARTIFACT.from: [Variant, System, Subsystem]`, `ALLOCATED_TO.to: [Subsystem,
  System, Variant]`, rule 4 is `applies_to: [Variant]` (every variant needs an SSDD). A system requirement stated
  in a variant's SSDD is allocated to the variant; `TRACE_SUMMARY` SQL lists Subsystem, System and Variant rows.
  The staged `SSDD-LTV-001` is attached to `VAR-001`; the sample finding moved from V-001 to VAR-001 (roll-up
  unchanged: 7 of 13, 54%). A baseline that still attaches an SSDD to a vehicle now fails `ontology check`:
  re-attach it (`baseline set SSDD-… --in VAR-…`) and reload the graph. Not run here: the PostgreSQL-backed tests
  (`test_cockpit`, `test_health`, `test_traceability` expectations edited by hand), the live Cockpit, the agents.
- **SSDD on the vehicle system**: `document_types.ssdd.attaches_to: [Vehicle, System, Subsystem]` (ontology v0.4);
  `HAS_ARTIFACT` may start from Vehicle or System. Sample: `lessons/06_missing_document/staged/SSDD-LTV-001.md`
  (attached to V-001; not added to the baseline). Tests: `tests/test_ssdd.py`. The Cockpit lists such documents under
  *System-level documents* on the Dashboard (the coverage matrix stays per subsystem), in the owner's details on the
  Graph tab, and shows each type's *Attaches to* on the Ontology tab. Checked by running the page script against a
  stub DOM, not in a browser.
- **Several documents of one type / parts**: `part: "n of N"` on a baseline entry (ontology v0.5), read from a
  `Part` header column or `--set part=`. `esamkit.ontology.part_sets`; incomplete set = warning, duplicate part =
  error. Cockpit and `check_coverage` list every document of a type. Tests: `tests/test_multipart.py`.
- **Environment file ↔ profiles**: profiles name the `.env.example` variables (`<key>_env`, env wins when set).
  Roles have separate endpoints: `ESAM_REASONING_*` (was `ESAM_CHAT_*`, still read), `ESAM_CODING_*`,
  `ESAM_VISION_*`; fallbacks via `fallbacks_env`. The existing `.env` (`ESAM_CHAT_API_KEY`) keeps working.
  `tests/test_env_file.py` fails if a profile names a variable `.env.example` lacks. Behaviour changes: the local
  profile no longer sends pictures to a model unless `ESAM_VISION_MODEL` is set; pilot profiles follow
  `ESAM_EMBED_BASE_URL` / `ESAM_DIAGRAMS` when set (they used to ignore them).
- **Embeddings endpoint vs main** (main used the OpenAI SDK; the branch uses urllib): fixed the wrong model name
  sent under a profile when the endpoint is configured with the older `ESAM_OPENAI_*` names; requests now send
  `User-Agent: ESAM/1.0` (not `Python-urllib`); two retries on passing failures; `.env` values may be followed by
  `# comment`. Still different from main on purpose: no `Authorization` header when no key is set (the SDK sent
  `Bearer unused`), and BGE/E5 models served by an endpoint get their query/passage prefixes.
- **Embeddings endpoint is called as on main**: through the OpenAI SDK (`OpenAI(base_url, api_key or "unused")`,
  `embeddings.create(model, input)`) when the package is installed, else a built-in client sending the same request
  (`ESAM_EMBED_CLIENT=auto|sdk|http`). `ESAM_EMBED_BASE_URL` is a base URL again (`…/v1` → `…/v1/embeddings`); a value
  already ending in `/embeddings` is accepted. The SDK path is tested with a stand-in module only: the session that
  wrote it had no `openai` package. Run `python -m esamkit.environment` against the real endpoint.
- **System vs software requirements** (ontology v0.10, no SSS type): both are written in the SRS and a marker in
  the id says which: `SYS-SRS-<code>-0NN` system, `SW-SRS-<code>-0NN` software, unmarked `SRS-<code>-0NN` software
  (`requirement_classification.id_marker` / `unmarked`). Ids may therefore have four parts: the shared id form is
  `traceability.ID_FORM` (also `docmodel.DOC_ID`). Every Requirement has `level` and `level_source` (`id`). A
  `Level:` line or wording (subject of the shall) that disagrees with the id is a review issue naming the id it
  should have. `TRACES_TO` links a requirement to a parent requirement on its `Traces to:` line. Code:
  `traceability.classify`, `level_of_id`, `id_parts`. Tests: `tests/test_requirement_levels.py`. Shipped SRS
  documents are unchanged (all unmarked, all software). The changed SQL in `graphstores/postgres_cte.py` has NOT
  been run against PostgreSQL; reload the graph to give existing requirements a level.
- **Example documents show both kinds**: `SRS-BRK-001.md` (+4 system requirements) and `SRS-DCL-001.md` (+2), with
  `Traces to:` lines on 10 software requirements. The corpus now has 22 requirements (6 system, 16 software); the
  graph is 42 vertices / 76 edges. Counts were updated in the DB-backed tests (`test_traceability`, `test_health`,
  `test_confidence`) WITHOUT running them, and the documents must be re-ingested (`python lessons/03_vector_store/ingest.py`,
  then `python -m crew.main graph reload`). Lessons 05/06 retrieval and confidence results were not re-run with the
  longer documents. `tests/fixtures/word/SRS-BRK-001.doc` was regenerated from the new markdown.
- **Example software ids renamed**: `SRS-BRK-0NN` / `SRS-DCL-0NN` are now `SW-SRS-BRK-0NN` / `SW-SRS-DCL-0NN` in the
  two SRS documents, the staged STD (`Verifies:` lines), the manual (md + html), `docs/how_esam_finds_answers.html`,
  `docs/build_manual_html.py`, lessons 05-08 and the tests; the three Word fixtures were regenerated. Unmarked ids
  are still read as software (the authoring pipeline and `tests/fixtures/SRS-ENG-001_reference.md` still produce
  `SRS-ENG-0NN`). Not re-run: the DB-backed tests, lessons 05/06, and the manual's HTML build.
- **Unmarked ids are system first; Pipeline B follows the convention** (ontology v0.11, `unmarked: system`): an
  `SRS-<code>-0NN` id is read as a system requirement (was software); requirements in an old graph with no `level`
  are read from the id the same way (SQL, Cockpit, health, `verified_by`). `check_srs` now reports rule
  `requirement level` (id vs `Level:` = error, id vs wording = warning, unmarked = warning) and `flow-down`,
  accepts a trace to a requirement of the same draft, and returns `level` per requirement and `levels`; the CSV has a
  `level` column. Tasks `b2_draft_srs` / `b3_verify_srs` tell the agents the two id forms. The reference draft is
  `SW-SRS-ENG-0NN` plus one `SYS-SRS-ENG-040`. NOT run: a real `author` run (no CrewAI or model here), so whether
  the model follows the new id instructions is unverified; the SQL is unverified as before.
- **Baseline from diagrams** (ontology v0.12): `esamkit/diagram_baseline.py`, modes off | propose | apply via
  `ESAM_DIAGRAM_BASELINE`, `documents.diagram_baseline`, `review --diagram-baseline`, `approve --[no-]apply-baseline`.
  New ontology attributes `status` / `derived_from` on System and Subsystem; a candidate's missing required attribute
  is a warning; the loader accepts a System without `wbs_code`; health check 3 lists candidates. `intake.receive`
  returns `baseline_proposal`; `ingest(baseline_proposal=…)` applies it; `undo` reverts it when untouched. Tests:
  `tests/test_diagram_baseline.py` (fake vision endpoint returning JSON). NOT verified: a real vision model's
  reading of a real diagram (quality of the extraction is the model's), the crew wiring (`crew/main.py`,
  `IngestDocumentTool`) which needs CrewAI, and the Cockpit, which shows candidates only through the health panel
  and a node's properties.
- **Complex Word files**: `word_doc.py` now follows the drawing layer of a `.doc` (OfficeArt: the picture store,
  the shape tree, anchors in PlcSpaMom, text boxes in PlcftxbxTxt), so floating pictures and drawn shapes stand
  where they are anchored; EMF/WMF/DIB pictures are taken out; header/footer pictures are left out with a note;
  scanning for PNG/JPEG remains as the fallback. Both Word readers merge the shapes drawn in one paragraph into one
  drawing read in reading order (`docmodel.reading_order`, `merge_drawings`) and mark a picture's table cell
  (`Picture.cell`, "(Picture N, below)"). Tests: `tests/test_word_complex.py`. NOT tried: a `.doc` written by
  Microsoft Word itself, an embedded OLE object (Visio, chart), PICT pictures, Word-written grouped shapes.
- **Sample Word documents in the corpus**: `data/documents/originals/SSDD-SUSP-001.doc` and `SSDD-PWR-001.doc`
  (+ their `.md`, baseline lines attached to `SYS-SUSP` / `SYS-PWR`; generator `tests/fixtures/word/make_samples.py`).
  The baseline is now 22 vertices / 24 edges (7 documents), the graph with traceability 44 / 81 (78 before the three `SOURCED_FROM` links below), and the corpus
  chunks to 46 pieces (8+6+6+7+6 and 7+6 for the two SSDDs, counted with `chunk_markdown`, not ingested). Counts
  were updated in the DB-backed tests (`test_graph_store`, `test_cockpit`, `test_confidence`) WITHOUT running them.
  To bring a database in step: `python -m crew.main ingest reload --with-graph`.
  Still quoting older counts: the "28 chunks / 20-vertex graph" lines below and in `HOW_TO_START.md` (they describe
  the database as it was left), lesson 03's sample output and the manual's §2.2 row table. Lessons 05/06 answers
  were not re-run with the two extra documents in the search index.
- **Baseline editor**: `python -m crew.main baseline show | check | add <vehicle|family|variant|system|subsystem|
  function> "Name" [--in ID] … | remove ID` (`esamkit/baseline_edit.py`, `crew/baseline_admin.py`,
  `tests/test_baseline_edit.py`). Text insertion into the YAML (comments kept), validated before writing.
  The baseline may now hold more vehicles under a top-level `vehicles:` list (`baseline.vehicle_roots`,
  `ontology._vehicles`, `diagram_baseline.existing_structure`; the Cockpit header counts them). NOT run with a
  second vehicle: the PostgreSQL graph load, the Cockpit page in a browser, coverage / health / hybrid search
  (the health roll-up sorts by WBS code, so two vehicles' rows will interleave).
  Interfaces and documents are not added by this command.
- **WBS codes follow MIL-STD-881F Appendix G**: the G.3 table is in the ontology (`wbs_standard`, v0.13);
  `ontology.wbs_findings` reports departures as warnings inside `check_baseline`, and `baseline add` numbers new
  entries by it and refuses a code that departs (vehicle 1.0, family 1.1/1.2, lead variant .1, systems 1-14 by
  name, 15 software release, 16+ others). Every vehicle is 1.0, so WBS codes repeat across vehicles. The G.4.1-
  G.4.3 paragraphs (incl. the Secondary Vehicle note) are NOT in `docs/reference/` and could not be fetched.
- **Document rules cover systems and vehicles** (ontology v0.15): a rule may carry `applies_to: [System]` /
  `[Vehicle]` (default Subsystem) and an empty `when`; shipped rules 4 and 5 require an SSDD of every vehicle
  and every system. `coverage.document_needs(snapshot, onto)` is the one answer to "what must this entry have,
  and does it" (own document, covered by one on an ancestor, or missing), read by health check 1 and the
  roll-up, `intake.ontology_check`, the Cockpit payload (`needs`), the crew `check_coverage` tool,
  `baseline show ID` and `baseline add` (prints the list for what it created). `ontology add rule --applies-to`;
  `check_self` and the editor refuse a rule that could never be met. Tests: `tests/test_document_needs.py`
  (in-memory graph). `tests/test_health.py` (PostgreSQL) expectations were updated to the values the in-memory
  run gives but NOT run against a database. Sample corpus now reports V-001 and SYS-VETR as missing an SSDD.
- **Cockpit reworked for the SSDD/SRS split** (`cockpit/static/index.html` only; payload unchanged): Dashboard
  "Requirements" panel (`#reqstats`, `#flowtable`, `#flowloose`, `renderFlowDown`), captions and a "System
  requirements it states" column on the system-level tables, Graph: per-line column heads, `path.traced`
  curves with `is-rel` highlighting on select, `flowNote` on outline rows, tidier details (`HIDE`, `LABEL`),
  Ontology "Requirement levels" section. CHECKED IN A REAL BROWSER this time: google-chrome + Playwright are
  in the sandbox; a page with the sample corpus baked in was built with an in-memory graph (no database) and
  screenshotted on every tab, with older snapshots too, console clean. The live `/api/cockpit` path (FastAPI +
  PostgreSQL) was NOT run.
- **The software -> system link is `TRACES_TO`** (ontology v0.23). It was called `DERIVED_FROM` from v0.18 to
  v0.22 and was renamed back; same direction and rules. `Derived from:` on an attribute line is still read as
  `Traces to:` but is no longer documented. Cockpit headings: "Traces to system requirement", "Software
  requirements that trace to it", and "Source documents" for SOURCED_FROM. The crew `verified_by` tool returns
  `traces_to` / `traced_by`; `load_traceability` returns the count as `traces` (the `derived` key is gone). A
  database loaded while the link was `DERIVED_FROM` holds edges under that name until
  `python -m crew.main graph reload`.
- **System requirements come only from an SSDD; an SRS holds software requirements only** (ontology v0.17;
  this SUPERSEDES the `SYS-SRS-…` layout described in older bullets below). `requirement_classification.stated_in:
  {system: ssdd, software: srs}`: the document type decides `level` (`level_source: document`); the id marker,
  `Level:` line and wording are cross-checks (`level_expected`, `level_expected_by: id|stated|wording`). Ids:
  `SYS-SSDD-<code>-0NN`, `SW-SRS-<code>-0NN`. `traceability.read_requirements(..., doc_type=)`, `extract` reads
  SSDDs too, `level_of_document`, `stated_in`, `flow_links` (the (software, system) pairs, stated on EITHER
  `Traces to:` line; the edge is always software -> system), `parents_of(id, reqs)`, `without_parent(reqs,
  others)`. A system requirement is ALLOCATED_TO the SSDD's owner (System or Vehicle; ontology relationship
  widened; `TRACE_SUMMARY` SQL now includes System and Vehicle rows). `load_traceability(only=…)` re-reads the
  other documents' TRACES_TO / VERIFIES links that touch the reloaded ones. Review: SRS and SSDD share one
  block in `intake.review_document` (`requirements` with `parents` or `traced_by`, `without_parent`, wrong-
  document issues; an SSDD with no requirement lines gets `notes`, not an issue). `check_srs`: system
  requirement in a draft is an error; parents must be system requirements in the graph; returns `parents` and
  `system_requirements` (`srs.system_requirements_for`, also in `read_brief`). Samples: `SSDD-SUSP-001` §6
  (`SYS-SSDD-SUSP-040…044`; .docx/.doc/.md regenerated by `make_samples.py`), SRS-BRK/DCL software only
  (`SRS-BRK-001.doc` fixture regenerated), staged `SSDD-LTV-001` §7 (`SYS-SSDD-LTV-040…043`), reference draft
  software only. Corpus: 21 requirements (5 system, 16 software), 12 TRACES_TO, 3 SOURCED_FROM, graph 43
  vertices / 81 edges; five SRS-DCL requirements deliberately have no system requirement (SYS-VETR has no
  SSDD). PostgreSQL test expectations (`test_traceability`, `test_confidence`, `test_health` incl. chunk
  counts) updated to computed values, NOT run. Agents' behaviour with the new guidance NOT run.
- **Software requirements one level below system requirements** (ontology v0.16,
  `requirement_classification.order: [system, software]`): `traceability.level_above / tier / parents_of /
  without_parent`; Requirement vertices carry `tier` (1 system, 2 software). A software requirement whose
  `Traces to:` names no existing system requirement is a review issue (`without_parent`, per-requirement `tier`,
  `parents`), an error in `check_srs` (`flow-down`), a health check-4 finding, and listed in the Cockpit
  flow-down panel. Samples re-parented: every software requirement of SRS-BRK-001 / SRS-DCL-001 (new
  `SYS-SRS-DCL-042`) and of the reference draft (new `SYS-SRS-ENG-042`, `-043`) has a parent. Corpus: 23
  requirements (7 system, 16 software), 17 TRACES_TO, graph 45 vertices / 90 edges. Both levels are still
  ALLOCATED_TO the subsystem. PostgreSQL test expectations (`test_traceability`, `test_confidence`,
  `test_health`) updated to the computed counts but NOT run. Writing system requirements from an SSDD:
  checked by `tests/test_srs.py::test_system_requirements_are_written_from_the_design_descriptions` (vehicle
  and system level); the agents' drafting itself was not run.
- **DIDs for every reviewed document type**: `data/standards/DI-IPSC-81432|81434|81435|81436|81438|81439|81440.md`
  (SSDD, IRS, SDD, IDD, STP, STD, STR; 1994 issues, Distribution Statement A), PDFs in `docs/`, catalogued in
  `library.yaml` with SHA-256 and `document_type:`. Source: github.com/VCTLabs/MIL-STD-498 (the PDF versions
  have a text layer). `standards.extract_did / did_text / did_facts`, CLI `extract-did`; clause ids now allow
  `x`/`y` segments anywhere (`4.x.y.1`). `standards.for_document_type`, `outline_check`; `intake.review_document`
  returns `specification` (advice, never an issue); a2 task text and `standard_clause` for the review agents.
  NOT held: the 1999 revisions (…A; scans on everyspec, not reachable from the build sandbox). An ICD is
  compared with both IRS and IDD. No DID is held for the DBDD or SSS.
- **Interactive editing**: `python -m crew.main baseline edit` / `ontology edit` (`crew/interactive.py`,
  `tests/test_interactive.py`): menus and questions on plain `input()`, each change built as the argv of the
  existing command, run once with `--dry-run` (preview) and once for real after `y`. `Console(ask=, out=)` is
  injectable, which is how the tests drive sessions; they fail if a question is added, dropped or reordered.
  Not tried by a person at a real terminal (colour, line editing).
- **Ontology editor**: `python -m crew.main ontology show | check | add | set | remove` for values, attributes,
  document types, required-document rules and the word lists (`esamkit/ontology_edit.py`, `crew/ontology_admin.py`,
  `tests/test_ontology_edit.py`). Text edits (comments kept), refused when the ontology's own check or the
  baseline check would gain an error (`--force` for the latter); bumps `metadata.version`. `baseline.py` now
  copies every attribute of a system / subsystem / function onto its vertex (`_STRUCTURE`), not a fixed list, so
  an added attribute reaches the graph. Fixed on the way: `test_case_fields` had slipped under
  `requirement_classification` when that section was added; it is back under `placement` (no code read it).
  NOT run: a graph reload or the pipelines with an added document type / attribute against PostgreSQL.
- **Undo for both editors**: `baseline undo | history`, `ontology undo | history` (`esamkit/edit_history.py`).
  Each written change is recorded beside the file in `.history/<file name>/` (git-ignored, last 100: the file
  before, a SHA-256 of the file after). Undo restores the newest record only if the file still has that hash
  (else `--force`), and for the ontology only if the baseline gains no finding under the earlier ontology.
  `tests/test_edit_commands_on_disk.py` runs the real commands in subprocesses and re-reads the files.
- **Requirement → source document link**: a document on a `Traces to:` line (`SSDD-LTV-001 §4`) becomes a
  `SOURCED_FROM` edge Requirement → DesignArtifact with `sections` (ontology v0.14; `traceability.read_requirements`,
  `kept_links`, `sources_of`, `derived_from`; `load_traceability` returns `sourced` and `sources_not_in_graph`).
  `graph_admin.expected` uses the same `kept_links` rule. Shown by `verified_by` (also accepts a document id), the
  review (`derived_from` per requirement), health check 4 (cited but not in the baseline), `graph reload` and the
  Cockpit. Sample: `SRS-BRK-001.md` SYS-SRS-BRK-041/042 cite `SSDD-SUSP-001` and `ICD-BRK-001` (Word fixture
  `tests/fixtures/word/SRS-BRK-001.doc` regenerated). Tests: `tests/test_requirement_sources.py`. NOT run:
  PostgreSQL (the edge type is new but uses the generic edge table; `test_confidence` count updated to 81 unrun),
  the Cockpit in a browser (checked with a stub-DOM script), the drafting agent.
  `intake.source_outside` warns (brief check, SRS review, health check 4) when a system- or vehicle-level source is
  attached somewhere the subsystem is not under; documents of other subsystems and the vehicle's own never warn.
  Worked example of a vehicle-level link: `data/briefs/SRS-ENG-001.yaml` now lists `SSDD-LTV-001` (staged) and the
  reference draft has `SYS-SRS-ENG-041 … Traces to: SSDD-LTV-001 §2` with `SW-SRS-ENG-021` under it.
- **Every document type is reviewed via the inbox**: `intake._review_against_graph` (called by `review_document`)
  adds checks for all types (sections/text present, named tree ids and cited documents/requirements exist,
  requirements derived from the document still find their sections) and per-type facts for `icd`, `sdd`, `ssdd`,
  `stp`, `str`; `srs` and `std` keep their own reading. `a2_document_review` / `a2_approval_request` in
  `crew/config/tasks.yaml` say what to report for each. Tests: `tests/test_inbox_document_types.py` (one document
  per type through `receive` → `ontology_check` → `review_document`, four of them through `ingest` / `undo`, one as
  .docx). NOT run: the agents themselves, `crew.main inbox` end to end, PostgreSQL.
- **Editing an existing node**: `baseline set ID …` (`baseline_edit.set_entry`) changes a tree entry's name,
  attributes (`--set`, `--unset`), WBS code (descendants follow), id (interface and attachment references follow)
  or parent (`--in`, block moved and re-indented), and a document's name / `attached_to` / part (fields rewritten
  in place on its line). `baseline show ID` (`describe`). Requirements and test cases are refused with the reason
  (derived from documents). Same validation, history and undo as `add`. Interfaces have no command yet.
- **Search-store utility**: `python -m crew.main ingest status | reload [--only ID …] [--fresh] [--with-graph] |
  reset --yes` (`crew/ingest_admin.py`, `tests/test_ingest_admin.py` with an in-memory store and embedder). New
  store helpers `sources()`, `collection_model()`, `drop_collection()` in `vectorstores/pgvector_store.py`. NOT run
  against PostgreSQL or a real embedding model.
- **Graph utility**: `python -m crew.main graph status | reload | reset --yes` (`crew/graph_admin.py`,
  `tests/test_graph_admin.py` with an in-memory graph). Not yet run against PostgreSQL.
- **NOT verified in the session that wrote it** (no CrewAI, no database, no model endpoint there):
  1. `tests/test_crew_llm.py` and a real crew run with fallbacks: run `pytest -q tests/test_crew_llm.py`
     and `python -m crew.main env` in the crew venv first.
  2. The DB-backed tests (`test_intake.py` bench, pgvector, graph) against the changed ingest/intake.
  3. A `.doc` written by Microsoft Word itself. Fixtures are LibreOffice-written plus hand-built byte cases
     (8-bit pieces, out-of-order pieces). Try a few real ones: `python -m esamkit.readers file.doc`.
  4. A real vision model describing a real diagram.

### Session 2026-10-19 (afternoon): HTML edition of the SE User Manual

- `docs/ESAM_SE_User_Manual.html` is **generated** from `docs/ESAM_SE_User_Manual.md` by
  `docs/build_manual_html.py` (commit `2d702c7`). Edit the Markdown, then rerun
  `.venv/bin/python docs/build_manual_html.py`; never hand-edit the HTML.
- Self-contained: no CDN or web fonts, air-gap safe. Uses markdown-it-py from the venv.
  Same palette as `docs/how_esam_finds_answers.html`.
- Features: sidebar contents and scrollspy, `/` search, light/dark theme, `§N.M` text auto-linked
  (except `<DOC-ID> §N` and "Implementation §N"), tables reflow to labelled cards below 720 px.
- 10 interactive figures, keyed by section number in the `FIGURES` dict (a missing section
  prints a warning, not an error): 1.3 workflow, 2.2 rows, 2.3 chunking, 3 map of meaning
  (illustrative), 4.4 graph walk, 5.2 coverage and roll-up, 7.2 gap decision, 10.3 traceability,
  11.1 SwCI (Table V/VI from `data/standards/library.yaml`), 12.4 review pipeline, 12.9 cost.
  A shared "STD-BRK-001 loaded" toggle drives 5.2, 7.2 and 10.3.
- Figure data is **hard-coded in the script's JS** (baseline tree, requirement IDs, the STD's
  `Verifies:` lines, Table V). If the baseline or documents change, update those arrays too.
- Verified: all internal links resolve; no console errors on load; screenshots at 1400 px and 390 px.
  The buttons/toggles were not click-tested in a browser.
- Not pushed yet (`git push` from `esam/`).


---

## 1. Where things are

| What | Path |
|---|---|
| This project (its own git repo, branch `main`) | `/home/dev/Documents/kirahi/aidev/esam/` |
| Parent repo (CrewAI RTOS workflow) | `/home/dev/Documents/kirahi/aidev/`. `esam/` was added to its `.gitignore` (same pattern as `projects/`) |
| ESAM pilot design docs this follows | `aidev/ESAM_Pilot_Implementation_v1.0.md`, `ESAM_Phase0_Execution_Guide.md`, `ESAM_User_Guide_SE_PM.md` |
| The earlier quick-and-dirty script (reviewed, superseded) | GitHub `fordevices/vce5500maxchenproject` → `embeddings.py` (no local copy exists) |
| MIL-STD-881F Appendix G text used for WBS codes | `docs/reference/MIL-STD-881F_AppendixG_excerpt.txt` (G.3 table + G.4.2.1.x definitions) |

## 2. Credentials, databases, services

**There are no real secrets in this project.** Every credential below is a local,
learning-only default. Don't reuse any of them on the pilot.

| Thing | Host / port | User / password | Database | State right now |
|---|---|---|---|---|
| **Main local DB** (`docker-compose.yml`, image `pgvector/pgvector:pg16`, container `esam-postgres`) | `127.0.0.1:5433` | `esam_user` / `esam_local_only` | `esam_pilot` (lesson data) | **Running.** PostgreSQL 16.15, pgvector 0.8.7. Holds 28 chunks + the 20-vertex graph |
| ↳ test database (pytest) | same server | same | `esam_test` | Created by `tests/conftest.py`; tests never touch `esam_pilot` |
| ↳ its data volume | Docker named volume **`esam-pgdata`** | | | Exists. Survives `docker compose down`; deleted only by `down -v` or `docker volume rm esam-pgdata` |
| ↳ connection string (default in `esamkit/config.py`) | `postgresql://esam_user:esam_local_only@127.0.0.1:5433/esam_pilot` | | | |
| Host-installed Postgres 14 (apt) | n/a | n/a | n/a | **Removed 2026-10-18** (`apt purge` + `autoremove`; data cluster deleted). Docker is the only Postgres now. The `postgres` system user and group were also removed. |

Other access facts:

| | State |
|---|---|
| GitHub via **SSH** | ✅ works, authenticates as **`fordevices`**, so `git push` over `git@github.com:` will work |
| GitHub via **`gh` CLI** | ❌ keyring token invalid. Run `gh auth login -h github.com` if you want `gh` (not needed to push) |
| Git identity used for commits in this repo | `max-kirahi <smadhu@alumni.cmu.edu>` (global config) |
| OpenAI key | Copied from `aidev/.env` (`OPENAI_API_KEY`) into **`esam/.env`** as `ESAM_CHAT_API_KEY` (gitignored, mode 600). Never printed |
| Chat model for lesson 05 | **OpenAI `gpt-5.1`** (`https://api.openai.com/v1`), the same model as the pilot. Lesson 05 sends the synthetic documents to OpenAI |
| ⚠ `aidev/.env` line 2 | A bare value with no `NAME=`. Sourcing the file printed a Google API key into the 2026-10-18 session transcript. **Rotate that Google key and fix the line** |

## 3. What was built, and what's verified

```
esamkit/              config · factory · chunking · baseline loader · chat client
  embedders/          base · local_st (BGE, offline, CPU) · openai_compat
  vectorstores/       base (+ model-mismatch guard) · pgvector_store (HNSW)
  graphstores/        base · postgres_cte (recursive CTEs, pilot schema + unique-edge fix)
data/baseline/        vehicle_decomposition.yaml (synthetic, real 881F codes)
data/documents/       ICD-BRK-001, SDD-BRK-001, SRS-BRK-001, SDD-DCL-001, SRS-DCL-001
lessons/00_setup/     stage_model.py + air-gap transfer README
lessons/01_corpus/    README
lessons/02_embeddings/embeddings_by_hand.py
lessons/03_vector_store/ingest.py, search.py
lessons/04_graph/     load_graph.py, queries.py, README, gremlin_equivalents.md
lessons/05_hybrid/    hybrid.py
docker-compose.yml    local Postgres 16 + pgvector
```

| Component | Verified? | How |
|---|---|---|
| Baseline loader, chunker | ✅ | `tests/test_pure.py` |
| Graph store: all queries, idempotent load, message origins, gaps | ✅ | `tests/test_graph_store.py` + lesson 04 on PG 16 |
| `PgVectorStore`: ordering, scores, upsert/delete, column + metadata filters, model guard, name validation, HNSW used | ✅ | `tests/test_pgvector_store.py` + `EXPLAIN` |
| `LocalSentenceTransformerEmbedder`: 768-dim, normalized, deterministic, query instruction applied | ✅ | `tests/test_embedder.py` |
| `stage_model.py`: download, manifest, offline load | ✅ | 11 files / 439 MB, manifest OK |
| Lessons 02, 03, 04, 05 (dry run) | ✅ | Real output captured in each lesson README |
| `chat.py` (lesson 05 with a real model) | ✅ | GPT-5.1 answer captured in the lesson 05 README |
| `OpenAICompatEmbedder` | ❌ untested | No embeddings endpoint in use |
| Gremlin / Cypher in `gremlin_equivalents.md` | ❌ not executed | No server; marked as such in the file |

## 4. Resume checklist

Everything is installed. To pick up again:

```bash
cd /home/dev/Documents/kirahi/aidev/esam
source .venv/bin/activate
docker compose up -d --wait          # if the container isn't running (e.g. after a reboot)
pytest -q                            # expect 131 passed
```

To rebuild from scratch on another machine (needs ~1 GB of downloads), see the Quick start in
`README.md` and the air-gap bundle steps in `lessons/00_setup/README.md`.

## 5. Pending tasks (in order)

Done 2026-10-18: install, stage model, run lessons 02–05, lesson 02/03/05 READMEs, tests,
top-level README update; also turned on pgvector 0.8 iterative scans for filtered search.

1. ~~Push to GitHub~~ Done 2026-10-18: `git@github.com:fordevices/esam.git`, branch `main` tracks `origin/main`.
2. ~~Connect a chat model for lesson 05~~ Done: OpenAI gpt-5.1.
2a. **Rotate the Google API key exposed from `aidev/.env` line 2**, and fix that line.
3. **Optional:** an ONNX Runtime embedder (drops the ~200 MB torch dependency, so a smaller
   air-gap bundle); a `JanusGraphStore` running the Gremlin from lesson 04.
   (`dev/offline_test/` was deleted 2026-10-18 along with the host Postgres it relied on; `tests/` covers it.)
4. **Raise with the programme:** `ESAM_Pilot_Implementation_v1.0.md` §3.1 says *"No on-premises
   model weights"*, but a local embedder *is* model weights (~440 MB, MIT). Get an exception, or
   request an embeddings route on the IL5 API Gateway (then set `ESAM_EMBED_BACKEND=openai`).

### Known issue: intermittent "Illegal instruction" crash while embedding (2026-10-19)
About 1 run in 7, a run that embeds text (pytest, ingest) dies with `Fatal Python error: Illegal instruction`
(SIGILL, exit 132). Caught with a traceback on 2026-10-19: it happens **inside torch's GELU activation while
the BGE model embeds** (`esamkit/embedders/local_st.py` → sentence-transformers → BERT layer).

Cause, as far as diagnosed: this laptop's CPU is an **Intel i5-3320M (Ivy Bridge, 2012): AVX but no AVX2/FMA**.
torch 2.14.1's own dispatch is already at `DEFAULT` (safe), so the bad instruction most likely comes from a
bundled math library (MKL or oneDNN) choosing an AVX2 code path at run time. Not seen on any other step.
The pilot VMs are modern CPUs, so this is a learning-machine issue, not a pilot risk.

To try (one at a time, ~10 pytest runs each to judge): `export MKL_ENABLE_INSTRUCTIONS=AVX`;
`export DNNL_MAX_CPU_ISA=AVX`; `torch.set_num_threads(1)` in the embedder; or the planned ONNX Runtime
embedder (no torch at all). If a run crashes, just re-run it: no data is left half-written (ingest replaces
a document's chunks; tests use their own database).

## 6. Decisions made this session (don't re-litigate)

| Decision | Why |
|---|---|
| Folder/project name **`esam`** | Matches the ESAM docs ("emam" was a typo) |
| Example: **Brake Control ECU (RTOS) + Driver Digital Cluster (Linux)**, military light tactical vehicle "SYNTH-LTV", linked by J1939 **EBC1 (PGN 61441)** | Hard vs. soft real-time contrast, plus a real cross-system interface for graph questions |
| WBS: brakes → **1.1.1.5 Suspension/Steering** (G.4.2.1.5a); cluster + CAN backbone → **1.1.1.6 Vehicle Electronics** (G.4.2.1.6b,c); engine → **1.1.1.7** | Verified against the 881F text (excerpt in `docs/reference/`) |
| **PostgreSQL + pgvector only, ChromaDB removed** | Matches the pilot. Postgres runs in Docker to avoid the host-install problems you had before |
| Host port **5433**, named volume `esam-pgdata` | Never clashes with the host Postgres; data persists |
| Embeddings: **local `BAAI/bge-base-en-v1.5`, 768-dim, CPU, loaded from `models/` with HF offline mode forced** | Pilot gateway has chat but no embeddings; air-gapped |
| Correct BGE usage: instruction prefix on **queries only** | The old script used E5-style `query:`/`passage:` prefixes |
| Graph = pilot schema (`graph_vertices`/`graph_edges`) + **recursive CTEs**; Gremlin shown as the JanusGraph future; **no Neo4j** | Pilot doc: Neo4j not allowed (IT constraint) |
| Every backend behind an interface + `factory.py` | You asked for everything to be modular |

## 7. Fixes over the earlier `embeddings.py` (for reference)

1. Wrong BGE prefixes → correct query instruction only.
2. Downloads model at runtime → local folder plus forced offline mode.
3. `ON CONFLICT DO NOTHING` with no unique edge constraint (every re-run duplicated edges) → unique index plus upsert.
4. IVFFlat index built on an empty table (bad recall, can return < k rows) → HNSW.
5. Hard-coded 768 dimensions, model not recorded → dimension from the model, plus a model-mismatch guard.
6. Invented subsystem WBS codes (`"<system>.sub"`) → derived by graph hop.
7. Doc↔artifact link guessed from file names → explicit `file:` in the baseline.
8. Graph "queries" were Python loops over a JSON copy → real recursive CTEs.
9. Missing documents folder crashed the run log; same-name files in subfolders overwrote each other; default password in code → all fixed.
