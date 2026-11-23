"""
Crew tools. Each wraps a tested esamkit function: agents never write SQL,
open a database connection or see a secret.

Each tool records its own use (duration, success) in the run's usage ledger.
A tool is given to agents only if the environment check enabled it
(esamkit.environment.capabilities).
"""

import json
import time
from pathlib import Path
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field, PrivateAttr

from esamkit.ontology import part_sets
from esamkit.coverage import document_needs
from esamkit.traceability import derived_from, level_of_id, sources_of
from esamkit.usage import UsageLedger


class TrackedTool(BaseTool):
    """A tool that writes one usage row per call. Subclasses implement `_call`."""

    _ledger: UsageLedger | None = PrivateAttr(default=None)
    _agent: str = PrivateAttr(default="")

    def bind(self, ledger: UsageLedger, agent: str = "") -> "TrackedTool":
        self._ledger, self._agent = ledger, agent
        return self

    def _call(self, **kwargs: Any) -> str:
        raise NotImplementedError

    def _run(self, **kwargs: Any) -> str:
        t, ok = time.perf_counter(), True
        try:
            return self._call(**kwargs)
        except Exception as e:      # the agent gets the reason; the run carries on
            ok = False
            return f"TOOL ERROR ({self.name}): {type(e).__name__}: {e}"
        finally:
            if self._ledger:
                self._ledger.record("tool", tool=self.name, agent=self._agent, ok=ok,
                                    duration_ms=round((time.perf_counter() - t) * 1000),
                                    detail={k: str(v)[:200] for k, v in kwargs.items()})


class InspectEnvironmentTool(TrackedTool):
    name: str = "inspect_environment"
    description: str = (
        "Probe the configured ESAM environment: host, files, database, vector store, graph, "
        "embedding model, LLM endpoints and CrewAI. Returns each probe's status and detail, and "
        "which crew tools are enabled. Takes no input.")
    _report: dict | None = PrivateAttr(default=None)

    def preset(self, report: dict) -> "InspectEnvironmentTool":
        """Use a report the runner already made (so the agent and the runner see the same probes)."""
        self._report = report
        return self

    def _call(self, **kwargs: Any) -> str:
        from esamkit.environment import inspect

        rep = self._report or inspect()
        return json.dumps({"profile": rep["profile"], "probes": rep["probes"],
                           "capabilities": rep["capabilities"], "limits": rep["limits"]}, indent=1, default=str)


# ── Pipeline A and the interactive mode ─────────────────────────────────────
#
# Tools share one Workbench per run: the settings and stores (opened once)
# and, for an intake run, the incoming document and the run folder. An agent
# never passes a file path or a database name.

class Workbench:
    def __init__(self, settings, run_folder=None, state: dict | None = None):
        self.s, self.folder, self.state = settings, run_folder, state if state is not None else {}
        self._graph = self._emb = self._store = None

    @property
    def graph(self):
        if self._graph is None:
            from esamkit.factory import get_graph_store
            self._graph = get_graph_store(self.s)
        return self._graph

    @property
    def emb(self):
        if self._emb is None:
            from esamkit.factory import get_embedder
            self._emb = get_embedder(self.s)
        return self._emb

    @property
    def store(self):
        if self._store is None:
            from esamkit.factory import get_vector_store
            self._store = get_vector_store(self.emb, self.s)
        return self._store

    @property
    def onto(self):
        from esamkit.ontology import load_ontology
        return load_ontology(self.s.ontology_yaml)

    def document_text(self) -> str:
        return (self.folder / self.state["document"]).read_text()

    def save(self) -> None:
        (self.folder / "state.json").write_text(json.dumps(self.state, indent=1, default=str))


# The tool running now and its run folder: a result too long for a model is cut for the agent and kept whole there.
_NOW: dict = {"tool": "", "folder": None, "n": 0}


def _dump(obj) -> str:
    """A tool's result as the agent reads it: JSON, with long lists cut (esamkit/compact.py). When
    anything was cut, the whole result is written to the run folder and the cut lists say where."""
    from esamkit.compact import for_agent
    folder = _NOW["folder"]
    name = f"tool_{_NOW['tool'] or 'result'}_{_NOW['n']}.json"
    compact, cut = for_agent(obj, where=str(Path(folder) / name) if folder else "")
    if cut and folder:
        try:
            (Path(folder) / name).write_text(json.dumps(obj, indent=1, default=str, ensure_ascii=False))
        except OSError:
            pass
    return json.dumps(compact, indent=1, default=str, ensure_ascii=False)


