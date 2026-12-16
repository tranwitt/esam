"""
Suggested traces: for a requirement with no parent, the requirements a level
above it is most likely to trace to.

A document states a trace on a `Traces to:` line. Many real documents do not,
so a software requirement is left joined to no system requirement. This module
ranks the candidates by how close their wording is, using the same local
embedding model as search: no chat model, and nothing leaves the machine.

A suggestion is only that. It is never a link in the graph: an SE confirms or
rejects it (esamkit/trace_decisions.py), and only a confirmed trace becomes a
TRACES_TO link. A rejected pair is not suggested again.

Each candidate carries the reasons an SE can check at a glance: the wording
score, numbers with units both state ("10 ms"), longer words both use, and
whether both are allocated to the same subsystem. Only the wording score
ranks; the rest is evidence for the reader, not a weight.

What the score is not. On the synthetic documents, with their stated traces
hidden, the true parent was among the first three for 9 of 11 requirements,
first for 4. But true parents scored 0.34-0.74 and the best wrong candidates
0.45-0.70: a score ranks the candidates of one requirement and does not say
whether a trace exists. A requirement whose parent is not written anywhere
still gets candidates, all wrong; and a derived requirement ("shall not
allocate memory dynamically") traces by a design decision, not by wording.
"""

from __future__ import annotations

import re

import numpy as np

from .traceability import classification_rules, level_above, without_parent

# Words that say nothing about which requirement is which.
_COMMON = frozenset("""shall should will must system software subsystem function functions requirement requirements
within between after before during their there which where when while other these those under above below about
value values state states signal signals provide provides provided ensure ensures""".split())
_WORD = re.compile(r"[A-Za-z][A-Za-z-]{4,}")
_QUANTITY = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|min|h|hz|khz|mhz|v|mv|a|ma|w|kw|%|°c|c|km/h|kph|mph|m/s|m|mm|cm|"
                       r"kg|n|nm|bar|kpa|psi|rpm|bps|kbps|mbps)\b", re.I)


_BLOCK = 512        # requirements ranked at a time: 512 x 20,000 scores is 40 MB


def _quantities(text: str) -> set[str]:
    return {re.sub(r"\s+", " ", q.lower()) for q in _QUANTITY.findall(text)}


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text)} - _COMMON


def _unit(vectors) -> np.ndarray:
    a = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(a, axis=1, keepdims=True)
    return a / np.where(norms == 0, 1, norms)


def suggest(requirements: dict[str, dict], embed, rejected: set[tuple[str, str]] = frozenset(),
            k: int = 3, min_score: float = 0.3, rules: dict | None = None, say=None, on_found=None) -> list[dict]:
    """For each requirement with no parent, its `k` likeliest parents.

    `requirements`: every requirement {id: props} (the graph's Requirement
    vertices); `embed`: texts -> vectors (Embedder.embed_documents);
    `rejected`: (requirement, parent) pairs an SE turned down.
    Returns [{"requirement", "text", "level", "subsystem", "candidates":
    [{"parent", "text", "score", "reasons"}]}] for requirements that have at
    least one candidate scoring `min_score` or more, best first.
    To show the work while it runs: `say(text)` is told each stage, and
    `on_found(suggestion)` each suggestion as soon as it is ranked (in the
    order they are worked through, not best first)."""
    rules = rules or classification_rules()
    orphans = without_parent(requirements, rules=rules)
    if not orphans:
        return []
    wanted = {r: level_above(requirements[r].get("level"), rules) for r in orphans}
    uppers = sorted(i for i, p in requirements.items() if p.get("level") in set(wanted.values()))
    if not uppers:
        return []
    ids = sorted(set(orphans) | set(uppers))
    text = {i: requirements[i].get("text") or requirements[i].get("name") or "" for i in ids}
    if say:
        say(f"Reading the wording of {len(ids)} requirement(s) with the embedding model "
            f"({len(orphans)} with no parent, {len(uppers)} that can be a parent)...")
    vectors = dict(zip(ids, _unit(embed([text[i] for i in ids]))))

    # Ranked a block of requirements at a time with numpy: a baseline of tens of thousands of requirements
    # is millions of pairs, too many to walk one by one.
    turned_down: dict[str, set] = {}
    for r, u in rejected:
        turned_down.setdefault(r, set()).add(u)
    out = []
    for level in sorted(set(wanted.values()) - {None}):
        mine = [r for r in orphans if wanted[r] == level]
        theirs = [u for u in uppers if requirements[u].get("level") == level]
        if not mine or not theirs:
            continue
        upper_matrix = np.stack([vectors[u] for u in theirs])
        for at in range(0, len(mine), _BLOCK):
            block = mine[at:at + _BLOCK]
            scores = np.stack([vectors[r] for r in block]) @ upper_matrix.T
            for row, r in zip(scores, block):
                want = min(len(theirs), k + len(turned_down.get(r, ())))        # room for the ones turned down
                top = np.argpartition(-row, want - 1)[:want] if want < len(theirs) else np.arange(len(theirs))
                ranked = sorted(((float(row[n]), theirs[n]) for n in top if row[n] >= min_score
                                 and theirs[n] not in turned_down.get(r, ())), key=lambda x: (-x[0], x[1]))
                candidates = [{"parent": u, "text": text[u], "score": round(s, 3), "reasons": _reasons(s, requirements[r],
                               requirements[u], text[r], text[u])} for s, u in ranked[:k]]
                if candidates:
                    out.append({"requirement": r, "text": text[r], "level": requirements[r].get("level"),
                                "subsystem": requirements[r].get("subsystem"), "candidates": candidates})
                    if on_found:
                        on_found(out[-1])
    out.sort(key=lambda s: (-s["candidates"][0]["score"], s["requirement"]))
    return out


def _reasons(score: float, child: dict, parent: dict, child_text: str, parent_text: str) -> list[str]:
    reasons = [f"similar wording ({score:.2f})"]
    if both := sorted(_quantities(child_text) & _quantities(parent_text)):
        reasons.append("both state " + ", ".join(both))
    if shared := sorted(_words(child_text) & _words(parent_text)):
        reasons.append("shared terms: " + ", ".join(shared[:6]))
    if child.get("subsystem") and child.get("subsystem") == parent.get("subsystem"):
        reasons.append(f"both allocated to {child['subsystem']}")
    return reasons
