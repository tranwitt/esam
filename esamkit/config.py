"""
Settings. Each one is an environment variable with a safe local default.
Copy `.env.example` to `.env` and edit, or export the variables in your shell.

Nothing here imports a backend library, so reading settings never opens a
connection or loads a model.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path

# The project root (the folder that holds esamkit/).
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines from a .env file. A variable already set in the
    environment wins.

    A trailing comment (`KEY=value   # note`) is dropped: everything from a '#'
    with a space before it. Quote the value to keep a ' #' that belongs to it.
    (Written here instead of using python-dotenv: one less package to carry.)
    """
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        parsed = _dotenv_line(line)
        if parsed:
            os.environ.setdefault(*parsed)


def _dotenv_line(line: str) -> tuple[str, str] | None:
    line = line.strip()
    if line.startswith("export "):
        line = line[7:].lstrip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    key, _, value = line.partition("=")
    value = value.strip()
    if value[:1] in ('"', "'") and value.find(value[0], 1) > 0:  # quoted: up to the closing quote
        value = value[1:value.find(value[0], 1)]
    else:
        value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
    return key.strip(), value


_load_dotenv(PROJECT_ROOT / ".env")


def _path(env_name: str, default: str) -> Path:
    """A path setting; a relative path is taken from the project root."""
    p = Path(os.getenv(env_name, default))
    return p if p.is_absolute() else PROJECT_ROOT / p


def _first(*names: str, default: str = "") -> str:
    """The first of these environment variables that is set and not empty."""
    for name in names:
        if os.getenv(name):
            return os.environ[name]
    return default


# Older variable names, still read when the current one is not set:
#   ESAM_CHAT_*              -> ESAM_REASONING_*
#   ESAM_GATEWAY_URL / _KEY  -> the reasoning and coding URL / key
#   ESAM_OPENAI_*            -> the embeddings endpoint
_OLD_PREFIXES = (("ESAM_REASONING_", "ESAM_CHAT_"),)
_OLD_NAMES = {"ESAM_REASONING_BASE_URL": ("ESAM_GATEWAY_URL",), "ESAM_REASONING_API_KEY": ("ESAM_GATEWAY_KEY",),
              "ESAM_EMBED_BASE_URL": ("ESAM_OPENAI_BASE_URL",), "ESAM_EMBED_API_KEY": ("ESAM_OPENAI_API_KEY",),
              "ESAM_CODING_BASE_URL": ("ESAM_GATEWAY_URL",), "ESAM_CODING_API_KEY": ("ESAM_GATEWAY_KEY",)}


def env_names(name: str) -> list[str]:
    """The variable and the older names it is also read from, in order."""
    names = [name] + [old + name[len(new):] for new, old in _OLD_PREFIXES if name.startswith(new)]
    return names + list(_OLD_NAMES.get(name, ()))


def env(name: str | None, default: str = "") -> str:
    """A variable's value, read by its current or an older name."""
    return _first(*env_names(name), default=default) if name else default


def env_source(name: str | None) -> str:
    """The name the value actually came from ('' when none is set)."""
    return next((n for n in env_names(name) if os.getenv(n)), "") if name else ""


def _fallbacks(prefix: str) -> tuple[tuple[tuple[str, str], ...], ...]:
    """The fallback endpoints <prefix>_FALLBACK_<n>_BASE_URL / _API_KEY / _MODEL /
    _API, for n = 1, 2, ... A fallback sets only what differs from the primary.
    Numbering stops at the first n with nothing set."""
    out = []
    for n in range(1, 10):
        spec = {field: env(f"{prefix}_FALLBACK_{n}_{var}")
                for field, var in (("base_url", "BASE_URL"), ("api_key", "API_KEY"), ("model", "MODEL"), ("api", "API"))}
        if not any(spec.values()):
            break
        out.append(tuple(sorted((k, v) for k, v in spec.items() if v)))
    return tuple(out)


DEFAULT_EMBED_MODEL = "BAAI/bge-base-en-v1.5"


def default_model_dir(model_id: str) -> str:
    """models/<last part of the model id>, e.g. models/bge-base-en-v1.5."""
    return f"models/{model_id.rstrip('/').split('/')[-1].lower()}"