class WorkbenchTool(TrackedTool):
    _wb: Workbench | None = PrivateAttr(default=None)

    needs_document: bool = False

    def on(self, wb: Workbench) -> "WorkbenchTool":
        self._wb = wb
        return self

    def _run(self, **kwargs: Any) -> str:
        _NOW.update(tool=self.name, folder=self._wb.folder if self._wb else None, n=_NOW["n"] + 1)
        if self.needs_document and not (self._wb and self._wb.folder and self._wb.state.get("entry")):
            return f"{self.name} works only inside an intake run (python -m crew.main review <file>)."
        return super()._run(**kwargs)


class TermInput(BaseModel):
    term: str = Field(..., description="A document type (std, 'test description'), class, attribute, value set, relationship or rule word")


class OntologyLookupTool(WorkbenchTool):
    name: str = "ontology_lookup"
    description: str = ("Look a term up in the ESAM ontology: document types (with their MIL-STD-498 name and "
                        "synonyms), classes and attributes, value sets, relationships, and the rules that require it.")
    args_schema: type[BaseModel] = TermInput

    def _call(self, term: str, **_) -> str:
        o, q = self._wb.onto, term.strip().lower()
        hit = lambda k, v: q in k.lower() or q in json.dumps(v, default=str).lower()  # noqa: E731
        out = {"document_types": {k: v for k, v in o.document_types.items() if hit(k, v)},
               "classes": {k: v for k, v in o.classes.items() if q in k.lower()},
               "value_sets": {k: v for k, v in o.value_sets.items() if hit(k, v)},
               "relationships": {k: v for k, v in o.relationships.items() if q in k.lower()},
               "rules": [r for r in o.rules.get("required_documents", []) if hit("", r)]}
        out = {k: v for k, v in out.items() if v}
        return _dump(out) if out else f"Nothing in the ontology matches {term!r}."


class QueryInput(BaseModel):
    query: str = Field(..., description="ONE fact to look for, as a short phrase in the document's own words "
                                        "(about 3-8 words, e.g. 'seat height of the classroom desk'), not the whole question")
    artifact_id: str = Field("", description="Optional: search inside one document only, e.g. SRS-BRK-001")


class SearchDocumentsTool(WorkbenchTool):
    name: str = "search_documents"
    description: str = ("Semantic search over the ingested documents: it matches meaning, one passage at a time. "
                        "Search for one fact per call, in a short phrase; for a question with several parts, make "
                        "one call per part. A long question matches summaries (abstracts, introductions), not the "
                        "passage with the figure. An exact number or id matches no better than its topic, so search "
                        "for what the number measures. It always returns its nearest chunks, even when the answer "
                        "is not in the documents: read the text, and report the fact as missing if no chunk states "
                        "it. Returns the best chunks with their document id, chunk number, score and text. Cite the "
                        "document id.")
    args_schema: type[BaseModel] = QueryInput

    def _call(self, query: str, artifact_id: str = "", **_) -> str:
        wb = self._wb
        hits = wb.store.search(wb.emb.embed_query(query), k=5, where={"artifact_id": artifact_id} if artifact_id else None)
        return _dump([{"document": h.chunk.artifact_id, "chunk": h.chunk.chunk_index, "score": round(h.score, 3),
                       "text": h.chunk.text[:900]} for h in hits]) if hits else "No matching chunks."


class EntityInput(BaseModel):
    entity_id: str = Field(..., description="A graph id: subsystem (SUB-BRK-ECU), system, document (SRS-BRK-001), requirement or test case")
    direction: str = Field("impact", description="up (what contains it), down (what it contains) or impact (who consumes what it sends)")


class WalkGraphTool(WorkbenchTool):
    name: str = "walk_graph"
    description: str = "Walk the baseline graph from one entity: up the tree, down the tree, or along interfaces (impact)."
    args_schema: type[BaseModel] = EntityInput

    def _call(self, entity_id: str, direction: str = "impact", **_) -> str:
        g = self._wb.graph
        fn = {"up": g.ancestors, "down": g.descendants, "impact": g.impact}.get(direction)
        if fn is None:
            return "direction must be up, down or impact"
        rows = fn(entity_id)
        return _dump(rows[:60]) if rows else f"{entity_id}: nothing found {direction} (is the id right?)"


