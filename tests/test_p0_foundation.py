"""P0 foundation tests — deterministic, no Loom, no AI.

Proves:
  P0.1  symbol-level (line-level) defect attribution + fix-shape corroboration
  P0.2  pure-deletion hunks surface the enclosing symbol
  P0.3  git errors are distinguished from clean diffs (no false-green)
  Gate  zero defect attribution for symbols only feat-authored (no false positive)
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tracer.diff.parser import GitError, diff_from_git, parse_diff_text
from tracer.diff.symbols import extract_changed_symbols
from tracer.history.git import symbol_defect_commits
from tracer.models import ChangedSymbol


def _run(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, msg: str) -> None:
    _run(repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", msg],
        check=True, capture_output=True,
        env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
             "PATH": __import__("os").environ["PATH"]},
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    _run(r, "init")
    _run(r, "config", "user.email", "t@t")
    _run(r, "config", "user.name", "t")

    f = r / "src" / "mod.py"
    # v1: two functions, one with a guard
    f.write_text(
        "def charge(amount):\n"
        "    if amount < 0:\n"            # the guard (line 2)
        "        raise ValueError\n"
        "    return amount * 2\n"
        "\n"
        "\n"
        "def refund(amount):\n"
        "    return amount\n"
    )
    _commit(r, "feat: initial module")

    # v2: a REAL fix — modifies an existing line inside charge (changes the guard logic)
    f.write_text(
        "def charge(amount):\n"
        "    if amount <= 0:\n"           # MODIFIED line — real fix
        "        raise ValueError\n"
        "    return amount * 2\n"
        "\n"
        "\n"
        "def refund(amount):\n"
        "    return amount\n"
    )
    _commit(r, "fix: charge guard rejected zero incorrectly")

    # v3: a FAKE fix — pure addition (new function), "fix" in message but adds nothing-to-fix
    f.write_text(
        "def charge(amount):\n"
        "    if amount <= 0:\n"
        "        raise ValueError\n"
        "    return amount * 2\n"
        "\n"
        "\n"
        "def refund(amount):\n"
        "    return amount\n"
        "\n"
        "\n"
        "def audit(amount):\n"            # pure addition
        "    return amount > 1000\n"
    )
    _commit(r, "fix: add audit helper")  # misleading 'fix' message, pure addition

    return r


# ── P0.1 + Gate: symbol-level attribution ───────────────────────────────────

def test_real_fix_attributed_to_correct_symbol(repo: Path):
    """charge was really fixed (line modified) → symbol_defect_commits finds it."""
    sym = ChangedSymbol(name="charge", path="src/mod.py", kind="function")
    defects = symbol_defect_commits(repo, sym, base_ref="HEAD")
    msgs = [d.message for d in defects]
    assert any("guard rejected zero" in m for m in msgs), msgs


def test_refund_has_no_false_defect(repo: Path):
    """refund was never fixed → zero defect attribution (no file-level blur)."""
    sym = ChangedSymbol(name="refund", path="src/mod.py", kind="function")
    defects = symbol_defect_commits(repo, sym, base_ref="HEAD")
    assert defects == [], [d.message for d in defects]


def test_fake_fix_pure_addition_is_rejected(repo: Path):
    """audit was added by a 'fix'-messaged pure-addition commit → not counted as a fix."""
    sym = ChangedSymbol(name="audit", path="src/mod.py", kind="function")
    defects = symbol_defect_commits(repo, sym, base_ref="HEAD")
    assert defects == [], [d.message for d in defects]


# ── P0.2: pure-deletion visibility ──────────────────────────────────────────

def test_pure_deletion_surfaces_enclosing_symbol(repo: Path):
    """Delete the guard line from charge → charge must still surface as changed."""
    f = repo / "src" / "mod.py"
    src = f.read_text().replace("    if amount <= 0:\n        raise ValueError\n", "")
    f.write_text(src)

    file_diffs = diff_from_git(repo, base="HEAD")
    assert file_diffs, "expected a diff"
    fd = file_diffs[0]
    assert fd.base_changed_lines, "deletion must be recorded in base coords"

    symbols = extract_changed_symbols(fd, repo, base_ref="HEAD")
    names = {s.name for s in symbols}
    assert "charge" in names, f"deleted guard should surface charge, got {names}"
    charge = next(s for s in symbols if s.name == "charge")
    assert charge.via_deletion is True


def test_consecutive_deletions_get_distinct_base_lines():
    """Regression: consecutive '-' lines must not collapse onto one base line number."""
    diff = (
        "diff --git a/x.py b/x.py\n"
        "--- a/x.py\n+++ b/x.py\n"
        "@@ -8,7 +8,4 @@\n ctx1\n ctx2\n-ra\n-rb\n-rc\n ctx3\n ctx4\n"
    )
    fd = parse_diff_text(diff)[0]
    assert fd.base_changed_lines == [10, 11, 12]


# ── P0.3: git error vs clean diff ────────────────────────────────────────────

def test_bad_base_ref_raises_giterror(repo: Path):
    with pytest.raises(GitError):
        diff_from_git(repo, base="does-not-exist-ref")


def test_not_a_repo_raises_giterror(tmp_path: Path):
    with pytest.raises(GitError):
        diff_from_git(tmp_path / "nope", base="HEAD")


def test_clean_diff_is_not_an_error(repo: Path):
    """No working-tree changes → empty list, NOT a GitError (no false-green inversion)."""
    assert diff_from_git(repo, base="HEAD") == []
