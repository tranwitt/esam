"""
Factory: the one place that knows which backend is in use.

    from esamkit.factory import get_embedder, get_vector_store
    emb = get_embedder()
    store = get_vector_store(emb)

Callers never import psycopg or sentence_transformers. Changing database or
embedding model is a change of environment variables (ESAM_PG_DSN,
ESAM_EMBED_MODEL, ESAM_EMBED_BASE_URL), not of code.

A new vector database is one class implementing VectorStore plus one branch
below. Backends are imported inside their branch, so only what is used needs
installing.
"""

from .config import Settings, settings as default_settings
from .embedders.base import Embedder
from .graphstores.base import GraphStore
from .vectorstores.base import VectorStore


def get_embedder(s: Settings = default_settings) -> Embedder:
    if s.embed_backend == "local":
        from .embedders.local_st import LocalSentenceTransformerEmbedder
        return LocalSentenceTransformerEmbedder(s.embed_model_dir, s.embed_model_id)
    if s.embed_backend == "openai":
        from .embedders.openai_compat import OpenAICompatEmbedder
        key, source = embed_api_key(s)
        return OpenAICompatEmbedder(s.embed_base_url, key, s.embed_model, s.embed_dimensions,
                                    s.embed_batch_size, s.embed_query_prefix, s.embed_doc_prefix, s.llm_timeout,
                                    key_source=source, client=s.embed_client)
    raise ValueError(f"Unknown ESAM_EMBED_BACKEND={s.embed_backend!r} (use 'local' or 'openai')")


def embed_api_key(s: Settings = default_settings) -> tuple[str, str]:
    """(the key sent to the embeddings endpoint, where it came from).

    ESAM_EMBED_API_KEY when set. Otherwise the reasoning key, but only when the
    embeddings endpoint is on the same host as the reasoning model."""
    from urllib.parse import urlparse

    from .config import env_source

    if s.embed_api_key:
        return s.embed_api_key, env_source("ESAM_EMBED_API_KEY") or "ESAM_EMBED_API_KEY"
    host = lambda u: urlparse(u or "").netloc.lower()                 # noqa: E731
    if s.chat_api_key and host(s.embed_base_url) and host(s.embed_base_url) == host(s.chat_base_url):
        return s.chat_api_key, (env_source("ESAM_REASONING_API_KEY") or "the reasoning key") + " (same host as the reasoning model)"
    return "", ""


def embedder_identity(s: Settings = default_settings) -> str:
    """The model id a collection embedded with these settings carries,
    without loading or contacting the model."""
    if s.embed_backend == "openai":
        from .embedders.openai_compat import identity
        return identity(s.embed_model, s.embed_dimensions)
    return s.embed_model_id


def get_vector_store(embedder: Embedder, s: Settings = default_settings,
                     collection: str | None = None) -> VectorStore:
    name = collection or s.collection
    if s.vector_backend == "pgvector":
        from .vectorstores.pgvector_store import PgVectorStore
        return PgVectorStore(s.pg_dsn, name, embedder.model_id, embedder.dim)
    raise ValueError(f"Unknown ESAM_VECTOR_BACKEND={s.vector_backend!r} (supported: 'pgvector')")


def get_graph_store(s: Settings = default_settings) -> GraphStore:
    # Note: no embedder needed. The graph holds structure, not vectors.
    if s.graph_backend == "postgres":
        from .graphstores.postgres_cte import PostgresCTEGraphStore
        return PostgresCTEGraphStore(s.graph_dsn or s.pg_dsn)
    raise ValueError(f"Unknown ESAM_GRAPH_BACKEND={s.graph_backend!r} (supported: 'postgres')")