class SubsystemInput(BaseModel):
    subsystem_id: str = Field(..., description="Subsystem id, e.g. SUB-BRK-ECU (or a system or vehicle id)")


class CheckCoverageTool(WorkbenchTool):
    name: str = "check_coverage"
    description: str = ("Which documents the ontology's rules require for a subsystem, and which are present "
                        "or MISSING; plus its requirements with no verifying test case. Also takes a system or "
                        "vehicle id (SYS-PWR, V-001): the documents its rules require and whether it has them, "
                        "is covered by one on what it is part of, or lacks them.")
    args_schema: type[BaseModel] = SubsystemInput

    def _call(self, subsystem_id: str, **_) -> str:
        wb = self._wb
        snap = wb.graph.snapshot()
        V = {v["eid"]: v for v in snap["vertices"]}
        sub = V.get(subsystem_id)
        if sub and sub["label"] != "Subsystem":  # a system or variant: what its own rules ask for
            entry = document_needs(snap, wb.onto).get(subsystem_id)
            if entry is None:
                return f"No rule of the ontology requires documents of a {sub['label']} ({subsystem_id})."
            return _dump({"entry": subsystem_id, "class": entry["class"], "name": entry["name"],
                          "required": {t: {"present": (r["documents"] or "MISSING") if not r["covered_by"] or r["documents"]
                                           else f"covered by {', '.join(c['document'] + ' on ' + c['on'] for c in r['covered_by'])}",
                                           "why": r["why"]} for t, r in entry["required"].items()}})
        if not sub:
            return f"{subsystem_id} is not a subsystem, system or vehicle in the graph."
        linked = any(subsystem_id in (e["from_eid"], e["to_eid"]) for e in snap["edges"] if e["type"] == "INTERFACES_WITH")
        have: dict[str, list] = {}  # an entry may have several documents of one type
        for e in snap["edges"]:
            if e["type"] == "HAS_ARTIFACT" and e["from_eid"] == subsystem_id:
                p = V[e["to_eid"]]["props"]
                have.setdefault(p.get("artifact_type"), []).append(
                    f"{e['to_eid']} (part {p['part']})" if p.get("part") else e["to_eid"])
        incomplete = {ps["type"]: ps["missing"] for ps in part_sets(
            [{"id": e["to_eid"], "type": V[e["to_eid"]]["props"].get("artifact_type"), "attached_to": subsystem_id,
              "part": V[e["to_eid"]]["props"].get("part")}
             for e in snap["edges"] if e["type"] == "HAS_ARTIFACT" and e["from_eid"] == subsystem_id]) if ps["missing"]}
        req = wb.onto.required_documents(sub["props"], linked)
        return _dump({"subsystem": subsystem_id, "name": sub["props"].get("name"),
                      "safety_critical": sub["props"].get("safety_critical"),
                      "required": {t: {"present": (sorted(have[t])[0] if len(have[t]) == 1 else sorted(have[t]))
                                              if have.get(t) else "MISSING",
                                              **({"parts_missing": incomplete[t]} if t in incomplete else {}),
                                              "why": why} for t, why in req.items()},
                      "untested_requirements": [r["eid"] for r in wb.graph.untested_requirements()
                                                if r["subsystem"] == subsystem_id]})


class RequirementInput(BaseModel):
    requirement_id: str = Field(..., description="Requirement id: SYS-SSDD-SUSP-040 (a system requirement, stated in an SSDD), SW-SRS-BRK-011 (a software requirement, stated in an SRS). Or a document id (SSDD-SUSP-001) to list the requirements derived from it")


