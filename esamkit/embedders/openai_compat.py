"""
Endpoint embedder: any server that speaks the OpenAI embeddings protocol
(POST <base_url>/embeddings): vLLM, Hugging Face TEI, Ollama, LiteLLM, an
API gateway, OpenAI. It is called through the OpenAI Python SDK when that is
installed, otherwise by a built-in client that sends the same request
(ESAM_EMBED_CLIENT=auto | sdk | http).

Set the model and the URL (examples are in .env.example):

    ESAM_EMBED_MODEL=<the model name the endpoint serves>
    ESAM_EMBED_BASE_URL=https://<host>/v1
    ESAM_EMBED_API_KEY=...            (only if the endpoint wants one)

Setting the URL is enough to switch from the local model. In a profile the
same three are under `embeddings:`. Check with:  python -m esamkit.environment

Prefixes. Queries and stored text may need different prefixes (see base.py).
Servers do not add them, so this client does, by model family (BGE, E5).
Override with ESAM_EMBED_QUERY_PREFIX / ESAM_EMBED_DOC_PREFIX; "none" sends
the text unchanged.

Switching embedders means re-embedding everything: the vector store refuses
to mix models. This embedder's identity is "openai-compat:<model>", plus
"@<dimensions>" when vectors are shortened.
"""

import time

from ..llm import EndpointError, post_json
from .base import Embedder
from .prefixes import doc_prefix, query_prefix


def base_of(url: str) -> str:
    """The base URL without a trailing slash or a trailing /embeddings:
    https://host/v1 and https://host/v1/embeddings are the same endpoint."""
    url = url.strip().rstrip("/")
    return url[:-len("/embeddings")] if url.endswith("/embeddings") else url


def describe_key(key: str) -> str:
    """Describe a key without showing it: its length, its last 4 characters
    (long keys only), and anything in it that a key never contains."""
    odd = [what for what, found in (("spaces", any(c.isspace() for c in key)), ("quotes", any(c in "\"'" for c in key)),
                                    ("a '#'", "#" in key), ("the word Bearer", key.lower().startswith("bearer")),
                                    ("non-ASCII characters", not key.isascii())) if found]
    tail = f", ends …{key[-4:]}" if len(key) >= 20 else ""
    return f"{len(key)} characters{tail}" + (f"; it contains {', '.join(odd)}: check the line in .env" if odd else "")


RETRIES, RETRY_WAIT = 2, 0.5        # like the OpenAI SDK this client replaced: two more tries


def identity(model: str, dimensions: int = 0) -> str:
    """The model id stored with a collection embedded through an endpoint."""
    return f"openai-compat:{model}" + (f"@{dimensions}" if dimensions else "")


