"""Shared data models across Tracer pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class RiskLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


@dataclass
class ChangedSymbol:
    """A function/method/class touched by the diff."""
    name: str
    path: str          # repo-relative path
    kind: str          # function | method | class
    loom_id: str = ""  # resolved after Loom lookup
    start_line: int = 0  # span in its source-of-record (head for adds, base for deletes)
    end_line: int = 0
    side: str = "head"   # "head" = found in post-image, "base" = found only in pre-image
    via_deletion: bool = False  # True if surfaced because lines were removed from it


@dataclass
class CallerInfo:
    """A symbol that calls a changed symbol."""
    loom_id: str
    name: str
    path: str
    summary: str = ""
    has_test_coverage: bool = False


@dataclass
class DefectRecord:
    """A bug-fix commit that touched a file."""
    commit_sha: str
    message: str
    file_path: str
    date: str


@dataclass
class Recurrence:
    """A deterministic link between a current change and a prior fix on the same lines.

    overlap_kind:
      "diff_reedits_fix"      — the current diff modifies/deletes lines a prior fix authored
                                (strongest signal: you are re-touching previously-fixed code)
      "blast_node_fix_history" — a downstream caller's own body was previously fixed
                                (fragile-downstream signal)
    """
    fix_sha: str
    fix_msg: str
    fix_date: str
    overlap_kind: str
    lines: list[int] = field(default_factory=list)  # the overlapping line numbers (base coords)


@dataclass
class RiskRow:
    """One entry in the risk report — a symbol that needs testing."""
    symbol_name: str
    path: str
    risk: RiskLevel
    reasons: list[str] = field(default_factory=list)
    callers: list[CallerInfo] = field(default_factory=list)
    defect_count: int = 0
    has_coverage: bool = False
    hops_from_change: int = 0  # 0 = directly changed, 1+ = blast radius depth
    recurrence: list[Recurrence] = field(default_factory=list)


@dataclass
class FuzzyLink:
    """AI-suggested link: a test description mapped to a code symbol."""
    test_description: str
    suggested_symbol: str
    suggested_path: str
    confidence: float          # 0.0–1.0
    reasoning: str = ""        # one sentence from AI


@dataclass
class Feature:
    """A user-facing entry point (screen / page / flow) reachable from a change.

    Derived deterministically: an entry point in the blast radius (no incoming CALLS,
    or a UI-path file). `label` is the humanized, QA-readable feature name.
    """
    name: str        # symbol name, e.g. "tax_settings_page"
    label: str       # humanized, e.g. "Tax Settings"
    path: str
    via_symbol: str  # which changed symbol reaches it
    hops: int = 0    # distance from the change


@dataclass
class RiskReport:
    """Full output of the Tracer pipeline, ready for narration."""
    repo_path: str
    diff_summary: str          # e.g. "3 files, 12 symbols changed"
    risk_rows: list[RiskRow] = field(default_factory=list)
    fuzzy_links: list[FuzzyLink] = field(default_factory=list)
    affected_features: list[Feature] = field(default_factory=list)
    raw_error: str = ""        # non-fatal pipeline errors