class VerifiedByTool(WorkbenchTool):
    name: str = "verified_by"
    description: str = ("The requirement's text, its level (system or software), the test cases that verify it "
                        "(none = untested), and its trace: the system requirements it traces to, the "
                        "software requirements that trace to it, and the documents it was derived from "
                        "(e.g. a system or variant SSDD section). Given a DOCUMENT id instead (SSDD-LTV-001), "
                        "the requirements derived from that document and the subsystem each is allocated to.")
    args_schema: type[BaseModel] = RequirementInput

    def _call(self, requirement_id: str, **_) -> str:
        g = self._wb.graph
        req = next((v for v in g.snapshot()["vertices"] if v["eid"] == requirement_id and v["label"] == "Requirement"), None)
        doc = next((v for v in g.snapshot()["vertices"] if v["eid"] == requirement_id and v["label"] == "DesignArtifact"), None)
        if doc:  # a document id: the requirements derived from it
            found = derived_from(g.snapshot(), requirement_id)
            return _dump({"document": requirement_id, "name": doc["props"].get("name"), "type": doc["props"].get("artifact_type"),
                          "requirements_derived_from_it": found,
                          "note": None if found else "no requirement names this document on its Traces to: line"})
        if not req:
            return f"{requirement_id} is not a requirement in the graph."
        edges = [e for e in g.snapshot()["edges"] if e["type"] == "TRACES_TO"]
        return _dump({"requirement": requirement_id, "level": req["props"].get("level") or level_of_id(requirement_id) or "system",
                      "level_decided_by": req["props"].get("level_source"),
                      "text": req["props"].get("text"), "allocated_to": req["props"].get("subsystem"),
                      "document": req["props"].get("source_artifact"), "verified_by": g.verified_by(requirement_id),
                      # TRACES_TO links run software -> system
                      "traces_to": sorted(e["to_eid"] for e in edges if e["from_eid"] == requirement_id),
                      "traced_by": sorted(e["from_eid"] for e in edges if e["to_eid"] == requirement_id),
                      # the documents on its Traces to: line
                      "derived_from_documents": sources_of(g.snapshot(), requirement_id)})


def health_summary(rep: dict) -> dict:
    return {"blocked": rep["blocked"], "checks": [
        {"id": c["id"], "title": c["title"], "status": c["status"], "findings": len(c["findings"]),
         "safety_critical_findings": [f"{f['where']}: {f['message']}" for f in c["findings"] if f["critical"]]}
        for c in rep["checks"]],
        "rollup": next(c for c in rep["checks"] if c["id"] == 6)["rollup"]}


class HealthReportTool(WorkbenchTool):
    name: str = "health_report"
    description: str = ("The baseline health report now: six checks (required documents, interfaces, awaiting "
                        "review, traceability, integrity, roll-up). Only integrity blocks approval. Takes no input.")

    def _call(self, **_) -> str:
        from esamkit.health import report_for
        return _dump(health_summary(report_for(self._wb.graph, self._wb.s)))


class OntologyCheckTool(WorkbenchTool):
    needs_document: bool = True
    name: str = "ontology_check"
    description: str = ("Check the incoming document against the ontology: what it says it is (id, type, "
                        "revision, subsystem), the findings adding it to the baseline would introduce, whether "
                        "the rules require it, and whether it replaces an earlier revision. Takes no input.")

    def _call(self, **_) -> str:
        from esamkit.intake import ontology_check
        wb = self._wb
        res = ontology_check(wb.onto, wb.s.baseline_yaml, wb.state["entry"])
        wb.state["ontology"] = res
        wb.save()
        return _dump(res)


class ReviewDocumentTool(WorkbenchTool):
    needs_document: bool = True
    name: str = "review_document"
    description: str = ("Read the incoming document deterministically: its sections and chunk count; for a test "
                        "description every test case with its method, pass criteria and the TEXT of each "
                        "requirement it verifies; for an SRS every requirement; for an ICD the owner's interfaces in the "
                        "baseline and whether the text defines them; for an SDD the subsystem's functions and "
                        "requirements it mentions; for an SSDD the systems and subsystems under its owner that it "
                        "covers; for an STP the requirements it plans to test; for an STR the result per test case "
                        "and the requirements with a failed test. For every type: what it names that is not in "
                        "the baseline, the requirements already derived from it, and (specification) the paragraphs the "
                        "type's data item description gives such a document beside the headings this one has. "
                        "Lists the issues found. If the "
                        "document arrived as a Word file or a picture, also how it was converted to markdown, "
                        "every picture with its description, and what the SE must check against the original; and, "
                        "when its diagrams were analysed for the vehicle baseline, the systems and subsystems they "
                        "show that the baseline lacks (baseline_from_diagrams). "
                        "Takes no input.")

    def _call(self, **_) -> str:
        from esamkit.intake import review_document
        wb = self._wb
        from esamkit.compact import review_for_agent
        res = review_document(wb.document_text(), wb.state["entry"], wb.graph, wb.s)
        wb.state["review"] = res                # whole, for the steps that follow; the agent reads the compact form
        wb.save()
        if wb.folder:
            (Path(wb.folder) / "review.json").write_text(json.dumps(res, indent=1, default=str, ensure_ascii=False))
        res = review_for_agent(res, where=str(Path(wb.folder) / "review.json") if wb.folder else "")
        extra = {}
        rc = wb.state.get("requirement_conversion") or {}
        if rc.get("summary"):                 # some of the requirements reviewed here were converted by ESAM
            extra["requirements_converted_to_esam_form"] = {
                "count": len(rc.get("converted") or []), "what_was_done": rc["summary"],
                "converted_ids": [c["id"] for c in rc.get("converted") or []][:40],
                "to_check": [{"id": c["id"], "why": c["look_at"]} for c in rc.get("converted") or [] if c["look_at"]][:20]}
        db = wb.state.get("diagram_baseline")
        if db:                                # the diagrams were analysed for systems and subsystems
            prop = db.get("proposal") or {}
            extra["baseline_from_diagrams"] = {
                "mode": db["mode"], "added_on_approval": bool(db.get("apply")), "summary": db.get("summary") or [],
                "additions": [{k: a.get(k) for k in ("class", "id", "name", "parent", "from", "needs", "evidence")}
                              for a in prop.get("additions") or []],
                "already_present": prop.get("already_present") or [], "not_added": prop.get("not_added") or []}
        if wb.state.get("conversion"):       # a Word or picture source: what the SE must check by eye
            from esamkit.intake import conversion_attention
            return _dump({**res, **extra, "converted_from": wb.state["conversion"]["from"],
                          "conversion": wb.state["conversion"],
                          "conversion_attention": conversion_attention(wb.state["conversion"])})
        return _dump({**res, **extra})


