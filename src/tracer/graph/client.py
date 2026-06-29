"""graph/client.py — Loom library wrapper for Tracer.

Direct SQLite access via loom.graph.db + loom.graph.repository.
No subprocess, no MCP roundtrip.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from loom.graph.db import DB, resolve_db_path
from loom.graph.repository import Repository

from tracer.models import CallerInfo, ChangedSymbol


@dataclass
class BlastNode:
    """One node in the transitive blast radius."""
    loom_id: str
    name: str
    path: str
    summary: str = ""
    hops: int = 0               # distance from the changed symbol
    has_test_coverage: bool = False
    start_line: int = 0         # Loom-indexed span (for blast-span blame)
    end_line: int = 0
    complexity: str = ""        # Loom cyclomatic class: simple | moderate | complex
    in_degree: int = 0          # CALLS in-degree (how many functions call this node)


@dataclass
class NodeMeta:
    """Lightweight metadata for a resolved changed symbol."""
    complexity: str = ""
    in_degree: int = 0
    ambiguous: bool = False     # True if name resolved to >1 node and was not guessed


class LoomClient:
    def __init__(self, repo_path: str | Path, db_path: str | Path | None = None) -> None:
        self.repo_path = Path(repo_path)
        resolved = Path(db_path) if db_path else resolve_db_path(self.repo_path)
        self._db = DB(path=resolved)
        self._db.connect()
        self._repo = Repository(self._db)

    # ── index lifecycle ──────────────────────────────────────────────────────

    def node_count(self) -> int:
        """Number of live (non-deleted) nodes in this project's graph."""
        conn = self._db.connect()
        return conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE deleted_at IS NULL"
        ).fetchone()[0]

    def ensure_indexed(self, *, force: bool = False) -> tuple[bool, int]:
        """Build/refresh the Loom graph for this repo if needed.

        Returns (did_index, node_count_after). Indexing is incremental (Loom skips
        unchanged files via fingerprints), so refreshing an existing graph is cheap.

        - force=True            → always re-run (refresh to match current files)
        - empty graph           → must index, else blast radius / features are empty
        - populated, not forced → use as-is
        """
        if not force and self.node_count() > 0:
            return False, self.node_count()

        import asyncio

        from loom.indexer.pipeline import index_repo

        asyncio.run(index_repo(self.repo_path, self._repo))
        return True, self.node_count()

    # ── symbol lookup ──────────────────────────────────────────────────────

    def resolve_symbol_id(self, symbol: ChangedSymbol) -> str | None:
        """Resolve a ChangedSymbol to a canonical Loom node ID — no silent guessing.

        Resolution order:
          1. Exact (name, path) — the canonical, unambiguous match.
          2. Path-suffix (name, path LIKE %path) when exactly one match.
          3. Name-only ONLY when exactly one node bears the name.
        If a name is ambiguous (multiple files) and the path doesn't disambiguate,
        return None rather than picking an arbitrary node (which would compute blast /
        defects / coverage for the WRONG symbol).
        """
        conn = self._db.connect()

        exact = conn.execute(
            "SELECT id FROM nodes WHERE name = ? AND path = ? AND deleted_at IS NULL",
            (symbol.name, symbol.path),
        ).fetchall()
        if len(exact) == 1:
            return exact[0][0]
        if len(exact) > 1:
            # Same name+path (e.g. overload / method vs function) — disambiguate by kind.
            by_kind = conn.execute(
                "SELECT id FROM nodes WHERE name = ? AND path = ? AND kind = ? "
                "AND deleted_at IS NULL",
                (symbol.name, symbol.path, symbol.kind),
            ).fetchall()
            return by_kind[0][0] if by_kind else exact[0][0]

        suffix = conn.execute(
            "SELECT id FROM nodes WHERE name = ? AND path LIKE ? AND deleted_at IS NULL",
            (symbol.name, f"%{symbol.path}"),
        ).fetchall()
        if len(suffix) == 1:
            return suffix[0][0]

        name_only = conn.execute(
            "SELECT id FROM nodes WHERE name = ? AND deleted_at IS NULL",
            (symbol.name,),
        ).fetchall()
        if len(name_only) == 1:
            return name_only[0][0]
        return None  # ambiguous — do not guess

    def get_node_meta(self, node_id: str) -> NodeMeta:
        """Return complexity + CALLS in-degree for a resolved node."""
        conn = self._db.connect()
        row = conn.execute(
            "SELECT complexity FROM nodes WHERE id = ? LIMIT 1", (node_id,)
        ).fetchone()
        complexity = (row["complexity"] or "") if row else ""
        indeg = conn.execute(
            "SELECT COUNT(*) FROM edges WHERE to_id = ? AND kind = 'CALLS'", (node_id,)
        ).fetchone()[0]
        return NodeMeta(complexity=complexity, in_degree=indeg)

    # ── transitive blast radius ────────────────────────────────────────────

    def get_blast_radius(
        self, node_id: str, max_depth: int = 5, limit: int = 100
    ) -> list[BlastNode]:
        """Walk ALL transitive callers up to max_depth hops via recursive CTE.

        This is the regression scope: everything that calls the changed symbol,
        directly or indirectly. Includes hop distance so scorer can weight by
        proximity.
        """
        conn = self._db.connect()
        rows = conn.execute(
            """
            WITH RECURSIVE blast(id, hops) AS (
                -- seed: direct callers (hop 1)
                SELECT e.from_id, 1
                FROM edges e
                WHERE e.to_id = ? AND e.kind = 'CALLS'

                UNION

                -- recurse: callers of callers
                SELECT e.from_id, blast.hops + 1
                FROM edges e
                JOIN blast ON e.to_id = blast.id
                WHERE e.kind = 'CALLS'
                  AND blast.hops < ?
            )
            SELECT DISTINCT n.id, n.name, n.path, n.summary,
                   n.start_line, n.end_line, n.complexity,
                   (SELECT COUNT(*) FROM edges e2
                    WHERE e2.to_id = n.id AND e2.kind = 'CALLS') AS in_degree,
                   MIN(blast.hops) AS hops
            FROM blast
            JOIN nodes n ON n.id = blast.id
            WHERE n.deleted_at IS NULL
            GROUP BY n.id
            ORDER BY hops ASC, n.path
            LIMIT ?
            """,
            (node_id, max_depth, limit),
        ).fetchall()

        return [
            BlastNode(
                loom_id=r["id"],
                name=r["name"],
                path=r["path"],
                summary=r["summary"] or "",
                hops=r["hops"],
                start_line=r["start_line"] or 0,
                end_line=r["end_line"] or 0,
                complexity=(r["complexity"] or ""),
                in_degree=r["in_degree"] or 0,
            )
            for r in rows
        ]

    # ── feature entry points ─────────────────────────────────────────────────

    def get_affected_features(
        self, node_id: str, via_symbol: str, max_depth: int = 6
    ) -> list[tuple[str, str, int]]:
        """Return (name, path, hops) for user-facing features reachable from node_id.

        Primary: UI-layer entry points (UI path or *_page/_view name) in the blast radius.
        Fallback: if NO UI feature is found, return call-graph roots (in_degree==0) so a
        backend-only repo still gets a meaningful "top of the chain" target. Test paths
        excluded. The changed node itself is considered too.
        """
        from tracer.features import is_root, is_ui_feature
        from tracer.risk.scorer import _is_test_path  # local import avoids cycle

        blast = self.get_blast_radius(node_id, max_depth=max_depth)
        candidates: list[tuple[str, str, int, int]] = []  # name, path, in_degree, hops

        self_row = self._db.connect().execute(
            "SELECT name, path FROM nodes WHERE id = ? LIMIT 1", (node_id,)
        ).fetchone()
        if self_row:
            self_indeg = self._db.connect().execute(
                "SELECT COUNT(*) FROM edges WHERE to_id = ? AND kind = 'CALLS'", (node_id,)
            ).fetchone()[0]
            candidates.append((self_row["name"], self_row["path"], self_indeg, 0))
        for n in blast:
            candidates.append((n.name, n.path, n.in_degree, n.hops))

        ui = [
            (name, path, hops)
            for name, path, indeg, hops in candidates
            if not _is_test_path(path) and is_ui_feature(name, path)
        ]
        if ui:
            return ui

        # Fallback: graph roots (weaker — only when no UI layer exists).
        return [
            (name, path, hops)
            for name, path, indeg, hops in candidates
            if not _is_test_path(path) and is_root(indeg)
        ]

    # ── coverage ────────────────────────────────────────────────────────────

    def has_test_coverage(self, node_id: str) -> bool:
        conn = self._db.connect()
        row = conn.execute(
            "SELECT 1 FROM edges WHERE to_id = ? AND kind = 'TESTED_BY' LIMIT 1",
            (node_id,),
        ).fetchone()
        return row is not None

    def enrich_blast_coverage(self, nodes: list[BlastNode]) -> None:
        """Mutate has_test_coverage on each BlastNode in place."""
        for n in nodes:
            n.has_test_coverage = self.has_test_coverage(n.loom_id)

    # ── kept for scorer backward compat ────────────────────────────────────

    def get_callers(self, node_id: str, limit: int = 20) -> list[CallerInfo]:
        """One-hop callers — used by scorer for blast radius count signal."""
        conn = self._db.connect()
        rows = conn.execute(
            """
            SELECT n.id, n.name, n.path, n.summary
            FROM edges e
            JOIN nodes n ON n.id = e.from_id
            WHERE e.to_id = ? AND e.kind = 'CALLS'
              AND n.deleted_at IS NULL
            LIMIT ?
            """,
            (node_id, limit),
        ).fetchall()
        return [
            CallerInfo(loom_id=r["id"], name=r["name"], path=r["path"], summary=r["summary"] or "")
            for r in rows
        ]

    def enrich_coverage(self, callers: list[CallerInfo]) -> None:
        for c in callers:
            c.has_test_coverage = self.has_test_coverage(c.loom_id)

    def get_summary(self, node_id: str) -> str:
        conn = self._db.connect()
        row = conn.execute(
            "SELECT summary FROM nodes WHERE id = ? LIMIT 1", (node_id,)
        ).fetchone()
        return (row["summary"] or "") if row else ""

    def close(self) -> None:
        self._db.close()
