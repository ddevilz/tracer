"""Scorer unit tests (pure _score, no Loom/git) — P1 behavior lock.

Asserts:
  - coverage is NEVER a tier driver (only a soft note)
  - reasons match the chosen level (no HIGH-flavoured reason on lower tiers)
  - complexity + defects compose to HIGH
  - in-degree drives wide-blast MEDIUM
  - graded hop decay demotes HIGH→MEDIUM (never nullifies to LOW)
  - direct recurrence is HIGH even at deep hops
  - the directly-changed symbol never sits below MEDIUM
"""

from __future__ import annotations

from tracer.models import Recurrence, RiskLevel
from tracer.risk.scorer import _score


def _direct_recur():
    return [Recurrence("abc1234", "fix: x", "2026-01-01", "diff_reedits_fix", [3])]


def _downstream_recur():
    return [Recurrence("abc1234", "fix: x", "2026-01-01", "blast_node_fix_history", [3])]


# ── coverage is not a gate ───────────────────────────────────────────────────

def test_no_coverage_alone_is_not_high():
    level, reasons = _score(0, 0, has_coverage=False, file_churn=0, hops=0, recurrence=[])
    assert level != RiskLevel.HIGH
    assert any("untested" in r for r in reasons)  # shown as a note


def test_coverage_present_does_not_suppress_high_defects():
    level, _ = _score(0, 2, has_coverage=True, file_churn=0, hops=0, recurrence=[])
    assert level == RiskLevel.HIGH


# ── reasons-match-level ──────────────────────────────────────────────────────

def test_medium_row_has_no_high_flavoured_reason():
    # single defect → MEDIUM; must NOT claim "2 prior defect commits"
    level, reasons = _score(0, 1, has_coverage=True, file_churn=0, hops=0, recurrence=[])
    assert level == RiskLevel.MEDIUM
    assert not any("commits" in r and r.startswith("2 ") for r in reasons)


# ── complexity composition ───────────────────────────────────────────────────

def test_defect_plus_complex_is_high():
    level, _ = _score(0, 1, has_coverage=True, file_churn=0, hops=0,
                      recurrence=[], complexity="complex")
    assert level == RiskLevel.HIGH


def test_complex_alone_is_medium():
    level, reasons = _score(0, 0, has_coverage=True, file_churn=0, hops=0,
                            recurrence=[], complexity="complex")
    assert level == RiskLevel.MEDIUM
    assert any("complex" in r for r in reasons)


# ── wide blast via in-degree ─────────────────────────────────────────────────

def test_wide_blast_is_medium():
    level, reasons = _score(6, 0, has_coverage=True, file_churn=0, hops=1, recurrence=[])
    assert level == RiskLevel.MEDIUM
    assert any("callers" in r for r in reasons)


# ── graded hop decay ─────────────────────────────────────────────────────────

def test_deep_hop_demotes_high_defects_to_medium_not_low():
    near, _ = _score(0, 2, has_coverage=True, file_churn=0, hops=1, recurrence=[])
    far, _ = _score(0, 2, has_coverage=True, file_churn=0, hops=3, recurrence=[])
    assert near == RiskLevel.HIGH
    assert far == RiskLevel.MEDIUM  # demoted one tier, NOT nullified to LOW


def test_recurrence_is_high_even_at_deep_hops():
    level, _ = _score(0, 0, has_coverage=True, file_churn=0, hops=5,
                      recurrence=_direct_recur())
    assert level == RiskLevel.HIGH


def test_downstream_recurrence_is_at_least_medium():
    level, _ = _score(0, 0, has_coverage=True, file_churn=0, hops=2,
                      recurrence=_downstream_recur())
    assert level == RiskLevel.MEDIUM


# ── changed-symbol floor ─────────────────────────────────────────────────────

def test_changed_symbol_never_below_medium():
    level, _ = _score(0, 0, has_coverage=True, file_churn=0, hops=0,
                      recurrence=[], is_changed=True)
    assert level == RiskLevel.MEDIUM


def test_blast_node_with_no_signal_is_low():
    level, _ = _score(0, 0, has_coverage=True, file_churn=0, hops=2,
                      recurrence=[], is_changed=False)
    assert level == RiskLevel.LOW