class IngestDocumentTool(WorkbenchTool):
    needs_document: bool = True
    name: str = "ingest_document"
    description: str = ("Ingest the incoming document: add it to the baseline, store its chunks, reload the graph. "
                        "Works only after an SE approved this run. Takes no input.")

    def _call(self, **_) -> str:
        from esamkit.health import report_for
        from esamkit.intake import IngestRefused, ingest, ontology_check, review_document

        wb = self._wb
        if (wb.folder / "manifest.json").exists():
            return "Already ingested in this run:\n" + (wb.folder / "manifest.json").read_text()
        if (wb.state.get("approval") or {}).get("decision") != "approved":
            return "REFUSED: no SE approval recorded for this run. Ingestion needs `python -m crew.main approve <run>`."
        oc = ontology_check(wb.onto, wb.s.baseline_yaml, wb.state["entry"])   # the baseline may have moved on
        if not oc["ok"]:
            return "REFUSED: the ontology check now fails:\n" + _dump(oc["findings"])
        wb.state["health_before"] = report_for(wb.graph, wb.s)
        wb.state["review"] = review_document(wb.document_text(), wb.state["entry"], wb.graph, wb.s)
        original = wb.folder / wb.state["original"] if wb.state.get("original") else None
        proposal = None
        db = wb.state.get("diagram_baseline") or {}
        if db.get("apply") and original is not None:
            # Made again against the baseline as it is now; an unchanged picture's answer comes from the cache.
            from esamkit.diagram_baseline import for_document
            from esamkit.readers import convert
            proposal = for_document(convert(original, wb.s, diagrams=False).pictures, wb.s, wb.state["entry"]["id"], wb.onto)
            approved = set((wb.state.get("approval") or {}).get("baseline_additions_approved") or [])
            proposal["additions"] = [a for a in proposal["additions"] if a["id"] in approved]   # only what the SE saw
        try:
            manifest = ingest(wb.folder / wb.state["document"], wb.state["entry"], wb.emb, wb.store, wb.graph,
                              wb.folder / "replaced", wb.s, original=original, baseline_proposal=proposal)
        except IngestRefused as e:          # undone already: the baseline, the files and the stores are as before
            wb.state["ingest_refusal"] = {"reason": e.reason, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), **e.undone}
            wb.save()
            return f"REFUSED: {e}"
        (wb.folder / "manifest.json").write_text(_dump(manifest))
        wb.state["state"] = "ingested"
        wb.save()
        return _dump(manifest)


