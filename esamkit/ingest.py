"""
Ingest one document file: read -> chunk -> embed -> store, replacing its old chunks.

The file may be markdown, text, Word (.docx, .doc), RTF or a picture: the
reader (esamkit/readers.py) turns each into markdown first, and describes
the diagrams in it so their content is searchable (esamkit/diagrams.py).

Lesson 03 runs this over every file in data/documents/; lesson 06 runs it on
a single newly arrived document. `facts` comes from the baseline
(Baseline.artifact_index()), so every chunk carries its artifact id, and that
id is what links it to the graph.
"""

from pathlib import Path

from .chunking import chunk_markdown
from .config import Settings, settings as default_settings
from .embedders.base import Embedder
from .readers import read_document
from .vectorstores import Chunk
from .vectorstores.base import VectorStore


def make_chunks(text: str, rel: str, facts: dict, s: Settings = default_settings) -> list[Chunk]:
    # A document that does not name itself in its text (a Word file with no
    # Title style, say) is labelled with its baseline title, or its file name.
    title = facts.get("title") or Path(rel).stem
    pieces = chunk_markdown(text, s.chunk_size, s.chunk_overlap, title=title)
    return [
        Chunk(
            # Deterministic id: re-ingesting the same file REPLACES its
            # chunks instead of piling up duplicates.
            id=f"{facts['artifact_id']}::{i:04d}",
            text=piece,
            source_file=rel,
            chunk_index=i,
            artifact_id=facts["artifact_id"],
            metadata={k: v for k, v in facts.items() if k != "artifact_id"},
        )
        for i, piece in enumerate(pieces)
    ]


def ingest_file(path: Path, rel: str, facts: dict, emb: Embedder, store: VectorStore,
                s: Settings = default_settings, stage: dict | None = None) -> tuple[int, int]:
    """Returns (chunks stored, chunks removed from the previous version).
    `stage["at"]` says how far it got ("embedding", "storing", "stored"), for a caller that has to undo."""
    stage = stage if stage is not None else {}
    stage["at"] = "embedding"
    chunks = make_chunks(read_document(path, s, diagrams=True), rel, facts, s)
    # Embed first: it is the slow part (minutes for a document of thousands of chunks) and the one that
    # can fail. Until it is done the previous version stays searchable. Then remove what the file had
    # before (it may now have FEWER chunks) and store the new chunks.
    vectors = emb.embed_documents([c.text for c in chunks])
    stage["at"] = "storing"
    removed = store.delete_source(rel)
    store.upsert(chunks, vectors)
    stage["at"] = "stored"
    return len(chunks), removed
