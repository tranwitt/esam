"""
Graph store on plain PostgreSQL tables and recursive CTEs (the pilot design).

Two tables, graph_vertices and graph_edges. The UNIQUE index on edges matters:
without it `ON CONFLICT DO NOTHING` never fires and every reload duplicates
every edge. The tables may share a database with the vector chunks.

Each query is a named constant so lesson 04 can print it beside its results.
"""

import json

from ..baseline import Baseline
from .base import GraphStore

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS graph_vertices (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    label      TEXT NOT NULL,
    properties JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- The entity id ("SUB-BRK-ECU") lives in properties->>'id' and must be unique.
CREATE UNIQUE INDEX IF NOT EXISTS idx_gv_entity_id ON graph_vertices ((properties->>'id'));
CREATE INDEX IF NOT EXISTS idx_gv_label ON graph_vertices (label);

CREATE TABLE IF NOT EXISTS graph_edges (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    from_id    UUID NOT NULL REFERENCES graph_vertices(id) ON DELETE CASCADE,
    to_id      UUID NOT NULL REFERENCES graph_vertices(id) ON DELETE CASCADE,
    type       TEXT NOT NULL,
    properties JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- THE FIX: one edge per (from, to, type, message). Two different J1939
-- messages between the same pair are two edges; the same one loaded twice is one.
CREATE UNIQUE INDEX IF NOT EXISTS idx_ge_unique
    ON graph_edges (from_id, to_id, type, (COALESCE(properties->>'message', '')));
-- Recursive walks join on from_id and to_id over and over; index both.
CREATE INDEX IF NOT EXISTS idx_ge_from ON graph_edges (from_id, type);
CREATE INDEX IF NOT EXISTS idx_ge_to   ON graph_edges (to_id, type);
"""

UPSERT_VERTEX = """
INSERT INTO graph_vertices (label, properties)
VALUES (%(label)s, %(props)s::jsonb)
ON CONFLICT ((properties->>'id'))
DO UPDATE SET label = EXCLUDED.label, properties = EXCLUDED.properties, updated_at = now()
"""

# Edges are given by ENTITY ids; the sub-selects turn them into vertex UUIDs.
UPSERT_EDGE = """
INSERT INTO graph_edges (from_id, to_id, type, properties)
SELECT f.id, t.id, %(type)s, %(props)s::jsonb
FROM graph_vertices f, graph_vertices t
WHERE f.properties->>'id' = %(from_eid)s AND t.properties->>'id' = %(to_eid)s
ON CONFLICT (from_id, to_id, type, (COALESCE(properties->>'message', '')))
DO UPDATE SET properties = EXCLUDED.properties
"""

# ─────────────────────────────────────────────────────────────────────────────
# Q1: DESCENDANTS. Walk down the tree.
#
# A recursive CTE has two halves joined by UNION ALL:
#   * the anchor runs once: "start here"
#   * the recursive part joins the rows of the previous round to their
#     neighbours, again and again, until a round finds nothing new.
#
# A child points at its parent (child -PART_OF-> parent), so going down means
# finding edges whose to_id is the current row.
#
# `path` is the list of ids from the start to this row. ORDER BY path prints
# an indented tree, and `NOT ... = ANY(path)` stops the walk on a cycle.
# ─────────────────────────────────────────────────────────────────────────────
DESCENDANTS = """
WITH RECURSIVE tree AS (
    -- anchor: the starting vertex
    SELECT v.id, v.label, v.properties, 0 AS depth,
           ARRAY[v.properties->>'id'] AS path
    FROM graph_vertices v
    WHERE v.properties->>'id' = %(start)s

    UNION ALL

    -- recursive step: every vertex that is PART_OF something already found
    SELECT c.id, c.label, c.properties, t.depth + 1,
           t.path || (c.properties->>'id')
    FROM tree t
    JOIN graph_edges e    ON e.to_id = t.id AND e.type = 'PART_OF'
    JOIN graph_vertices c ON c.id = e.from_id
    WHERE NOT (c.properties->>'id') = ANY(t.path)
)
SELECT depth, label,
       properties->>'id'       AS eid,
       properties->>'name'     AS name,
       properties->>'wbs_code' AS wbs_code,
       properties->>'os_class' AS os_class,
       (properties->>'safety_critical')::boolean AS safety_critical
FROM tree
ORDER BY path
"""

# ─────────────────────────────────────────────────────────────────────────────
# Q2: ANCESTORS. From a document up to the vehicle.
#
# The first hop is owner -HAS_ARTIFACT-> document, the rest are PART_OF, so
# the recursive step accepts either edge type and a CASE picks the right end.
# ─────────────────────────────────────────────────────────────────────────────
ANCESTORS = """
WITH RECURSIVE up AS (
    SELECT v.id, v.label, v.properties, 0 AS depth, ARRAY[v.properties->>'id'] AS path
    FROM graph_vertices v
    WHERE v.properties->>'id' = %(start)s

    UNION ALL

    SELECT p.id, p.label, p.properties, u.depth + 1, u.path || (p.properties->>'id')
    FROM up u
    JOIN graph_edges e ON (e.type = 'PART_OF'      AND e.from_id = u.id)   -- child -> parent
                       OR (e.type = 'HAS_ARTIFACT' AND e.to_id   = u.id)   -- artifact -> owner
    JOIN graph_vertices p
      ON p.id = CASE WHEN e.type = 'PART_OF' THEN e.to_id ELSE e.from_id END
    WHERE NOT (p.properties->>'id') = ANY(u.path)
)
SELECT depth, label,
       properties->>'id'       AS eid,
       properties->>'name'     AS name,
       properties->>'wbs_code' AS wbs_code
FROM up
ORDER BY depth
"""

# ─────────────────────────────────────────────────────────────────────────────
# Q3: IMPACT. "If this subsystem changes message X, who is affected?"
#
# Follow INTERFACES_WITH edges outward, hop after hop. Each path carries:
#   * `via`: the message on the last hop
#   * `weakest`: 'candidate' if any hop is unconfirmed, so an impact that
#     rests on an unreviewed link is reported as such.
#
# A LATERAL sub-query then collects each reached subsystem's documents:
# what to re-review.
# ─────────────────────────────────────────────────────────────────────────────
IMPACT = """
WITH RECURSIVE reach AS (
    SELECT v.id, 0 AS depth, ARRAY[v.properties->>'id'] AS path,
           'confirmed'::text AS weakest, ''::text AS via
    FROM graph_vertices v
    WHERE v.properties->>'id' = %(start)s

    UNION ALL

    SELECT n.id, r.depth + 1, r.path || (n.properties->>'id'),
           CASE WHEN r.weakest = 'candidate' OR e.properties->>'status' = 'candidate'
                THEN 'candidate' ELSE 'confirmed' END,
           e.properties->>'message'
    FROM reach r
    JOIN graph_edges e    ON e.from_id = r.id AND e.type = 'INTERFACES_WITH'
    JOIN graph_vertices n ON n.id = e.to_id
    WHERE r.depth < %(max_depth)s
      AND NOT (n.properties->>'id') = ANY(r.path)
      AND (%(message)s::text IS NULL OR e.properties->>'message' = %(message)s::text)
)
SELECT r.depth,
       v.properties->>'id'   AS eid,
       v.properties->>'name' AS name,
       (v.properties->>'safety_critical')::boolean AS safety_critical,
       r.weakest             AS status,
       r.via                 AS message,
       array_to_string(r.path, ' -> ') AS path,
       docs.artifacts
FROM reach r
JOIN graph_vertices v ON v.id = r.id
LEFT JOIN LATERAL (
    SELECT COALESCE(array_agg(a.properties->>'id' ORDER BY a.properties->>'id'), '{}') AS artifacts
    FROM graph_edges h
    JOIN graph_vertices a ON a.id = h.to_id
    WHERE h.from_id = r.id AND h.type = 'HAS_ARTIFACT'
) docs ON true
WHERE r.depth > 0
ORDER BY r.depth, eid
"""

# ─────────────────────────────────────────────────────────────────────────────
# ORIGINS. Where does a message come from?
# A vertex that sends the message and does not receive it. (The backbone also
# sends EBC1 on, but receives it first: a relay.) Lesson 05 starts impact
# walks here.
# ─────────────────────────────────────────────────────────────────────────────
MESSAGE_ORIGINS = """
SELECT DISTINCT v.properties->>'id' AS eid, v.properties->>'name' AS name
FROM graph_edges e
JOIN graph_vertices v ON v.id = e.from_id
WHERE e.type = 'INTERFACES_WITH' AND e.properties->>'message' = %(message)s
  AND NOT EXISTS (
      SELECT 1 FROM graph_edges i
      WHERE i.to_id = v.id AND i.type = 'INTERFACES_WITH'
        AND i.properties->>'message' = %(message)s
  )
ORDER BY eid
"""

# ─────────────────────────────────────────────────────────────────────────────
# Q4: GAPS. Subsystems with no document of a given type.
# Not recursive: a one-hop anti-join (NOT EXISTS). Vector search cannot answer
# this, because missing text has no vector.
# ─────────────────────────────────────────────────────────────────────────────
ARTIFACT_GAPS = """
SELECT s.properties->>'id'   AS eid,
       s.properties->>'name' AS name,
       (s.properties->>'safety_critical')::boolean AS safety_critical,
       sys.properties->>'wbs_code' AS wbs_code
FROM graph_vertices s
JOIN graph_edges po     ON po.from_id = s.id AND po.type = 'PART_OF'
JOIN graph_vertices sys ON sys.id = po.to_id
WHERE s.label = 'Subsystem'
  AND NOT EXISTS (
      SELECT 1
      FROM graph_edges h
      JOIN graph_vertices a ON a.id = h.to_id
      WHERE h.from_id = s.id AND h.type = 'HAS_ARTIFACT'
        AND a.properties->>'artifact_type' = %(artifact_type)s
  )
ORDER BY wbs_code, eid
"""


# ─────────────────────────────────────────────────────────────────────────────
# TRACEABILITY. Requirements and test cases (esamkit/traceability.py).
# One-hop anti-joins and counts: "which requirement has no test?"
# ─────────────────────────────────────────────────────────────────────────────
UNTESTED_REQUIREMENTS = """
SELECT r.properties->>'id'              AS eid,
       r.properties->>'name'            AS name,
       COALESCE(r.properties->>'level', CASE WHEN left(r.properties->>'id', 3) = 'SW-' THEN 'software' ELSE 'system' END) AS level,
       r.properties->>'subsystem'       AS subsystem,
       r.properties->>'source_artifact' AS document
FROM graph_vertices r
WHERE r.label = 'Requirement'
  AND NOT EXISTS (SELECT 1 FROM graph_edges v WHERE v.to_id = r.id AND v.type = 'VERIFIES')
ORDER BY eid
"""

VERIFIED_BY = """
SELECT t.properties->>'id'              AS eid,
       t.properties->>'name'            AS name,
       t.properties->>'method'          AS method,
       t.properties->>'source_artifact' AS document
FROM graph_vertices r
JOIN graph_edges v    ON v.to_id = r.id AND v.type = 'VERIFIES'
JOIN graph_vertices t ON t.id = v.from_id
WHERE r.properties->>'id' = %(req)s
ORDER BY eid
"""

TRACE_SUMMARY = """
SELECT s.properties->>'id'   AS eid,
       s.properties->>'name' AS name,
       s.label               AS label,
       COALESCE((s.properties->>'safety_critical')::boolean, false) AS safety_critical,
       count(r.id)           AS requirements,
       count(r.id) FILTER (WHERE EXISTS (
           SELECT 1 FROM graph_edges v WHERE v.to_id = r.id AND v.type = 'VERIFIES')) AS verified,
       -- the same two numbers, split by the requirement's level (traceability.classify). A requirement loaded
       -- before levels existed has none: it is read from its id (SW-… software, anything else system).
       count(r.id) FILTER (WHERE COALESCE(r.properties->>'level', CASE WHEN left(r.properties->>'id', 3) = 'SW-' THEN 'software' ELSE 'system' END) = 'system') AS system_requirements,
       count(r.id) FILTER (WHERE COALESCE(r.properties->>'level', CASE WHEN left(r.properties->>'id', 3) = 'SW-' THEN 'software' ELSE 'system' END) = 'system' AND EXISTS (
           SELECT 1 FROM graph_edges v WHERE v.to_id = r.id AND v.type = 'VERIFIES')) AS system_verified,
       count(r.id) FILTER (WHERE COALESCE(r.properties->>'level', CASE WHEN left(r.properties->>'id', 3) = 'SW-' THEN 'software' ELSE 'system' END) = 'software') AS software_requirements,
       count(r.id) FILTER (WHERE COALESCE(r.properties->>'level', CASE WHEN left(r.properties->>'id', 3) = 'SW-' THEN 'software' ELSE 'system' END) = 'software' AND EXISTS (
           SELECT 1 FROM graph_edges v WHERE v.to_id = r.id AND v.type = 'VERIFIES')) AS software_verified
FROM graph_vertices s
LEFT JOIN graph_edges a    ON a.to_id = s.id AND a.type = 'ALLOCATED_TO'
LEFT JOIN graph_vertices r ON r.id = a.from_id AND r.label = 'Requirement'
WHERE s.label IN ('Subsystem', 'System', 'Variant')      -- a system requirement is allocated to its SSDD's system or variant
GROUP BY s.id
ORDER BY eid
"""

# ─────────────────────────────────────────────────────────────────────────────
# SNAPSHOT. The whole graph, for drawing it (the Cockpit's Graph tab), with
# database UUIDs replaced by entity ids.
# ─────────────────────────────────────────────────────────────────────────────
SNAPSHOT_VERTICES = """
SELECT properties->>'id' AS eid, label, properties AS props
FROM graph_vertices
ORDER BY label, eid
"""

SNAPSHOT_EDGES = """
SELECT e.type,
       f.properties->>'id' AS from_eid,
       t.properties->>'id' AS to_eid,
       e.properties        AS props
FROM graph_edges e
JOIN graph_vertices f ON f.id = e.from_id
JOIN graph_vertices t ON t.id = e.to_id
ORDER BY e.type, from_eid, to_eid
"""

class PostgresCTEGraphStore(GraphStore):
    def __init__(self, dsn: str):
        if not dsn:
            raise ValueError("ESAM_PG_DSN (or ESAM_GRAPH_DSN) must be set")
        import psycopg
        from psycopg.rows import dict_row

        self._conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self._conn.execute(SCHEMA)

    def _rows(self, sql: str, **params) -> list[dict]:
        return self._conn.execute(sql, params).fetchall()

    def _count(self) -> dict:
        return {
            "vertices": self._conn.execute("SELECT count(*) AS n FROM graph_vertices").fetchone()["n"],
            "edges": self._conn.execute("SELECT count(*) AS n FROM graph_edges").fetchone()["n"],
        }

    def load(self, baseline: Baseline) -> dict:
        # One transaction: a baseline loads completely or not at all, so the
        # graph is never left half-updated.
        # Sent in batches (executemany pipelines the statements): a document with thousands of
        # requirements is tens of thousands of rows, and one round trip per row would take minutes.
        with self._conn.transaction(), self._conn.cursor() as cur:
            if baseline.vertices:
                cur.executemany(UPSERT_VERTEX, [{"label": v.label, "props": json.dumps(v.props)} for v in baseline.vertices])
            if baseline.edges:
                cur.executemany(UPSERT_EDGE, [{"type": e.type, "props": json.dumps(e.props),
                                               "from_eid": e.from_eid, "to_eid": e.to_eid} for e in baseline.edges])
        return self._count()

    def reset(self) -> None:
        self._conn.execute("TRUNCATE graph_edges, graph_vertices")

    def descendants(self, eid: str) -> list[dict]:
        return self._rows(DESCENDANTS, start=eid)

    def ancestors(self, eid: str) -> list[dict]:
        return self._rows(ANCESTORS, start=eid)

    def impact(self, eid: str, message: str | None = None, max_depth: int = 5) -> list[dict]:
        return self._rows(IMPACT, start=eid, message=message, max_depth=max_depth)

    def message_origins(self, message: str) -> list[dict]:
        return self._rows(MESSAGE_ORIGINS, message=message)

    def artifact_gaps(self, artifact_type: str) -> list[dict]:
        return self._rows(ARTIFACT_GAPS, artifact_type=artifact_type)

    def snapshot(self) -> dict:
        return {"vertices": self._rows(SNAPSHOT_VERTICES), "edges": self._rows(SNAPSHOT_EDGES)}

    def fingerprint(self) -> str:
        # Every load writes its rows anew, so the counts and the newest row say whether anything changed.
        v = self._conn.execute("SELECT count(*) AS n, max(created_at) AS made, max(updated_at) AS changed FROM graph_vertices").fetchone()
        e = self._conn.execute("SELECT count(*) AS n, max(created_at) AS made FROM graph_edges").fetchone()
        return f"{v['n']}:{v['made']}:{v['changed']}:{e['n']}:{e['made']}"

    def remove_derived(self, source_artifact: str) -> int:
        cur = self._conn.execute(
            "DELETE FROM graph_vertices WHERE label IN ('Requirement', 'TestCase') "
            "AND properties->>'source_artifact' = %(src)s", {"src": source_artifact})
        return cur.rowcount

    def existing_ids(self, label: str) -> set[str]:
        return {r["eid"] for r in self._rows(
            "SELECT properties->>'id' AS eid FROM graph_vertices WHERE label = %(label)s", label=label)}

    def untested_requirements(self) -> list[dict]:
        return self._rows(UNTESTED_REQUIREMENTS)

    def verified_by(self, requirement_id: str) -> list[dict]:
        return self._rows(VERIFIED_BY, req=requirement_id)

    def trace_summary(self) -> list[dict]:
        return self._rows(TRACE_SUMMARY)
