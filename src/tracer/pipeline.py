"""pipeline.py — orchestrates the full Tracer analysis run."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from tracer.ai.fuzzy import suggest_links
from tracer.ai.narrator import narrate
from tracer.diff.parser import GitError, diff_from_file, diff_from_git
from tracer.diff.symbols import extract_changed_symbols
from tracer.graph.client import LoomClient
from tracer.models import RiskReport
from tracer.risk.scorer import score


def run(
    repo_path: str | Path,
    *,
    diff_file: str | Path | None = None,
    git_base: str = "HEAD",
    git_head: str = "",
    test_descriptions: list[str] | None = None,
    db_path: str | Path | None = None,
    reindex: bool = False,
    on_index: Callable[[bool, int], None] | None = None,
) -> RiskReport:
    """Run the full pipeline. Returns a RiskReport ready for narration.

    On a real git failure (bad ref / not a repo) the report carries raw_error and
    no risk rows — distinct from a clean diff with nothing to flag.
    """
    repo = Path(repo_path).resolve()

    # The ref blame/base-source resolves against: for a working-tree diff (git_head="")
    # the pre-image is git_base; for an A..B diff the pre-image is git_base (A).
    base_ref = git_base

    # 1. Parse diff — distinguish git errors from clean diffs (P0.3)
    try:
        if diff_file:
            file_diffs = diff_from_file(diff_file)
        else:
            file_diffs = diff_from_git(repo, base=git_base, head=git_head)
    except GitError as e:
        return RiskReport(
            repo_path=str(repo),
            diff_summary="git error — could not read diff",
            raw_error=str(e),
        )

    # 2. Extract changed symbols (added AND removed lines)
    changed_symbols = []
    for fd in file_diffs:
        changed_symbols.extend(extract_changed_symbols(fd, repo, base_ref=base_ref))

    deletions = sum(1 for s in changed_symbols if s.via_deletion)
    diff_summary = (
        f"{len(file_diffs)} file(s) changed, {len(changed_symbols)} symbol(s) affected"
        + (f" ({deletions} via deletion)" if deletions else "")
    )

    if not changed_symbols:
        return RiskReport(repo_path=str(repo), diff_summary=diff_summary)

    # 3. Loom graph lookup — ensure the graph exists first (else blast radius is empty)
    loom = LoomClient(repo, db_path=db_path)
    try:
        did_index, ncount = loom.ensure_indexed(force=reindex)
        if on_index:
            on_index(did_index, ncount)

        # 4. Risk scoring (deterministic, incl. defect-recurrence)
        risk_rows = score(
            changed_symbols, loom, repo, base_ref=base_ref, file_diffs=file_diffs
        )

        # 4b. Map changes → user-facing features (entry points in the blast radius)
        affected_features = _collect_features(changed_symbols, loom)

        # 5. Fuzzy links (AI seam 1) — optional
        fuzzy_links = []
        if test_descriptions:
            fuzzy_links = suggest_links(test_descriptions, changed_symbols)

    finally:
        loom.close()

    return RiskReport(
        repo_path=str(repo),
        diff_summary=diff_summary,
        risk_rows=risk_rows,
        fuzzy_links=fuzzy_links,
        affected_features=affected_features,
    )


def _collect_features(changed_symbols, loom) -> list:
    """Union of user-facing entry points reachable from any changed symbol."""
    from tracer.features import humanize
    from tracer.models import Feature

    seen: dict[str, Feature] = {}
    for sym in changed_symbols:
        node_id = sym.loom_id or loom.resolve_symbol_id(sym)
        if not node_id:
            continue
        for name, path, hops in loom.get_affected_features(node_id, sym.name):
            key = f"{path}:{name}"
            if key not in seen or hops < seen[key].hops:
                seen[key] = Feature(
                    name=name, label=humanize(name), path=path,
                    via_symbol=sym.name, hops=hops,
                )
    # Closest features first.
    return sorted(seen.values(), key=lambda f: (f.hops, f.label))


def run_and_narrate(
    repo_path: str | Path,
    *,
    diff_file: str | Path | None = None,
    git_base: str = "HEAD",
    git_head: str = "",
    test_descriptions: list[str] | None = None,
    db_path: str | Path | None = None,
) -> str:
    """Run pipeline + AI narration. Returns Jira comment string."""
    report = run(
        repo_path,
        diff_file=diff_file,
        git_base=git_base,
        git_head=git_head,
        test_descriptions=test_descriptions,
        db_path=db_path,
    )
    return narrate(report)
