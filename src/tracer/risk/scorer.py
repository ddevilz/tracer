"""risk/scorer.py — deterministic risk scoring via transitive blast radius.

Pipeline:
  changed symbol → Loom blast radius (all transitive callers, up to N hops)
                 → symbol-level git defect history (blame-at-base)
                 → defect-recurrence overlap (re-edited fix lines)
                 → coverage check per node
                 → RiskRow list sorted HIGH → MEDIUM → LOW

No AI. Rules only. Recurrence overlap is the single deterministic HIGH promotion and is
evaluated ABOVE the hop-distance gate.
"""

from __future__ import annotations

import re
from pathlib import Path

from tracer.diff.parser import FileDiff
from tracer.graph.client import BlastNode, LoomClient
from tracer.history.git import churn, symbol_defect_commits
from tracer.models import ChangedSymbol, Recurrence, RiskLevel, RiskRow
from tracer.recurrence.detect import detect_for_blast_node, detect_for_changed_symbol

_RISK_ORDER = {RiskLevel.HIGH: 0, RiskLevel.MEDIUM: 1, RiskLevel.LOW: 2}

# Scoring thresholds
_HIGH_DEFECTS = 2    # ≥2 defect commits → HIGH
_HIGH_CALLERS = 5    # ≥5 direct callers → HIGH (wide blast)
_HIGH_CHURN = 10     # ≥10 commits on file → HIGH
_MEDIUM_DEFECTS = 1

# Never surface test infrastructure as regression targets
_TEST_PATH = re.compile(
    r"(^|[/\\])tests?[/\\]|_test\.(py|ts|js|java)$|test_[^/\\]+\.(py|ts|js)$",
    re.IGNORECASE,
)


def _is_test_path(path: str) -> bool:
    return bool(_TEST_PATH.search(path))


def _recurrence_reason(rec: list[Recurrence]) -> str:
    """One reason string citing the literal fix the QA lead can `git show`."""
    r = rec[0]
    base = f"re-edits code last fixed by {r.fix_sha}"
    if r.fix_date:
        base += f" ({r.fix_date})"
    if r.fix_msg:
        base += f": {r.fix_msg}"
    return base


def _score(
    in_degree: int,
    defect_count: int,
    has_coverage: bool,
    file_churn: int,
    hops: int,
    recurrence: list[Recurrence],
    complexity: str = "",
    is_changed: bool = False,
) -> tuple[RiskLevel, list[str]]:
    """Deterministic tier + reasons. Coverage is a soft note, NEVER a tier driver.

    Reasons-match-level: a reason appears only when its predicate justifies the chosen
    tier — no advertising a HIGH-flavoured reason on a MEDIUM/LOW row.
    """
    direct_recur = [r for r in recurrence if r.overlap_kind == "diff_reedits_fix"]
    downstream_recur = [r for r in recurrence if r.overlap_kind == "blast_node_fix_history"]
    is_complex = complexity.lower() == "complex"

    # ── Recurrence — the only deterministic HIGH promotion, immune to hop distance ──
    if direct_recur:
        return RiskLevel.HIGH, _with_coverage([_recurrence_reason(direct_recur)], has_coverage)

    # ── Collect tier-justifying signals ──
    high_signals: list[str] = []
    if defect_count >= _HIGH_DEFECTS:
        high_signals.append(f"{defect_count} prior defect commits")
    if defect_count >= _MEDIUM_DEFECTS and is_complex:
        high_signals.append(f"{defect_count} prior defect(s) in a complex function")

    med_signals: list[str] = []
    if downstream_recur:
        med_signals.append(_recurrence_reason(downstream_recur))
    if defect_count >= _MEDIUM_DEFECTS and not high_signals:
        med_signals.append(f"{defect_count} prior defect commit")
    if in_degree >= _HIGH_CALLERS:
        med_signals.append(f"{in_degree} callers (wide blast radius)")
    if is_complex and defect_count < _MEDIUM_DEFECTS:
        med_signals.append("complex function (high cyclomatic)")
    if file_churn >= _HIGH_CHURN:
        med_signals.append(f"high-churn file ({file_churn} commits)")

    # ── Pick tier from the signals that actually fired ──
    if high_signals:
        tier, reasons = RiskLevel.HIGH, high_signals
    elif med_signals:
        tier, reasons = RiskLevel.MEDIUM, med_signals
    else:
        tier, reasons = RiskLevel.LOW, []

    # Graded hop decay: distant HIGH drops ONE tier (to MEDIUM), never nullified.
    if tier == RiskLevel.HIGH and hops >= 3:
        tier = RiskLevel.MEDIUM

    # The directly-changed symbol is never below MEDIUM — QA should eyeball what moved.
    if is_changed and tier == RiskLevel.LOW:
        tier, reasons = RiskLevel.MEDIUM, reasons or ["directly changed by this diff"]

    if tier == RiskLevel.LOW and not reasons:
        reasons = ["low risk"]

    return tier, _with_coverage(reasons, has_coverage)


