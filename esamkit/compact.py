"""
Keep what a tool hands to an agent small enough for a model to read.

A review of a document with 5,000 requirements is two megabytes of JSON. No
model can take that in, and it does not need to: it needs the counts, the
kinds of issue with examples, and a sample. The whole result stays on disk
for the SE and for the steps that follow.

    for_agent(result)      lists cut to their first items, with a note of how many more
    group_issues(issues)   5,000 lines of "<id>: no system requirement ..." -> one line with a count
    review_summary(review) the counts of a document review
"""

import re
from collections import Counter

LIMIT = 40                  # items of a list an agent is shown
_ID = re.compile(r"\b(?:[A-Z][A-Z0-9]*-)+\d{3,5}\b")


def group_issues(issues: list[str], examples: int = 5) -> list[dict]:
    """Issues that differ only in the ids they name, as one entry each:
    [{"issue": text with <id> for the ids, "count", "examples": the first ids}], most frequent first."""
    groups: dict[str, list[str]] = {}
    for issue in issues:
        ids = _ID.findall(issue)
        groups.setdefault(_ID.sub("<id>", issue), []).append(ids[0] if ids else "")
    return [{"issue": text, "count": len(ids), "examples": [i for i in ids if i][:examples]}
            for text, ids in sorted(groups.items(), key=lambda kv: -len(kv[1]))]


def for_agent(obj, limit: int = LIMIT, where: str = ""):
    """(a copy with every list cut to `limit` items, how many lists were cut). A cut list ends with a
    line saying how many items it has in all and, with `where`, the file that holds them."""
    cut = [0]

    def walk(x):
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            if len(x) > limit:
                cut[0] += 1
                return [walk(v) for v in x[:limit]] + [
                    f"... {len(x) - limit} more: {len(x)} in all, the first {limit} shown" + (f". All of them: {where}" if where else "")]
            return [walk(v) for v in x]
        return x

    return walk(obj), cut[0]


def review_summary(review: dict) -> dict:
    """The counts of a document review: what an agent or an SE needs first when the lists are long."""
    out: dict = {"sections": len(review.get("sections") or []), "chunks": review.get("chunks")}
    reqs = review.get("requirements") or []
    if reqs:
        with_parent = sum(1 for r in reqs if r.get("parents") or r.get("traced_by"))
        out["requirements"] = {"total": len(reqs), "by_level": dict(Counter(r.get("level", "") for r in reqs)),
                               "with_verification_method": sum(1 for r in reqs if r.get("verification")),
                               "linked_to_the_other_level": with_parent}
    if review.get("without_parent") is not None:
        out["software_requirements_with_no_system_requirement"] = len(review["without_parent"])
    cases = review.get("test_cases") or []
    if cases:
        out["test_cases"] = {"total": len(cases), "requirements_verified": len({r["id"] for c in cases for r in c.get("verifies") or []})}
    if review.get("still_untested") is not None:
        out["requirements_still_untested"] = len(review["still_untested"])
    if review.get("unread_requirements"):
        out["requirement_statements_not_read"] = review["unread_requirements"]
    issues = review.get("issues") or []
    out["issues"] = {"total": len(issues), "kinds": len(group_issues(issues))}
    return out


def review_for_agent(review: dict, limit: int = LIMIT, where: str = "") -> dict:
    """A document review as an agent is shown it: the summary first, issues grouped when there are
    many, long lists cut."""
    out = dict(review)
    issues = review.get("issues") or []
    if len(issues) > limit:
        out["issues"] = group_issues(issues)
    compact, cut = for_agent(out, limit, where)
    head = {"summary": review_summary(review)}
    if cut or len(issues) > limit:
        head["note"] = (f"This document is large: lists are cut to their first {limit} items and issues of one kind are "
                        "counted together. Judge it by the summary and the issue kinds; the examples are a sample"
                        + (f". The whole review is in {where}" if where else ""))
    return {**head, **compact}
