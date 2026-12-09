"""An ingest that fails part-way leaves nothing behind (esamkit.intake.ingest): the baseline YAML, the
documents folder and the stores are as they were, and the document is not in the baseline. A run whose
ingest was refused can be approved again. No database: the stores are stand-ins."""

import json
import shutil
from dataclasses import replace

import pytest

from esamkit import intake, runs
from esamkit.config import PROJECT_ROOT, settings
from esamkit.intake import ORIGINALS, IngestRefused, ingest
from esamkit.llm import EndpointError
from test_intake_formats import ENTRY, LOCAL, STAGED, WORD, Emb, Store

OLD_SRS = {"id": "SRS-BRK-001", "name": "Brake Control ECU Software Requirements Specification", "type": "srs",
           "revision": "B", "attached_to": "SUB-BRK-ECU", "file": "SRS-BRK-001.md"}


class Refusing(Emb):
    def embed_documents(self, texts):
        raise EndpointError("http://e/v1/embeddings", 400, "Bad request: max input length is 8192 tokens")


class Graph:
    def __init__(self):
        self.reloads = 0


@pytest.fixture
def bench(tmp_path, monkeypatch):
    docs = tmp_path / "documents"
    shutil.copytree(settings.documents_dir, docs)
    shutil.copy2(settings.baseline_yaml, tmp_path / "baseline.yaml")
    graph = Graph()

    def reload(g, s):
        g.reloads += 1
        return {"reloaded": True}
    monkeypatch.setattr(intake, "reload_graph", reload)
    return replace(LOCAL, baseline_yaml=tmp_path / "baseline.yaml", documents_dir=docs), Store(), graph, tmp_path


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_refused_embedding_leaves_no_trace_of_a_new_document(bench):
    s, store, graph, tmp = bench
    yaml_before, docs_before = s.baseline_yaml.read_text(), tree(s.documents_dir)
    with pytest.raises(IngestRefused) as refused:
        ingest(STAGED, ENTRY, Refusing(), store, graph, tmp / "replaced", s, original=WORD / "STD-BRK-001.docx")
    e = refused.value
    assert "reading and embedding the document failed" in e.reason and "8192 tokens" in e.reason
    assert e.undone["clean"] and e.undone["stopped_at"] == "embedding" and "undone" in str(e)
    assert s.baseline_yaml.read_text() == yaml_before and "STD-BRK-001" not in yaml_before      # not in the baseline YAML
    assert tree(s.documents_dir) == docs_before                                                 # nor its file, nor the Word original
    assert not store.rows and graph.reloads == 0                                                # the stores were never touched
    assert any("STD-BRK-001 is not in it" in d for d in e.undone["did"])


def test_a_refused_new_revision_leaves_the_previous_one_in_place(bench):
    s, store, graph, tmp = bench
    (s.documents_dir / ORIGINALS).mkdir(exist_ok=True)
    (s.documents_dir / ORIGINALS / "SRS-BRK-001.docx").write_bytes(b"the previous revision's Word file")
    from esamkit.baseline import load_baseline
    from esamkit.ingest import ingest_file
    facts = load_baseline(s.baseline_yaml).artifact_index()["SRS-BRK-001.md"]
    ingest_file(s.documents_dir / "SRS-BRK-001.md", "SRS-BRK-001.md", facts, Emb(), store, s)
    yaml_before, docs_before, chunks_before = s.baseline_yaml.read_text(), tree(s.documents_dir), dict(store.rows)
    new = tmp / "SRS-BRK-001.md"
    new.write_text((s.documents_dir / "SRS-BRK-001.md").read_text() + "\n- **SW-SRS-BRK-090** The software shall be new.\n")
    with pytest.raises(IngestRefused) as refused:
        ingest(new, OLD_SRS, Refusing(), store, graph, tmp / "replaced", s, original=WORD / "STD-BRK-001.doc")
    assert refused.value.undone["clean"]
    assert s.baseline_yaml.read_text() == yaml_before and "revision: B" not in yaml_before.split("SRS-BRK-001")[1][:120]
    assert tree(s.documents_dir) == docs_before                    # the old file and the old Word original are back
    assert store.rows == chunks_before                             # still searchable: nothing was removed


def test_a_failure_after_the_chunks_were_stored_takes_them_out_again(bench, monkeypatch):
    s, store, graph, tmp = bench
    yaml_before, docs_before = s.baseline_yaml.read_text(), tree(s.documents_dir)
    calls = {"n": 0}

    def reload(g, s_):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("the database went away")
        return {"reloaded": True}
    monkeypatch.setattr(intake, "reload_graph", reload)
    with pytest.raises(IngestRefused) as refused:
        ingest(STAGED, ENTRY, Emb(), store, graph, tmp / "replaced", s)
    e = refused.value
    assert e.undone["stopped_at"] == "graph" and e.undone["clean"] and "reloading the graph failed" in e.reason
    assert s.baseline_yaml.read_text() == yaml_before and tree(s.documents_dir) == docs_before
    assert not store.rows and calls["n"] == 2                      # chunks removed, graph reloaded from the restored baseline