class VerifyIngestionTool(WorkbenchTool):
    needs_document: bool = True
    name: str = "verify_ingestion"
    description: str = ("Verify the ingest deterministically, as two separate results. 'ingestion': is the document in "
                        "(chunks stored, attached in the graph, its test cases / requirements and VERIFIES links present, "
                        "search finds it). 'health': is the baseline healthy with it in (the integrity check, and the "
                        "health findings this ingest closed and opened). 'summary' states both. Takes no input.")

    def _call(self, **_) -> str:
        from esamkit.health import report_for
        from esamkit.intake import verification_state, verification_summary, verify_ingestion

        wb = self._wb
        if not (wb.folder / "manifest.json").exists():
            return "Nothing to verify: the document has not been ingested in this run."
        manifest = json.loads((wb.folder / "manifest.json").read_text())
        after = report_for(wb.graph, wb.s)
        res = verify_ingestion(wb.state["entry"], wb.state["review"], manifest, wb.emb, wb.store, wb.graph, after, wb.s,
                               health_before=wb.state["health_before"])
        res = {"summary": verification_summary(res, wb.state["entry"]["id"]), **res}
        wb.state.update(verification=res, health_after=after, state=verification_state(res))
        wb.save()
        return _dump(res)


TOOLS = {t.model_fields["name"].default: t for t in (
    OntologyLookupTool, SearchDocumentsTool, WalkGraphTool, CheckCoverageTool, VerifiedByTool,
    HealthReportTool, OntologyCheckTool, ReviewDocumentTool, IngestDocumentTool, VerifyIngestionTool)}


# ── Pipeline B: SRS authoring ───────────────────────────────────────────
#
# The brief and the draft live in the run folder; the agent passes text, never
# paths. Every save is checked at once, so the author sees the findings first.

def _authoring(wb: Workbench):
    """(brief, assessment, library, ontology) for this run, computed once."""
    from esamkit.srs import check_brief, load_brief
    from esamkit.standards import default_library
    if "_authoring" not in wb.__dict__:
        brief = load_brief(Path(wb.state["brief"]))
        lib = default_library()
        wb.__dict__["_authoring"] = (brief, check_brief(brief, lib, wb.onto, wb.s), lib, wb.onto)
    return wb.__dict__["_authoring"]


class AuthoringTool(WorkbenchTool):
    def _run(self, **kwargs: Any) -> str:
        if not (self._wb and self._wb.folder and self._wb.state.get("brief")):
            return f"{self.name} works only inside an authoring run (python -m crew.main author <brief.yaml>)."
        return super()._run(**kwargs)


class ReadBriefTool(AuthoringTool):
    name: str = "read_brief"
    description: str = ("The SE's authoring brief, checked: the document to write, its sources, and each "
                        "safety-significant function (SSF) with the SwCI MIL-STD-882E Table V gives it, the level of "
                        "rigor that SwCI requires, and the findings on the brief. Also system_requirements: the "
                        "system requirements the SSDDs in the graph state (those of what this subsystem is part of "
                        "first), which are the only ones a software requirement of the SRS may sit under. Takes no input.")

    def _call(self, **_) -> str:
        from esamkit.srs import system_requirements_for
        brief, a, _, _ = _authoring(self._wb)
        return _dump({"brief": {k: v for k, v in brief.items() if not k.startswith("_")}, "assessment": a,
                      "system_requirements": system_requirements_for(self._wb.graph, a["document"]["attached_to"])})


class DocInput(BaseModel):
    document_id: str = Field(..., description="A source document id from the brief, e.g. ICD-ENG-001")


class ReadSourceTool(AuthoringTool):
    name: str = "read_source"
    description: str = "The full text of a source document the brief names, with where it was read from."

    args_schema: type[BaseModel] = DocInput

    def _call(self, document_id: str, **_) -> str:
        from esamkit.srs import source_text
        got = source_text(_authoring(self._wb)[0], document_id, self._wb.s)
        return f"[{document_id}, from {got[1]}]\n\n{got[0]}" if got else f"{document_id} is not a source of this brief."


class CitationInput(BaseModel):
    citation: str = Field(..., description="'<standard> <clause>', e.g. 'MIL-STD-882E 4.4.2', 'MIL-STD-882E B.2.2.5a', "
                                           "'MIL-STD-882E Table V', 'DI-IPSC-81433A 3.7', 'DI-IPSC-81439 4.x.y.4'")


class StandardClauseTool(WorkbenchTool):
    name: str = "standard_clause"
    description: str = ("The exact text of one clause from the standards library, or why the citation does not exist. "
                        "Cite only clauses this tool returns.")
    args_schema: type[BaseModel] = CitationInput

    def _call(self, citation: str, **_) -> str:
        from esamkit.standards import default_library
        r = default_library().resolve(citation)
        return f"{r['standard']} {r['clause']} {r['title']}\n\n{r['text']}" if r["ok"] else f"NOT IN THE LIBRARY: {r['reason']}"


