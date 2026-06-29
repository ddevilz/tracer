"""recurrence/detect.py — deterministic defect-recurrence detection.

Two signals, both grounded in git blame at the diff base (NO AI):

  diff_reedits_fix        the current diff modifies/deletes a line that a prior
                          FIX commit authored — you are re-touching previously-fixed code.
                          Strongest, lowest-false-positive signal.

  blast_node_fix_history  a downstream caller's own body contains lines authored by a
                          prior fix — the change may re-trigger that function's old bug.

Both are gated by:
  - fix-shape corroboration (blame.fix_shas rejects pure-addition "fixes")
  - a whitespace/comment/delimiter pre-gate (blank, comment-only, and bare-bracket
    lines never count as overlap — they are noise, not logic)

The detector NEVER decides risk level — it returns facts. The scorer applies the rule.
"""

from __future__ import annotations

import re
from pathlib import Path

from tracer.diff.parser import FileDiff
from tracer.diff.symbols import _EXT_LANG, _extract
from tracer.history.blame import base_source, blame_lines, fix_shas
from tracer.models import ChangedSymbol, Recurrence

# Lines that are pure noise — never count toward an overlap.
_COMMENT_PREFIXES = ("#", "//", "/*", "*", "*/", '"""', "'''")
_BARE_DELIMS = re.compile(r"^[\s{}()\[\];,]*$")


def _is_noise(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if _BARE_DELIMS.match(stripped):
        return True
    return any(stripped.startswith(p) for p in _COMMENT_PREFIXES)


def _meaningful(lines: set[int], source_lines: list[str]) -> set[int]:
    """Drop blank / comment-only / bare-delimiter lines from a line set."""
    out: set[int] = set()
    for ln in lines:
        if 1 <= ln <= len(source_lines) and not _is_noise(source_lines[ln - 1]):
            out.add(ln)
    return out


def _group_by_fix(
    overlap_lines: set[int],
    blame: dict[int, str],
    fixes: dict[str, str],
    dates: dict[str, str],
    kind: str,
) -> list[Recurrence]:
    """Bucket overlapping lines by the fix SHA that authored them."""
    by_sha: dict[str, list[int]] = {}
    for ln in sorted(overlap_lines):
        sha = blame.get(ln)
        if sha in fixes:
            by_sha.setdefault(sha, []).append(ln)
    return [
        Recurrence(
            fix_sha=sha[:7],
            fix_msg=fixes[sha],
            fix_date=dates.get(sha, ""),
            overlap_kind=kind,
            lines=lines,
        )
        for sha, lines in by_sha.items()
    ]


def _span_in_base(repo: Path, base_ref: str, path: str, name: str) -> tuple[int, int] | None:
    """Re-extract a symbol's line span from the BASE source so it aligns with blame."""
    src = base_source(repo, base_ref, path)
    if not src:
        return None
    lang = _EXT_LANG.get(Path(path).suffix.lower(), "")
    all_lines = set(range(1, len(src.splitlines()) + 1))
    match = next((s for s in _extract(src, lang, all_lines) if s[0] == name), None)
    return (match[2], match[3]) if match else None


def _fix_dates(repo: Path, shas: list[str]) -> dict[str, str]:
    from tracer.history.git import _git
    out: dict[str, str] = {}
    for sha in shas:
        out[sha] = _git(repo, "show", "-s", "--format=%as", sha).strip()
    return out


def detect_for_changed_symbol(
    repo_path: str | Path,
    base_ref: str,
    file_diff: FileDiff,
    symbol: ChangedSymbol,
) -> list[Recurrence]:
    """Signal `diff_reedits_fix`: does the diff re-touch fix-authored lines in this symbol?"""
    repo = Path(repo_path)
    path = symbol.path

    # Base-side lines the diff modified/deleted (a-side coords align with blame).
    touched = set(file_diff.base_changed_lines)
    if not touched:
        return []  # pure additions cannot overlap past blame

    # Restrict to this symbol's base span (so multi-symbol files attribute correctly).
    span = _span_in_base(repo, base_ref, path, symbol.name)
    if span:
        touched &= set(range(span[0], span[1] + 1))
    if not touched:
        return []

    blame = blame_lines(repo, base_ref, path)
    fixes = fix_shas(repo, path)
    if not fixes:
        return []

    overlap = {ln for ln in touched if blame.get(ln) in fixes}
    src = base_source(repo, base_ref, path) or ""
    overlap = _meaningful(overlap, src.splitlines())
    if not overlap:
        return []

    dates = _fix_dates(repo, list({blame[ln] for ln in overlap}))
    return _group_by_fix(overlap, blame, fixes, dates, "diff_reedits_fix")


def detect_for_blast_node(
    repo_path: str | Path,
    base_ref: str,
    path: str,
    name: str,
) -> list[Recurrence]:
    """Signal `blast_node_fix_history`: is this downstream node's body fix-authored?"""
    repo = Path(repo_path)

    span = _span_in_base(repo, base_ref, path, name)
    if not span:
        return []
    span_lines = set(range(span[0], span[1] + 1))

    blame = blame_lines(repo, base_ref, path)
    fixes = fix_shas(repo, path)
    if not fixes:
        return []

    overlap = {ln for ln in span_lines if blame.get(ln) in fixes}
    src = base_source(repo, base_ref, path) or ""
    overlap = _meaningful(overlap, src.splitlines())
    if not overlap:
        return []

    dates = _fix_dates(repo, list({blame[ln] for ln in overlap}))
    return _group_by_fix(overlap, blame, fixes, dates, "blast_node_fix_history")