def test_what_could_not_be_put_back_is_said(bench, monkeypatch):
    s, store, graph, tmp = bench
    yaml_before = s.baseline_yaml.read_text()
    monkeypatch.setattr(intake, "reload_graph", lambda g, s_: (_ for _ in ()).throw(ConnectionError("still away")))
    with pytest.raises(IngestRefused) as refused:
        ingest(STAGED, ENTRY, Emb(), store, graph, tmp / "replaced", s)
    e = refused.value
    assert not e.undone["clean"] and any("graph" in x and "still away" in x for x in e.undone["left"])
    assert "NOT everything could be put back" in str(e)
    assert s.baseline_yaml.read_text() == yaml_before and not store.rows      # the baseline is put back first, whatever else fails


def test_a_successful_ingest_is_unchanged(bench):
    s, store, graph, tmp = bench
    manifest = ingest(STAGED, ENTRY, Emb(), store, graph, tmp / "replaced", s)
    assert manifest["chunks"] == len(store.rows) > 0 and "STD-BRK-001" in s.baseline_yaml.read_text() and graph.reloads == 1


def test_a_refused_run_can_be_decided_again_and_says_so(tmp_path):
    folder = tmp_path / "20261209-150000_intake_ab12"
    folder.mkdir()
    state = {"run_id": folder.name, "state": "ingest_refused", "entry": ENTRY, "recommendation": "INGEST",
             "ingest_refusal": {"reason": "reading and embedding the document failed (EndpointError: 8192 tokens)",
                                "did": ["the baseline YAML is as it was before (STD-BRK-001 is not in it)"], "left": [], "clean": True}}
    (folder / "state.json").write_text(json.dumps(state))
    got = runs.summary(folder)
    assert got["awaits_decision"] and got["refusal"]["undone"] and "8192" in got["refusal"]["reason"] and not got["undone"]
    (folder / "manifest.json").write_text("{}")                    # an ingest that went through is not approved twice
    assert not runs.summary(folder)["awaits_decision"]
    assert not runs.awaits_decision(folder, {"state": "verified"}) and runs.awaits_decision(folder, {"state": "awaiting_approval"})


def test_the_cockpit_shows_a_refused_ingest_under_decisions():
    page = (PROJECT_ROOT / "cockpit" / "static" / "index.html").read_text()
    assert "r.awaits_decision ?? r.state" in page and "The last ingest was refused: " in page
    assert "undone automatically: not in the baseline" in page


def test_an_ingestion_that_fails_verification_is_undone_at_once(bench, tmp_path):
    s, store, graph, tmp = bench
    yaml_before = s.baseline_yaml.read_text()
    manifest = ingest(STAGED, ENTRY, Emb(), store, graph, tmp / "replaced", s)
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps(manifest, default=str))
    undo_failed = lambda state: intake.undo_failed_ingestion(state, folder, store, graph, Emb(), s)   # noqa: E731

    blocked = {"run_id": "r1", "state": "ingested_health_blocked"}          # the document is in: it stays
    undo_failed(blocked)
    assert "undo" not in blocked and "STD-BRK-001" in s.baseline_yaml.read_text() and store.rows

    state = {"run_id": "r1", "state": "ingestion_failed",
             "verification": {"summary": ["Ingestion:           FAILED     2 of 6 checks failed", "Health verification: PASSED"]}}
    undo_failed(state)
    assert state["undo"]["by"].startswith("automatic") and state["undo"]["baseline_line_removed"]
    assert s.baseline_yaml.read_text() == yaml_before and not store.rows
    assert not (s.documents_dir / "STD-BRK-001.md").exists()
    lines = runs.verification_lines(state)
    assert lines[0].startswith("Ingestion:           FAILED") and lines[-1].startswith("Undone:              YES")
    undo_failed(state)                         # once only
    assert s.baseline_yaml.read_text() == yaml_before


def test_the_report_of_a_refused_ingest_says_it_was_undone():
    state = {"run_id": "r1", "state": "ingest_refused",
             "ingest_refusal": {"reason": "reading and embedding the document failed (EndpointError: max input length is 8192 tokens)",
                                "did": ["the baseline YAML is as it was before (STD-BRK-001 is not in it)", "the document file was removed"],
                                "left": [], "clean": True}}
    lines = runs.verification_lines(state)
    assert lines[0].startswith("Ingestion:           REFUSED    reading and embedding") and "8192" in lines[0]
    assert lines[1].startswith("Undone:              YES") and "STD-BRK-001 is not in it" in lines[1]
    assert lines[-1].endswith("python -m crew.main approve r1 --by <you>")
    assert runs.verification_lines({"run_id": "r2", "state": "ingest_refused"})[0].endswith("nothing was ingested (see the report)")