class TermsInput(BaseModel):
    term: str = Field(..., description="Words to find in clause titles and text, e.g. 'safety-critical' or 'qualification'")


class SearchStandardsTool(WorkbenchTool):
    name: str = "search_standards"
    description: str = ("Find clauses in the standards library (MIL-STD-882E extract; the MIL-STD-498 data item "
                        "descriptions for SRS, SDD, SSDD, IRS, IDD, STP, STD, STR) containing all the words.")
    args_schema: type[BaseModel] = TermsInput

    def _call(self, term: str, **_) -> str:
        from esamkit.standards import default_library
        hits = default_library().search(term)
        return _dump(hits) if hits else f"No clause contains all of: {term}"


class DraftInput(BaseModel):
    markdown: str = Field(..., description="The COMPLETE SRS in markdown (it replaces the previous draft)")


def _lint_summary(res: dict) -> dict:
    return {"ok": res["ok"], "errors": res["errors"], "warnings": res["warnings"],
            "findings": [f"{f['level'].upper()} [{f['rule']}] {f['where']}: {f['message']}" + (f" (basis: {f['basis']})" if f["basis"] else "")
                         for f in res["findings"]],
            "requirements": len(res["requirements"])}


class SaveDraftTool(AuthoringTool):
    name: str = "save_draft"
    description: str = ("Save the complete SRS draft and lint it at once against DI-IPSC-81433A, the ontology, the brief, "
                        "the sources, the graph and the standards library. Returns every finding; fix the errors and save again.")
    args_schema: type[BaseModel] = DraftInput

    def _call(self, markdown: str, **_) -> str:
        from esamkit.srs import check_srs
        wb = self._wb
        brief, a, lib, onto = _authoring(wb)
        (wb.folder / "draft.md").write_text(markdown)
        res = check_srs(markdown, brief, a, wb.graph, lib, onto, wb.s)
        wb.state.setdefault("saves", []).append({"by": self._agent, "errors": res["errors"], "warnings": res["warnings"],
                                                 "sha": res["draft_sha"]})
        wb.save()
        return _dump(_lint_summary(res))


class CheckDraftTool(AuthoringTool):
    name: str = "check_draft"
    description: str = "Lint the current saved draft again and return every finding and every requirement with its attributes. Takes no input."

    def _call(self, **_) -> str:
        from esamkit.srs import check_srs
        wb = self._wb
        if not (wb.folder / "draft.md").exists():
            return "No draft saved yet."
        brief, a, lib, onto = _authoring(wb)
        res = check_srs((wb.folder / "draft.md").read_text(), brief, a, wb.graph, lib, onto, wb.s)
        return _dump({**_lint_summary(res), "requirements": res["requirements"]})


class BuildEvidencePackTool(AuthoringTool):
    name: str = "build_evidence_pack"
    description: str = ("Build the certification evidence pack from the current draft: compliance matrix, traceability "
                        "matrix, lint report and an index with provenance, in work/drafts/. Takes no input.")

    def _call(self, **_) -> str:
        wb = self._wb
        if not (wb.folder / "draft.md").exists():
            return "No draft saved yet."
        files = build_pack(wb)
        return _dump({"files": files, "lint": wb.state["final_lint"]})


def build_pack(wb: Workbench) -> dict:
    """The evidence pack for the run's current draft (also called by the runner at the end)."""
    from esamkit.srs import check_srs, evidence_pack, now
    brief, a, lib, onto = _authoring(wb)
    text = (wb.folder / "draft.md").read_text()
    lint = check_srs(text, brief, a, wb.graph, lib, onto, wb.s)
    files = evidence_pack(text, brief, a, lint, lib, Path(wb.state["drafts"]),
                          {"run_id": wb.state["run_id"], "environment": wb.state["environment"],
                           "model": wb.state.get("model", ""), "generated": now()})
    wb.state.update(final_lint={"errors": lint["errors"], "warnings": lint["warnings"], "sha": lint["draft_sha"]},
                    evidence_pack=files)
    wb.save()
    return files


TOOLS.update({t.model_fields["name"].default: t for t in (
    ReadBriefTool, ReadSourceTool, StandardClauseTool, SearchStandardsTool, SaveDraftTool, CheckDraftTool,
    BuildEvidencePackTool)})
