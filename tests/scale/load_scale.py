"""Load a generated scale baseline into the graph and the search store, without a model.

    python tests/scale/make_scale_baseline.py /tmp/scale
    . /tmp/scale/env.sh            # written by this script on the first run; points ESAM at the scale data
    python tests/scale/load_scale.py /tmp/scale

The graph is loaded as `esam graph reload` would. Each chunk is stored with a zero vector: the Cockpit
counts chunks per document but never searches, so its measurements don't need real embeddings.
Use a database of its own (the env file names one), never the one your real work is in.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))       # the repository


def env_file(out: Path, db: str) -> Path:
    p = out / "env.sh"
    p.write_text(f"export ESAM_BASELINE_YAML={out}/baseline.yaml\nexport ESAM_DOCUMENTS_DIR={out}/documents\n"
                 f"export ESAM_PG_DSN=postgresql://esam_user:esam_local_only@127.0.0.1:5433/{db}\n"
                 f"export ESAM_COLLECTION={db}\n")
    return p


def main(out: Path):
    from crew import graph_admin, ingest_admin
    from esamkit.config import settings as s
    from esamkit.factory import get_graph_store
    from esamkit.vectorstores.pgvector_store import PgVectorStore
    if s.baseline_yaml != out / "baseline.yaml":
        sys.exit(f"ESAM points at {s.baseline_yaml}; run `. {out}/env.sh` first")
    t = time.perf_counter()
    r = graph_admin.reload(get_graph_store(), s)
    print(f"graph: {r['graph']} in {time.perf_counter() - t:.1f} s")
    t = time.perf_counter()
    p = ingest_admin.plan(s)
    store = PgVectorStore(s.pg_dsn, s.collection, s.embed_model_id, 768)
    store.reset()
    n = 0
    for d in p["documents"]:
        store.upsert(d["chunks"], [[0.0] * 768 for _ in d["chunks"]])
        n += len(d["chunks"])
    print(f"search store: {n:,} chunks of {len(p['documents'])} documents in {time.perf_counter() - t:.1f} s")


if __name__ == "__main__":
    out = Path(sys.argv[1]).resolve()
    if len(sys.argv) > 2 and sys.argv[2] == "--env":
        print(env_file(out, sys.argv[3]))
    else:
        main(out)