class OpenAICompatEmbedder(Embedder):
    def __init__(self, base_url: str, api_key: str, model: str, dimensions: int = 0, batch_size: int = 64,
                 query_prefix_: str = "auto", doc_prefix_: str = "auto", timeout: float = 120.0, key_source: str = "", client: str = "auto"):
        missing = [name for name, value in (("ESAM_EMBED_BASE_URL", base_url), ("ESAM_EMBED_MODEL", model)) if not value]
        if missing:
            raise ValueError(
                f"The endpoint embedder needs {' and '.join(missing)}: the URL of an OpenAI-compatible "
                "endpoint (https://<host>/v1) and the name of the embedding model it serves. "
                "In a profile: embeddings.base_url (or base_url_env) and embeddings.model."
            )
        # Requests go to <base_url>/embeddings; a URL that already ends in /embeddings is accepted too.
        self.base_url = base_of(base_url)
        self._url = self.base_url + "/embeddings"
        self._key, self._model, self._timeout = api_key, model, timeout
        self._key_source = key_source or "ESAM_EMBED_API_KEY"
        self._dimensions, self._batch = dimensions, max(1, batch_size)
        self._query_prefix = query_prefix(model, query_prefix_)
        self._doc_prefix = doc_prefix(model, doc_prefix_)
        self.model_id = identity(model, dimensions)
        self.client = self._choose_client(client)
        # Ask the server once for a vector so we learn the dimension instead
        # of hard-coding it (the old script hard-coded 768).
        self.dim = len(self._embed(["dimension probe"])[0])

    def _choose_client(self, wanted: str) -> str:
        """"sdk" = the OpenAI Python SDK, "http" = the built-in client,
        "auto" = the SDK when it is installed."""
        wanted = (wanted or "auto").strip().lower()
        if wanted not in ("auto", "sdk", "http"):
            raise ValueError(f"ESAM_EMBED_CLIENT={wanted!r}: use auto, sdk or http")
        self._sdk = None
        if wanted != "http":
            try:
                from openai import OpenAI
            except ImportError:
                if wanted == "sdk":
                    raise ImportError("ESAM_EMBED_CLIENT=sdk needs the openai package (pip install openai), "
                                      "or use ESAM_EMBED_CLIENT=http") from None
                return "http"
            # The SDK adds /embeddings to base_url, sends
            # "Authorization: Bearer <key>" ("unused" when there is no key) and retries twice.
            self._sdk = OpenAI(base_url=self.base_url, api_key=self._key or "unused", timeout=self._timeout)
            return "sdk"
        return "http"

    def _embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch):
            batch = texts[i:i + self._batch]
            rows = self._embed_sdk(batch) if self._sdk is not None else self._embed_http(batch)
            if len(rows) != len(batch):
                raise EndpointError(self._url, None, f"expected {len(batch)} embeddings for model {self._model!r}, "
                                                     f"got {len(rows)}")
            # Answers carry an index; sort so output order matches input order.
            out += [vector for _, vector in sorted(rows, key=lambda r: r[0])]
        return out

    def _embed_sdk(self, batch: list[str]) -> list[tuple[int, list[float]]]:
        extra = {"dimensions": self._dimensions} if self._dimensions else {}
        try:
            resp = self._sdk.embeddings.create(model=self._model, input=batch, **extra)
        except EndpointError:
            raise
        except Exception as e:
            # Turn the SDK's own errors into EndpointError, which callers handle.
            # The SDK has already retried the ones that may pass.
            status = getattr(e, "status_code", None)
            if status in (401, 403):
                raise EndpointError(self._url, status, f"{e} {self._refused()}") from None
            raise EndpointError(self._url, status, f"{type(e).__name__}: {e} [model {self._model!r}]") from None
        return [(getattr(d, "index", n) or 0, list(d.embedding)) for n, d in enumerate(resp.data or [])]

    def _embed_http(self, batch: list[str]) -> list[tuple[int, list[float]]]:
        payload: dict = {"model": self._model, "input": batch}
        if self._dimensions:
            payload["dimensions"] = self._dimensions
        data = self._post(payload).get("data")
        return [(d.get("index", n), d["embedding"]) for n, d in enumerate(data)] if isinstance(data, list) else []

    def _refused(self) -> str:
        return (f"[the endpoint refused the request for model {self._model!r}. " + (
            f"Sent: Authorization: Bearer <key from {self._key_source}: {describe_key(self._key)}>. "
            "Check that this is the key and the URL that work elsewhere" if self._key else
            "No API key was set; set ESAM_EMBED_API_KEY") + "]")

    def _post(self, payload: dict) -> dict:
        """One request, retried twice when the failure may pass (no connection, a
        timeout, 408/409/429, 5xx). A rejected key or an unknown model fails at once."""
        for attempt in range(RETRIES + 1):
            try:
                return post_json(self._url, payload, self._key, self._timeout)
            except EndpointError as e:
                if e.status in (401, 403):
                    raise EndpointError(self._url, e.status, f"{e.detail} {self._refused()}") from None
                if attempt == RETRIES or not (e.status is None or e.status in (408, 409, 429) or e.status >= 500):
                    raise
                time.sleep(RETRY_WAIT * (attempt + 1))
        raise AssertionError("unreachable")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed([self._doc_prefix + t for t in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self._query_prefix + text])[0]

    def describe(self) -> str:
        return f"{type(self).__name__}(model={self._model!r}, url={self._url!r}, dim={self.dim})"
