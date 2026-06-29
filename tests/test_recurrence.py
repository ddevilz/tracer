"""Defect-recurrence tests + verification gate (deterministic, no Loom, no AI).

True positive:  re-editing a line a prior fix authored → recurrence flagged.
Zero false positives on:
  - editing a function with no fix history
  - whitespace/formatting-only changes
  - pure additions (new code can't overlap past blame)
  - pure-addition "fix" commits (rejected by fix-shape corroboration)
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tracer.diff.parser import diff_from_git
from tracer.diff.symbols import extract_changed_symbols
from tracer.recurrence.detect import detect_for_blast_node, detect_for_changed_symbol


def _run(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, msg: str) -> None:
    _run(repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", msg],
        check=True, capture_output=True,
        env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
             "PATH": os.environ["PATH"]},
    )


_V1 = (
    "def charge(amount, rate):\n"
    "    total = amount * rate\n"
    "    return round(total, 2)\n"     # line 3 — will be fixed
    "\n"
    "\n"
    "def refund(amount):\n"
    "    return amount\n"
)

# A REAL fix: modifies line 3's rounding logic.
_V2 = (
    "def charge(amount, rate):\n"
    "    total = amount * rate\n"
    "    return round(total + 1e-9, 2)\n"   # MODIFIED by fix
    "\n"
    "\n"
    "def refund(amount):\n"
    "    return amount\n"
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    _run(r, "init")
    _run(r, "config", "user.email", "t@t")
    _run(r, "config", "user.name", "t")
    f = r / "src" / "billing.py"
    f.write_text(_V1)
    _commit(r, "feat: charge + refund")
    f.write_text(_V2)
    _commit(r, "fix: charge rounding lost a cent on boundary")
    return r


def _changed(repo: Path):
    fds = diff_from_git(repo, base="HEAD")
    syms = []
    for fd in fds:
        syms.extend([(fd, s) for s in extract_changed_symbols(fd, repo, base_ref="HEAD")])
    return syms


# ── True positive ────────────────────────────────────────────────────────────

def test_reediting_fixed_line_flags_recurrence(repo: Path):
    """Re-edit line 3 (the fixed rounding) → diff_reedits_fix recurrence."""
    f = repo / "src" / "billing.py"
    f.write_text(_V2.replace("round(total + 1e-9, 2)", "round(total + 1e-6, 2)"))

    flagged = []
    for fd, sym in _changed(repo):
        rec = detect_for_changed_symbol(repo, "HEAD", fd, sym)
        if rec:
            flagged.append((sym.name, rec))

    assert flagged, "re-editing a fixed line must flag recurrence"
    name, rec = flagged[0]
    assert name == "charge"
    assert rec[0].overlap_kind == "diff_reedits_fix"
    assert "rounding" in rec[0].fix_msg


# ── Zero false positives ─────────────────────────────────────────────────────

def test_editing_unfixed_function_no_recurrence(repo: Path):
    """Editing refund (never fixed) → no recurrence."""
    f = repo / "src" / "billing.py"
    f.write_text(_V2.replace("    return amount\n", "    return amount * 1\n"))

    for fd, sym in _changed(repo):
        assert detect_for_changed_symbol(repo, "HEAD", fd, sym) == [], sym.name


def test_whitespace_only_change_no_recurrence(repo: Path):
    """Trailing-whitespace / blank-line churn near the fixed line → no recurrence."""
    f = repo / "src" / "billing.py"
    # add a blank line inside charge — touches lines but no meaningful overlap
    f.write_text(_V2.replace("    total = amount * rate\n",
                             "    total = amount * rate\n\n"))
    for fd, sym in _changed(repo):
        assert detect_for_changed_symbol(repo, "HEAD", fd, sym) == [], sym.name


def test_pure_addition_no_recurrence(repo: Path):
    """Appending a brand-new function → no overlap with past blame."""
    f = repo / "src" / "billing.py"
    f.write_text(_V2 + "\n\ndef discount(x):\n    return x * 0.9\n")
    for fd, sym in _changed(repo):
        assert detect_for_changed_symbol(repo, "HEAD", fd, sym) == [], sym.name


# ── Blast-node fix-history signal ────────────────────────────────────────────

def test_blast_node_fix_history_detected(repo: Path):
    """charge's body contains fix-authored lines → blast_node signal fires for it."""
    rec = detect_for_blast_node(repo, "HEAD", "src/billing.py", "charge")
    assert rec, "charge body was fixed → should report fix history"
    assert rec[0].overlap_kind == "blast_node_fix_history"


def test_blast_node_no_fix_history_clean(repo: Path):
    """refund was never fixed → no blast-node recurrence."""
    assert detect_for_blast_node(repo, "HEAD", "src/billing.py", "refund") == []
