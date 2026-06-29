# Tracer — Build Plan (adversarially verified)

Core principle: **Deterministic where it can be, AI where it has to be.**
AI lives in exactly TWO seams: fuzzy test→symbol link (suggestion), and narration
(prose only). Defect-recurrence adds ZERO new AI seams.

## Loom verdict
- ADOPT: `complexity` column (one SELECT), `start_line`/`end_line` columns.
- KEEP: CALLS graph + our own recursive-CTE blast radius (beats Loom's native, which
  loses hop distance).
- REJECT: god_nodes, coupling.py/COUPLED_WITH (JOIN broken — namespace mismatch),
  communities, cohesion, surprising_connections, dead_code. All theater for QA.

## P0 — Foundation  ✅ DONE
1. ✅ Symbol/line-level defect attribution — `history/blame.py` (blame-at-base +
   fix-shape corroboration); scorer uses `symbol_defect_commits`.
2. ✅ Pure-deletion hunks visible — parser tracks base-side coords; `symbols.py`
   resolves deletions against base source. `tests/test_p0_foundation.py`.
3. ✅ Git errors vs clean diffs — `GitError`, `RiskReport.raw_error`, CLI exits 2.
4. ✅ Blame-Overlap Recurrence (`recurrence/detect.py`) — diff_reedits_fix +
   blast_node_fix_history, fix-shape corroboration, base-correct blame, span
   re-alignment, whitespace pre-gate. `tests/test_recurrence.py` (verification gate).
5. ✅ `start_line`/`end_line` on BlastNode + get_blast_radius CTE.
6. ✅ Recurrence HIGH rule ABOVE the hop gate (`_score` checks recurrence first).
   NOTE: coverage demotion still pending (moved to P1).
   Verified live: re-editing fix 5ffd2c8's line flags get_tax_rate HIGH ↻; the two
   pure-addition fake "fixes" correctly stay silent.

## P1  ✅ DONE
- ✅ Adopt Loom `complexity`: BlastNode + NodeMeta carry it; COMPLEX composes to HIGH
  with a defect, MEDIUM alone. (Toy repo is all `simple`; real value on real repos.)
- ✅ Symbol resolution canonical: exact (name,path) → path-suffix → name-only only when
  unique; returns None on ambiguity instead of guessing.
- ✅ Blast-node CALLS in-degree in the CTE → wide-blast (≥5) can fire on hubs.
- ✅ Coverage demoted: never a tier driver, only a soft "untested (file-level coverage)"
  note. Reasons-match-level: a reason appears only if its predicate set the tier.
- ✅ Graded hop decay: distant HIGH drops ONE tier (→MEDIUM), never nullified. Recurrence
  immune. Changed-symbol floor: hops==0 never below MEDIUM.
- ✅ Jira ADF multiline: `_adf_blocks` splits blank lines→paragraphs, newlines→hardBreak.
- ✅ Verification gate: test_recurrence (zero false positives), test_scoring (tier locks),
  test_jira_adf. 29 tests total, ruff clean.

## Feature-mapping + auto-index (added on request)  ✅ DONE
- ✅ test-billing-app expanded with a UI layer (src/web/views.py: Tax Settings, Invoice
  Detail, Checkout, Monthly Report, Refund pages) so the call graph has user-facing
  entry points.
- ✅ `features.py` — deterministic entry-point detection (UI path or *_page/_view name;
  in_degree==0 root fallback) + `humanize()` name→label. `RiskReport.affected_features`.
- ✅ Narrator rewritten: speaks SCREENS not function names; WHAT TO TEST / BUG HISTORY /
  TEST ORDER sections. Recurrence surfaced in plain QA language with the literal fix SHA.
- ✅ Auto-index: `LoomClient.ensure_indexed()` builds the graph if missing (incremental;
  cheap to refresh). CLI `--reindex` to force. No more silent empty-graph under-report.

## P2
- Align language support (add tree-sitter grammars or drop unsupported exts; tighten regex fallback).
- Defer recurrence Signals D (defect co-change) and F (re-fix chains / `--grep=revert`)
  until real history accrues; guard shallow clones.
- Surface "scope truncated at N" (blast LIMIT 100) and "staged diff required" (untracked files).

## Recurrence build order (within P0.4)
0. Prereq: P0.1, P0.2, P0.3.
1. Defect SHA harvest + fix-shape corroboration (`git show <sha> --numstat/--unified=0`;
   reject pure-addition commits — verified hotfix 67426e5 is pure addition).
2. Coordinate-correct blame at the diff base (`git blame --line-porcelain <base>`).
   Drive Signal A off hunk-header a-side ranges, NOT parser removed_lines (b-side coords).
3. Blast-span blame — add spans to CTE; re-align Loom spans to base revision before trusting.
4. Pre-gate: strip whitespace/blank/comment/delimiter overlap lines.
5. Signal B (`git log -L`) as DISPLAY/RANKING ONLY — never a tier input (it over-attributes).
6. One new scorer rule: line-precise corroborated overlap → HIGH, above the hop gate.
7. Route Recurrence facts into existing narrator (Seam 2). No 3rd LLM call.
8. Verification gate before any demo.
9. Defer D/F; guard shallow clones.
