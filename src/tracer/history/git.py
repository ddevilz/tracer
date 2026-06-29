"""history/git.py — mine git log for coupling, churn, and defect history.

All deterministic. No AI.
"""

from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from pathlib import Path

from tracer.models import ChangedSymbol, DefectRecord

_DEFECT_RE = re.compile(r"\b(fix|bug|defect|error|crash|issue|hotfix|patch)\b", re.IGNORECASE)
_SHA_DATE_MSG = re.compile(r"^([a-f0-9]{7,40})\s+(\d{4}-\d{2}-\d{2})\s+(.+)$")


def _git(repo: Path, *args: str, timeout: int = 15) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, timeout=timeout,
    )
    return result.stdout if result.returncode == 0 else ""


def defect_commits(repo_path: str | Path, file_path: str, limit: int = 50) -> list[DefectRecord]:
    """Return bug-fix commits that touched file_path."""
    out = _git(
        Path(repo_path),
        "log", "--oneline", "--format=%H %as %s",
        f"-{limit}", "--", file_path,
    )
    records: list[DefectRecord] = []
    for line in out.splitlines():
        m = _SHA_DATE_MSG.match(line.strip())
        if not m:
            continue
        sha, date, msg = m.groups()
        if _DEFECT_RE.search(msg):
            records.append(
                DefectRecord(commit_sha=sha, message=msg, file_path=file_path, date=date)
            )
    return records


def symbol_defect_commits(
    repo_path: str | Path,
    symbol: ChangedSymbol,
    base_ref: str = "HEAD",
) -> list[DefectRecord]:
    """Line-level defect attribution: fix commits that authored lines INSIDE this symbol.

    Coordinate-correct: re-extracts the symbol's span from the BASE source (so line
    numbers align with `git blame <base>`), then keeps only fix commits whose blamed
    lines fall within that span. Brand-new symbols (absent at base) return [] — they
    have no history, which is correct.

    Falls back to file-level defect_commits() only when the symbol cannot be located
    in the base source (e.g. regex-only language with no reliable span).
    """
    from tracer.diff.symbols import _EXT_LANG, _extract
    from tracer.history.blame import base_source, blame_lines, fix_shas

    repo = Path(repo_path)
    path = symbol.path

    base_src = base_source(repo, base_ref, path)
    if not base_src:
        return []  # new file at this ref → no prior defects for this symbol

    # Locate the symbol's span in the base source.
    ext = Path(path).suffix.lower()
    lang = _EXT_LANG.get(ext, "")
    all_lines = set(range(1, len(base_src.splitlines()) + 1))
    spans = _extract(base_src, lang, all_lines)
    match = next((s for s in spans if s[0] == symbol.name), None)
    if match is None:
        # Symbol not in base (newly added) or unresolvable span → no symbol-level history.
        return []

    _, _, start, end = match
    span_lines = set(range(start, end + 1))

    blame = blame_lines(repo, base_ref, path)
    fixes = fix_shas(repo, path)  # {sha: subject}
    if not fixes:
        return []

    # Fix SHAs that authored at least one line inside the symbol body.
    hit_shas = {blame[ln] for ln in span_lines if blame.get(ln) in fixes}
    if not hit_shas:
        return []

    # Dates for the hit SHAs.
    records: list[DefectRecord] = []
    for sha in hit_shas:
        out = _git(repo, "show", "-s", "--format=%as", sha).strip()
        records.append(DefectRecord(
            commit_sha=sha[:7], message=fixes[sha], file_path=path, date=out or "",
        ))
    return records


def churn(repo_path: str | Path, file_path: str, limit: int = 100) -> int:
    """Count total commits touching file_path (churn = change frequency)."""
    out = _git(Path(repo_path), "log", "--oneline", f"-{limit}", "--", file_path)
    return len(out.splitlines())


def coupled_files(repo_path: str | Path, file_paths: list[str], top_n: int = 10) -> list[str]:
    """Return files that frequently co-change with the given file_paths.

    Strategy: collect all commits touching any of file_paths, then count
    how often other files appear in those same commits.
    """
    repo = Path(repo_path)
    commit_shas: set[str] = set()
    for fp in file_paths:
        out = _git(repo, "log", "--format=%H", "-100", "--", fp)
        commit_shas.update(out.splitlines())

    co_counts: dict[str, int] = defaultdict(int)
    for sha in commit_shas:
        out = _git(repo, "diff-tree", "--no-commit-id", "-r", "--name-only", sha)
        for changed in out.splitlines():
            changed = changed.strip()
            if changed and changed not in file_paths:
                co_counts[changed] += 1

    return sorted(co_counts, key=lambda f: co_counts[f], reverse=True)[:top_n]