@dataclass(frozen=True)
class Settings:
    # ── Embeddings ──────────────────────────────────────────────────────────
    # ESAM_EMBED_MODEL says which model; ESAM_EMBED_BASE_URL says where it runs.
    #   "local"  = a sentence-transformers model loaded from a folder on disk
    #   "openai" = an OpenAI-compatible embeddings endpoint (vLLM, TEI, Ollama, a gateway, OpenAI)
    # The backend is "openai" when a URL is set, else "local". ESAM_EMBED_BACKEND overrides.
    embed_backend: str = os.getenv("ESAM_EMBED_BACKEND") or (
        "openai" if _first("ESAM_EMBED_BASE_URL", "ESAM_OPENAI_BASE_URL") else "local")

    # The model's name. Stored with every vector so a store never mixes models.
    embed_model_id: str = _first("ESAM_EMBED_MODEL", "ESAM_EMBED_MODEL_ID", default=DEFAULT_EMBED_MODEL)

    # Local: the folder with the staged model files. Nothing is downloaded at run time.
    embed_model_dir: Path = _path("ESAM_EMBED_MODEL_DIR", default_model_dir(
        _first("ESAM_EMBED_MODEL", "ESAM_EMBED_MODEL_ID", default=DEFAULT_EMBED_MODEL)))

    # Endpoint: its URL (…/v1) and key.
    embed_base_url: str = _first("ESAM_EMBED_BASE_URL", "ESAM_OPENAI_BASE_URL")
    embed_api_key: str = _first("ESAM_EMBED_API_KEY", "ESAM_OPENAI_API_KEY")
    # Endpoint: the model name to send. Empty = the endpoint backend refuses to start.
    embed_model: str = _first("ESAM_EMBED_MODEL", "ESAM_OPENAI_EMBED_MODEL")
    # Endpoint: ask for shorter vectors. 0 = the model's own size.
    embed_dimensions: int = int(os.getenv("ESAM_EMBED_DIMENSIONS", "0") or 0)
    embed_batch_size: int = int(os.getenv("ESAM_EMBED_BATCH_SIZE", "64") or 64)
    # Endpoint client: "sdk" (OpenAI Python SDK), "http" (built-in), "auto" (sdk if installed).
    embed_client: str = os.getenv("ESAM_EMBED_CLIENT", "auto") or "auto"
    # Text put in front of each query / stored chunk. "auto" = what the model family
    # was trained with (BGE, E5); "none" = send the text unchanged.
    embed_query_prefix: str = os.getenv("ESAM_EMBED_QUERY_PREFIX", "auto")
    embed_doc_prefix: str = os.getenv("ESAM_EMBED_DOC_PREFIX", "auto")

    # ── Vector store ────────────────────────────────────────────────────────
    # "pgvector" = PostgreSQL + pgvector. Other stores go behind VectorStore (factory.py).
    vector_backend: str = os.getenv("ESAM_VECTOR_BACKEND", "pgvector")
    collection: str = os.getenv("ESAM_COLLECTION", "esam_documents")

    # Connection string. Default: the docker-compose database. Keep a real password in .env.
    pg_dsn: str = os.getenv(
        "ESAM_PG_DSN", "postgresql://esam_user:esam_local_only@127.0.0.1:5433/esam_pilot")

    # ── Graph store ─────────────────────────────────────────────────────────
    # "postgres" = vertex and edge tables walked with recursive CTEs.
    graph_backend: str = os.getenv("ESAM_GRAPH_BACKEND", "postgres")
    # Empty = the same database as the vectors.
    graph_dsn: str = os.getenv("ESAM_GRAPH_DSN", "")

    # ── Models: one endpoint per role ───────────────────────────────────────
    # Each role has its own URL, key, model, API and fallbacks:
    #   ESAM_REASONING_*   reads, answers, reviews (the fields are named chat_*)
    #   ESAM_CODING_*      writes code
    #   ESAM_VISION_*      describes picture diagrams
    # With no reasoning URL, lesson 05 prints the prompt instead of calling a model.
    chat_base_url: str = env("ESAM_REASONING_BASE_URL")
    chat_api_key: str = env("ESAM_REASONING_API_KEY")
    chat_model: str = env("ESAM_REASONING_MODEL")
    # The API the endpoint speaks: "chat", "responses", or "auto" (chat, then responses).
    chat_api: str = env("ESAM_REASONING_API", "chat")
    # Endpoints tried in order when the primary fails.
    chat_fallbacks: tuple = _fallbacks("ESAM_REASONING")
    # Coding shares nothing with reasoning: no model or URL = no coding model.
    coding_base_url: str = env("ESAM_CODING_BASE_URL")
    coding_api_key: str = env("ESAM_CODING_API_KEY")
    coding_model: str = env("ESAM_CODING_MODEL")
    coding_api: str = env("ESAM_CODING_API", "chat")
    coding_fallbacks: tuple = _fallbacks("ESAM_CODING")
    # Seconds to wait for an answer; seconds a failed endpoint is skipped.
    llm_timeout: float = float(os.getenv("ESAM_LLM_TIMEOUT", "120") or 120)
    llm_failover_cooldown: float = float(os.getenv("ESAM_LLM_FAILOVER_COOLDOWN", "300") or 300)

    # ── Picture diagrams (esamkit/diagrams.py) ──────────────────────────────
    # How a diagram becomes searchable text:
    #   auto   a vision model describes it if one is set; else text found in the picture
    #   local  no picture is sent to a model (SVG labels, OCR)
    #   off    keep only the figure's name and caption
    diagrams: str = os.getenv("ESAM_DIAGRAMS", "auto")
    # Read the systems and subsystems a diagram shows into the baseline
    # (esamkit/diagram_baseline.py). Needs the vision model.
    #   off      do not
    #   propose  list what the baseline lacks; change nothing
    #   apply    also add them as `status: candidate` entries on ingest
    diagram_baseline: str = os.getenv("ESAM_DIAGRAM_BASELINE", "off") or "off"
    # The vision model. Unset = no picture leaves this machine. URL, key and API default to reasoning's.
    vision_model: str = os.getenv("ESAM_VISION_MODEL", "")
    vision_base_url: str = os.getenv("ESAM_VISION_BASE_URL", "")
    vision_api_key: str = os.getenv("ESAM_VISION_API_KEY", "")
    vision_api: str = os.getenv("ESAM_VISION_API", "")
    vision_fallbacks: tuple = _fallbacks("ESAM_VISION")
    # A picture smaller than this many pixels on its short side (an icon, a bullet) is not analysed, and neither
    # is a thin line or a blank image. 0 = analyse every picture.
    # After `baseline` / `ontology` commands change a file, reload the graph from it (0 = leave it to `graph reload`).
    graph_auto_reload: bool = (os.getenv("ESAM_GRAPH_AUTO_RELOAD", "1") or "1").strip().lower() not in ("0", "no", "false", "off")
    picture_min_side: int = int(os.getenv("ESAM_PICTURE_MIN_SIDE", "32") or 0)
    # At most this many pictures of one document go to the vision model, the largest first; the rest are read
    # locally. 0 = no limit.
    picture_model_limit: int = int(os.getenv("ESAM_PICTURE_MODEL_LIMIT", "0") or 0)
    # How many pictures of one document are read at the same time (vision model calls, OCR). 1 = one by one.
    # At review, requirements a document states in another layout (a table, numbered paragraphs, its own ids)
    # are converted to ESAM's form so they are read. 0 = review the document exactly as written.
    convert_requirements: bool = (os.getenv("ESAM_CONVERT_REQUIREMENTS", "1") or "1").strip().lower() not in ("0", "no", "false", "off")
    # Sentences that only read like requirements (a 'shall' outside a requirements section; must, should, is
    # required to) are converted too, each flagged for the SE. 0 = list them in the review and leave them as text.
    convert_candidates: bool = (os.getenv("ESAM_CONVERT_CANDIDATES", "1") or "1").strip().lower() not in ("0", "no", "false", "off")
    picture_workers: int = int(os.getenv("ESAM_PICTURE_WORKERS", "4") or 4)
    # Descriptions are cached by picture content and model.
    diagram_cache_dir: Path = _path("ESAM_DIAGRAM_CACHE_DIR", "work/cache/diagrams")

    # ── Data ────────────────────────────────────────────────────────────────
    baseline_yaml: Path = _path("ESAM_BASELINE_YAML", "data/baseline/vehicle_decomposition.yaml")
    documents_dir: Path = _path("ESAM_DOCUMENTS_DIR", "data/documents")
    # The vocabulary the baseline is checked against (esamkit/ontology.py).
    ontology_yaml: Path = _path("ESAM_ONTOLOGY_YAML", "data/ontology/esam_ontology.yaml")
    # The SE's decisions on suggested traces (esamkit/trace_decisions.py), applied whenever the graph is built.
    trace_decisions_yaml: Path = _path("ESAM_TRACE_DECISIONS", "data/traceability/decisions.yaml")

    # ── Word documents (esamkit/readers.py) ─────────────────────────────────
    # How a legacy .doc is read (.docx always uses the built-in reader):
    #   auto         LibreOffice if installed, else the built-in reader
    #   libreoffice  LibreOffice only; fail if it is missing
    #   builtin      the built-in reader only
    doc_converter: str = os.getenv("ESAM_DOC_CONVERTER", "auto")
    # Where soffice is, if not on PATH.
    soffice_path: str = os.getenv("ESAM_SOFFICE", "")
    # Seconds LibreOffice may take for one conversion before it is ended and the built-in reader is used.
    soffice_timeout: float = float(os.getenv("ESAM_SOFFICE_TIMEOUT", "60") or 60)

    # ── Chunking ────────────────────────────────────────────────────────────
    chunk_size: int = int(os.getenv("ESAM_CHUNK_SIZE", "600"))       # characters
    chunk_overlap: int = int(os.getenv("ESAM_CHUNK_OVERLAP", "80"))  # characters

    # Older names of the endpoint-embeddings settings.
    @property
    def openai_base_url(self) -> str:
        return self.embed_base_url

    @property
    def openai_api_key(self) -> str:
        return self.embed_api_key

    @property
    def openai_embed_model(self) -> str:
        return self.embed_model


settings = Settings()
