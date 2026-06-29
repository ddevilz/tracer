"""diff/parser.py — parse git unified diff into changed files and line ranges.

Tracks BOTH sides of every hunk:
  - added_lines        : b-side (post-image / HEAD) line numbers that were added
  - base_changed_lines : a-side (pre-image / base) line numbers that were removed
                         or modified — AUTHORITATIVE coordinates for `git blame <base>`

The a-side numbers are what the recurrence/blame layer intersects against blame output.
The old parser recorded removed lines in b-side coords with a counter that never advanced
on '-' lines, so consecutive deletions collapsed onto one wrong number. Fixed here.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class GitError(RuntimeError):
    """Raised when a git invocation fails for a real reason (bad ref, not a repo).

    Distinct from an empty/clean diff, which is NOT an error.
    """


@dataclass
class FileDiff:
    path: str                                       # repo-relative path (b-side)
    added_lines: list[int] = field(default_factory=list)        # b-side (HEAD) coords
    base_changed_lines: list[int] = field(default_factory=list)  # a-side (base) coords
    is_new: bool = False
    is_deleted: bool = False

    @property
    def has_deletions(self) -> bool:
        return bool(self.base_changed_lines)


_DIFF_HEADER = re.compile(r"^diff --git a/.+ b/(.+)$")
_NEW_FILE = re.compile(r"^new file mode")
_DEL_FILE = re.compile(r"^deleted file mode")
# Capture BOTH sides: @@ -a_start[,a_count] +b_start[,b_count] @@
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse_diff_text(diff_text: str) -> list[FileDiff]:
    """Parse a unified diff string into FileDiff objects."""
    results: list[FileDiff] = []
    current: FileDiff | None = None
    a_line = 0  # base / pre-image cursor
    b_line = 0  # head / post-image cursor

    for raw in diff_text.splitlines():
        m = _DIFF_HEADER.match(raw)
        if m:
            current = FileDiff(path=m.group(1))
            results.append(current)
            a_line = b_line = 0
            continue

        if current is None:
            continue

        if _NEW_FILE.match(raw):
            current.is_new = True
            continue
        if _DEL_FILE.match(raw):
            current.is_deleted = True
            continue

        hm = _HUNK.match(raw)
        if hm:
            a_line = int(hm.group(1))
            b_line = int(hm.group(2))
            continue

        if raw.startswith("+") and not raw.startswith("+++"):
            current.added_lines.append(b_line)
            b_line += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            current.base_changed_lines.append(a_line)
            a_line += 1
        elif not raw.startswith("\\"):  # context line — advances both
            a_line += 1
            b_line += 1

    # Deleted files: the symbol is gone; nothing to test downstream of it directly.
    return [f for f in results if not f.is_deleted]


def diff_from_stdin(diff_text: str) -> list[FileDiff]:
    return parse_diff_text(diff_text)


def diff_from_file(path: str | Path) -> list[FileDiff]:
    return parse_diff_text(Path(path).read_text(encoding="utf-8", errors="replace"))


def diff_from_git(repo_path: str | Path, base: str = "HEAD", head: str = "") -> list[FileDiff]:
    """Run git diff and parse result. head="" means working tree vs base.

    Raises GitError on a real git failure (bad ref, not a repo). An empty diff
    (clean working tree) is NOT an error — returns [].
    """
    cmd = ["git", "-C", str(repo_path), "diff", base]
    if head:
        cmd.append(head)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise GitError(f"git diff failed to run: {e}") from e

    # git diff exit codes: 0 = success (no --exit-code, so always 0 on success).
    # Any non-zero from plain `git diff` means a real error (bad ref, not a repo).
    if result.returncode != 0:
        stderr = result.stderr.strip() or f"git diff exited {result.returncode}"
        raise GitError(stderr)
    return parse_diff_text(result.stdout)