def _with_coverage(reasons: list[str], has_coverage: bool) -> list[str]:
    """Append a soft, honestly-labelled coverage note. Never a tier driver."""
    if not has_coverage:
        return [*reasons, "untested (file-level coverage)"]
    return reasons


def score(
    changed_symbols: list[ChangedSymbol],
    loom: LoomClient,
    repo_path: str | Path,
    blast_depth: int = 5,
    base_ref: str = "HEAD",
    file_diffs: list[FileDiff] | None = None,
) -> list[RiskRow]:
    """Produce sorted RiskRow list.

    For each changed symbol:
      - Emit a row for the symbol itself (hops=0), with recurrence overlap
      - Walk transitive blast radius up to blast_depth hops
      - Emit a row per unique node in the blast radius (excluding test paths
        and same-file siblings), checking each for fix-history recurrence
    """
    rows: list[RiskRow] = []
    seen_ids: set[str] = set()
    diff_by_path = {fd.path: fd for fd in (file_diffs or [])}

    for sym in changed_symbols:
        node_id = loom.resolve_symbol_id(sym)
        if node_id:
            sym.loom_id = node_id

        direct_callers = (
            [c for c in loom.get_callers(node_id) if not _is_test_path(c.path)]
            if node_id else []
        )

        has_cov = loom.has_test_coverage(node_id) if node_id else False
        defects = symbol_defect_commits(repo_path, sym, base_ref)
        file_churn = churn(repo_path, sym.path)
        meta = loom.get_node_meta(node_id) if node_id else None
        complexity = meta.complexity if meta else ""

        # Recurrence: does the diff re-edit fix-authored lines in this symbol?
        fd = diff_by_path.get(sym.path)
        recur = (
            detect_for_changed_symbol(repo_path, base_ref, fd, sym) if fd else []
        )

        key = node_id or f"{sym.path}:{sym.name}"
        if key not in seen_ids:
            seen_ids.add(key)
            level, reasons = _score(
                len(direct_callers), len(defects), has_cov, file_churn, 0, recur,
                complexity=complexity, is_changed=True,
            )
            rows.append(RiskRow(
                symbol_name=sym.name,
                path=sym.path,
                risk=level,
                reasons=reasons,
                callers=direct_callers,
                defect_count=len(defects),
                has_coverage=has_cov,
                hops_from_change=0,
                recurrence=recur,
            ))

        if not node_id:
            continue

        blast: list[BlastNode] = loom.get_blast_radius(node_id, max_depth=blast_depth)
        loom.enrich_blast_coverage(blast)

        for node in blast:
            if node.loom_id in seen_ids:
                continue
            if _is_test_path(node.path):
                continue
            if node.path == sym.path:
                continue

            seen_ids.add(node.loom_id)

            node_sym = ChangedSymbol(name=node.name, path=node.path, kind="function")
            node_defects = symbol_defect_commits(repo_path, node_sym, base_ref)
            node_churn = churn(repo_path, node.path)
            node_recur = detect_for_blast_node(repo_path, base_ref, node.path, node.name)

            n_level, n_reasons = _score(
                node.in_degree, len(node_defects), node.has_test_coverage, node_churn,
                node.hops, node_recur, complexity=node.complexity, is_changed=False,
            )
            rows.append(RiskRow(
                symbol_name=node.name,
                path=node.path,
                risk=n_level,
                reasons=n_reasons,
                callers=[],
                defect_count=len(node_defects),
                has_coverage=node.has_test_coverage,
                hops_from_change=node.hops,
                recurrence=node_recur,
            ))

    # Recurrence rows sort first within their tier.
    rows.sort(key=lambda r: (
        _RISK_ORDER[r.risk],
        0 if r.recurrence else 1,
        r.hops_from_change,
        -r.defect_count,
    ))
    return rows
