"""
The GraphStore interface.

A vector store answers "what text is similar to this?". A graph store
answers "what is connected to this, and how?".

The pilot implements it with two tables and recursive CTEs; a full
deployment may use JanusGraph. Callers see only this interface, so a new
engine is one new class. Every query returns plain dicts.
"""

from abc import ABC, abstractmethod

from ..baseline import Baseline


class GraphStore(ABC):
    @abstractmethod
    def load(self, baseline: Baseline) -> dict:
        """Upsert all vertices and edges. Idempotent: loading the same baseline
        twice changes nothing. Returns counts {"vertices": n, "edges": m}."""

    @abstractmethod
    def reset(self) -> None:
        """Drop all graph data."""

    @abstractmethod
    def descendants(self, eid: str) -> list[dict]:
        """Walk DOWN the decomposition from `eid` (e.g. the whole WBS tree)."""

    @abstractmethod
    def ancestors(self, eid: str) -> list[dict]:
        """Walk UP from `eid` (an artifact or subsystem) to the vehicle root."""

    @abstractmethod
    def impact(self, eid: str, message: str | None = None, max_depth: int = 5) -> list[dict]:
        """Everything reachable from `eid` along INTERFACES_WITH edges
        (optionally only edges carrying `message`), with the path taken and
        whether every hop on it is confirmed."""

    @abstractmethod
    def message_origins(self, message: str) -> list[dict]:
        """Subsystems that SEND `message` but don't receive it from anyone:
        where the message originates, and so where an impact walk must start."""

    @abstractmethod
    def artifact_gaps(self, artifact_type: str) -> list[dict]:
        """Subsystems that have NO artifact of the given type (e.g. 'icd')."""

    @abstractmethod
    def snapshot(self) -> dict:
        """Every vertex and edge, keyed by entity id:
        {"vertices": [{eid, label, props}], "edges": [{type, from_eid, to_eid, props}]}.
        For drawing the whole graph. Fine for thousands of vertices."""

    def fingerprint(self) -> str:
        """A short text that changes whenever the graph's content does. The Cockpit asks for it every few
        seconds to know when to draw again, so a store should answer it cheaply (this default reads everything)."""
        import hashlib
        import json
        return hashlib.sha256(json.dumps(self.snapshot(), sort_keys=True, default=str).encode()).hexdigest()[:16]

    # ── Traceability (requirements and test cases; see esamkit/traceability.py) ──

    @abstractmethod
    def remove_derived(self, source_artifact: str) -> int:
        """Delete the Requirement/TestCase vertices (and their edges) that came
        from one document, before that document is reloaded. Returns how many."""

    @abstractmethod
    def existing_ids(self, label: str) -> set[str]:
        """Entity ids of every vertex with this label."""

    @abstractmethod
    def untested_requirements(self) -> list[dict]:
        """Requirements no test case VERIFIES, with their level (system |
        software), what they are allocated to (`subsystem`) and their document."""

    @abstractmethod
    def verified_by(self, requirement_id: str) -> list[dict]:
        """Test cases that VERIFY the requirement, with the document each is in."""

    @abstractmethod
    def trace_summary(self) -> list[dict]:
        """Per subsystem, system and variant: how many requirements are allocated
        to it and how many a test case verifies, in total and by level
        (system_requirements / system_verified, software_requirements / software_verified)."""
