"""history/blame.py — coordinate-correct git blame + fix-commit attribution.

Foundation for symbol-level defect attribution and (later) recurrence detection.
All deterministic. No AI.

Key correctness rules learned from adversarial review:
- Blame at the SAME ref the diff was taken against (working-tree diff → blame HEAD).
- A commit only counts as a "fix" if its diff to the file actually MODIFIES or DELETES
  lines — a pure-addition commit with a "fix" message added new code, it did not fix
  existing code (verified false-positive trap on a real repo).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

_DEFECT_RE = re.compile(
    r"\b(fix|bug|defect|error|crash|issue|hotfix|patch|regress)\b", re.IGNORECASE
)


def _git(repo: Path, *args: str, timeout: int = 20) -> tuple[int, str, str]:
    """Run git; return (returncode, stdout, stderr). Never raises on non-zero."""
    try:
        r = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, timeout=timeout,
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 1, "", str(e)


def base_source(repo: str | Path, ref: str, file_path: str) -> str | None:
    """Return the file's contents at `ref` (e.g. HEAD), or None if absent there."""
    code, out, _ = _git(Path(repo), "show", f"{ref}:{file_path}")
    return out if code == 0 else None


def blame_lines(repo: str | Path, ref: str, file_path: str) -> dict[int, str]:
    """Return {line_number_at_ref: commit_sha} for every line via line-porcelain blame."""
    code, out, _ = _git(
        Path(repo), "blame", "--line-porcelain", ref, "--", file_path
    )
    if code != 0:
        return {}

    result: dict[int, str] = {}
    current_sha: str | None = None
    for line in out.splitlines():
        # Porcelain header: "<40-hex-sha> <orig_line> <final_line> [count]"
        head = line.split(" ", 3)
        if len(head) >= 3 and len(head[0]) == 40 and _is_hex(head[0]):
            current_sha = head[0]
            try:
                final_line = int(head[2])
                result[final_line] = current_sha
            except ValueError:
                pass
    return result


def _is_hex(s: str) -> bool:
    try:
        int(s, 16)
        return True
    except ValueError:
        return False


def fix_shas(repo: str | Path, file_path: str, limit: int = 100) -> dict[str, str]:
    """Return {sha: subject} for FIX-SHAPED commits touching file_path.

    Fix-shaped = the commit's diff to this file contains real modifications or
    deletions, not solely additions. Reuses the same defect-keyword filter as the
    file-level miner, then corroborates by diff shape.
    """
    code, out, _ = _git(
        Path(repo), "log", f"-{limit}", "--format=%H%x1f%s", "--", file_path
    )
    if code != 0:
        return {}

    fixes: dict[str, str] = {}
    for row in out.splitlines():
        if "\x1f" not in row:
            continue
        sha, subject = row.split("\x1f", 1)
        if not _DEFECT_RE.search(subject):
            continue
        if _is_fix_shaped(repo, sha, file_path):
            fixes[sha] = subject
    return fixes


def _is_fix_shaped(repo: str | Path, sha: str, file_path: str) -> bool:
    """True if `sha`'s change to file_path modified/deleted lines (not pure addition)."""
    code, out, _ = _git(
        Path(repo), "show", sha, "--numstat", "--format=", "--", file_path
    )
    if code != 0:
        return False
    # numstat line: "<added>\t<deleted>\t<path>"
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            try:
                deleted = int(parts[1])
            except ValueError:
                deleted = 0  # binary file shows "-"
            if deleted > 0:
                return True
    return False
