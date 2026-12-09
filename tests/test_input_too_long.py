"""An embedding model takes only so many tokens (8192 is common), per text and on some endpoints per
request. Nothing ESAM sends should be refused for its length: the chunker never emits a huge chunk,
and the endpoint embedder sends less at a time, or embeds a text in parts, when the endpoint says so."""

import pytest

from esamkit.chunking import chunk_markdown
from esamkit.embedders.openai_compat import OpenAICompatEmbedder, too_long
from esamkit.llm import EndpointError

SENTENCES = " ".join(f"The system shall do thing {i} within {i} ms." for i in range(3000))      # ~120 000 characters


@pytest.fixture(autouse=True)
def built_in_client(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "openai", None)


@pytest.mark.parametrize("text", [
    f"# D\n\n## 1. S\n\n| {SENTENCES} |\n|---|\n| x |\n",                    # a document laid out in one table cell
    f"# D\n\n## 1. S\n\n| a | b |\n|---|---|\n| 1 | {SENTENCES} |\n| 2 | y |\n",   # one enormous row
    "# D\n\n" + "A" * 90000,                                                  # no spaces at all
    "# D\n\n" + SENTENCES,
], ids=["one-cell document", "enormous row", "no spaces", "one paragraph"])
def test_no_chunk_is_far_over_the_size(text):
    chunks = chunk_markdown(text, size=600)
    assert max(map(len, chunks)) < 2400 and len(chunks) > 100
    assert all(c.startswith("[D") for c in chunks)                           # each still says where it is from
    assert "thing 2999 within" in " ".join(chunks) or "A" * 500 in chunks[-1]  # nothing dropped


def test_a_table_row_a_little_over_the_size_is_still_kept_whole():
    row = "| 7 | " + "value " * 150 + "|"                                     # ~900 characters
    chunks = chunk_markdown("# D\n\n| n | text |\n|---|---|\n" + row + "\n| 8 | short |\n", size=600)
    assert any(row in c for c in chunks)


def limited(endpoint, per_request=None, per_text=None, dim=3):
    """A fake endpoint that refuses, as real ones do, what is over its limit (counted in characters here)."""
    def handler(body):
        texts = body["input"]
        if per_request and sum(map(len, texts)) > per_request:
            return 400, {"error": {"message": "Bad request: max input length is 8192 tokens"}}
        if per_text and any(len(t) > per_text for t in texts):
            return 400, {"error": {"message": "This model's maximum context length is 8192 tokens"}}
        return 200, {"data": [{"index": i, "embedding": [float(len(t)), 1.0, 0.0][:dim]} for i, t in enumerate(texts)]}
    endpoint.handlers["/embeddings"] = handler


def test_a_request_that_is_too_long_as_a_whole_is_sent_in_smaller_ones(endpoint):
    limited(endpoint, per_request=2000)
    emb = OpenAICompatEmbedder(endpoint.url, "", "some-model", batch_size=64, doc_prefix_="none")
    texts = [f"chunk {i:03} " + "x" * 290 for i in range(200)]               # 64 of them are 19 200 characters
    endpoint.calls.clear()
    vectors = emb.embed_documents(texts)
    assert [v[0] for v in vectors] == [300.0] * 200 and len(vectors) == 200
    sent = [body["input"] for _, body, _ in endpoint.calls]
    assert [t for batch in sent if sum(map(len, batch)) <= 2000 for t in batch] == texts      # each embedded once, in order
    assert emb._batch <= 6 and any("ESAM_EMBED_BATCH_SIZE" in n for n in emb.notes)
    refused = sum(sum(map(len, batch)) > 2000 for batch in sent)
    assert refused <= 5                                                       # learned from the first batch, not every batch


def test_one_text_that_is_too_long_is_embedded_in_parts(endpoint):
    limited(endpoint, per_text=1000)
    emb = OpenAICompatEmbedder(endpoint.url, "", "some-model", batch_size=8, doc_prefix_="none")
    long = "word " * 700                                                      # 3500 characters
    vectors = emb.embed_documents(["short one", long, "short two"])
    assert len(vectors) == 3 and vectors[0][0] == 9.0 and vectors[2][0] == 9.0
    assert sum(v * v for v in vectors[1]) == pytest.approx(1.0)               # the mean of the parts, normalised
    assert emb._batch == 8                                                    # one long text does not slow the rest
    assert len(emb.notes) == 1 and "3500 characters is longer than the embedding model takes" in emb.notes[0]
    assert len(emb.embed_query(long)) == 3


def test_other_refusals_are_not_retried(endpoint):
    limited(endpoint)
    emb = OpenAICompatEmbedder(endpoint.url, "", "some-model")
    endpoint.handlers["/embeddings"] = lambda body: (400, {"error": {"message": "model 'some-model' not found"}})
    endpoint.calls.clear()
    with pytest.raises(EndpointError, match="not found"):
        emb.embed_documents(["a", "b", "c"])
    assert len(endpoint.calls) == 1
    assert too_long(EndpointError("u", 400, "max input length is 8192 tokens"))
    assert too_long(EndpointError("u", 413, "Payload too large"))
    assert not too_long(EndpointError("u", 401, "token is invalid")) and not too_long(EndpointError("u", 400, "bad model"))


def test_a_short_text_the_endpoint_still_calls_too_long_is_an_error(endpoint):
    limited(endpoint)
    emb = OpenAICompatEmbedder(endpoint.url, "", "some-model")
    endpoint.handlers["/embeddings"] = lambda body: (400, {"error": {"message": "max input length is 8192 tokens"}})
    with pytest.raises(EndpointError, match="8192"):
        emb.embed_documents(["short"])
