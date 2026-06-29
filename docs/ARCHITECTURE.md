# Tracer — Architecture

## System overview

Tracer is a pipeline. A git diff goes in one end; a QA-ready Jira comment comes out the other.
Everything between is deterministic except two clearly-marked AI seams.

```mermaid
flowchart TD
    A[git diff] --> B[diff/parser.py<br/>unified diff → FileDiff<br/>added + base-changed lines]
    B --> C[diff/symbols.py<br/>tree-sitter → ChangedSymbol<br/>incl. deletions via base source]
    C --> D[graph/client.py<br/>LoomClient.ensure_indexed<br/>build graph if missing]
    D --> E[risk/scorer.py<br/>blast radius + defects + recurrence]
    E --> F[history/blame.py + git.py<br/>blame-at-base, fix-shape corroboration]
    E --> G[recurrence/detect.py<br/>diff re-edits a fixed line?]
    E --> H[features.py<br/>blast radius → user-facing screens]
    E --> I[RiskReport<br/>rows + features + recurrence]
    I --> J[ai/fuzzy.py — SEAM 1<br/>test sentence → symbol]
    I --> K[ai/narrator.py — SEAM 2<br/>RiskReport → Jira prose]
    K --> L[jira/client.py<br/>POST comment ADF]
```

No Docker. No services. One SQLite file (the Loom graph). Two outbound calls (Groq, Jira).

---

## Module map

```
src/tracer/
├── models.py            # all dataclasses (ChangedSymbol, RiskRow, Recurrence, Feature, RiskReport)
├── pipeline.py          # run() — orchestrates every stage; run_and_narrate()
├── cli.py               # typer CLI; loads .env; renders the rich table
├── features.py          # entry-point detection (UI path / *_page) + humanize() name→label
│
├── diff/
│   ├── parser.py        # git unified diff → FileDiff (added_lines, base_changed_lines); GitError
│   └── symbols.py       # FileDiff + source → ChangedSymbol (tree-sitter, regex fallback)
│
├── graph/
│   └── client.py        # LoomClient: resolve_symbol_id, get_blast_radius (recursive CTE),
│                        #   get_affected_features, coverage, get_node_meta, ensure_indexed
│
├── history/
│   ├── git.py           # symbol_defect_commits (line-level), churn, coupled_files
│   └── blame.py         # base_source, blame_lines, fix_shas (fix-shape corroboration)
│
├── recurrence/
│   └── detect.py        # detect_for_changed_symbol, detect_for_blast_node
│
├── risk/
│   └── scorer.py        # _score (tiers + reasons), score() (full pass)
│
├── ai/
│   ├── fuzzy.py         # SEAM 1 — test description → code symbol (Groq)
│   └── narrator.py      # SEAM 2 — RiskReport → Jira comment (Groq)
│
└── jira/
    └── client.py        # post_comment, _adf_blocks (multiline → Atlassian Document Format)
```

---

## Data model (`models.py`)

| Type | Purpose | Key fields |
|------|---------|-----------|
| `ChangedSymbol` | a function the diff touched | name, path, kind, start/end_line, side, via_deletion |
| `Recurrence` | a link to a prior fix on the same lines | fix_sha, fix_msg, fix_date, overlap_kind, lines |
| `RiskRow` | one scored symbol | symbol_name, risk, reasons, hops_from_change, defect_count, recurrence |
| `Feature` | a user-facing screen reachable from a change | name, label, path, via_symbol, hops |
| `RiskReport` | full pipeline output | diff_summary, risk_rows, affected_features, fuzzy_links, raw_error |

`RiskLevel` is `HIGH | MEDIUM | LOW`.

---

## The deterministic spine

### 1. Diff parsing (`diff/parser.py`)

Parses a unified diff, tracking **both sides** of every hunk:
- `added_lines` — post-image (HEAD) line numbers (where code was added)
- `base_changed_lines` — pre-image (base) line numbers (where code was removed/modified)

The base-side numbers are authoritative coordinates for `git blame` and are the substrate the
recurrence detector runs on. A `GitError` is raised on a real git failure (bad ref, not a repo)
so a misconfiguration can never masquerade as a clean "nothing to test" result.

### 2. Symbol extraction (`diff/symbols.py`)

For added lines, finds the enclosing function in the **working-tree** file via tree-sitter.
For removed lines, fetches the **base** version of the file (`git show base:file`) and finds the
symbol there — so a pure deletion (e.g. removing a guard clause) still surfaces the function it
was removed from. Languages without a wired grammar fall back to a definition-keyword regex.

### 3. The code graph (`graph/client.py`)

Wraps Loom's SQLite graph as a library (no subprocess). Key operations:

- **`ensure_indexed()`** — builds the graph if it doesn't exist; incremental, so cheap to refresh.
- **`resolve_symbol_id()`** — maps a changed symbol to a canonical Loom node ID. Resolves on
  exact `(name, path)`, then path-suffix, then name-only **only when unique**. Returns `None` on
  ambiguity rather than guessing the wrong symbol.
- **`get_blast_radius()`** — a recursive CTE that walks *all* transitive callers with true hop
  distances. (Tracer computes its own hops because Loom's native blast-radius loses them.)
- **`get_affected_features()`** — walks the blast radius to user-facing entry points.

### 4. Git history (`history/`)

- **`blame.py`** — `blame_lines()` maps each line at a ref to the commit that authored it.
  `fix_shas()` finds bug-fix commits **and corroborates by diff shape**: a commit only counts as
  a fix if it actually *modified or deleted* lines. A "fix"-messaged commit that only *added*
  code (a new function) is rejected — this kills a real false-positive class.
- **`git.py`** — `symbol_defect_commits()` does **line-level** attribution: only fix commits that
  authored lines *inside the symbol's body* count. (File-level attribution wrongly blamed every
  function in a buggy file.)

### 5. Defect recurrence (`recurrence/detect.py`)

Two deterministic signals:

- **`diff_reedits_fix`** — the current diff modifies/deletes a line that a prior fix authored.
  *You are re-touching previously-fixed code.* Strongest signal.
- **`blast_node_fix_history`** — a downstream caller's own body was previously fixed.
  *The change may re-trigger that function's old bug.*

Both gate on fix-shape corroboration, base-correct blame, span re-alignment, and a whitespace/
comment pre-gate (blank and comment-only lines never count as overlap).

### 6. Risk scoring (`risk/scorer.py`)

`_score()` produces a tier + reasons from the signals. Rules:

- **Recurrence (`diff_reedits_fix`) → HIGH**, evaluated *above* the hop gate and immune to it.
- `≥2 prior defects`, or `1 defect in a complex function` → HIGH.
- downstream recurrence, single defect, wide blast (`≥5 callers`), complexity, or churn → MEDIUM.
- **Coverage is never a tier driver** — only a soft "untested (file-level coverage)" note. (Loom's
  TESTED_BY edges are file-level and unreliable, so they can't gate severity.)
- **Graded hop decay** — a distant HIGH drops one tier (to MEDIUM), never nullified to LOW.
- **Changed-symbol floor** — the directly-changed symbol is never below MEDIUM.
- **Reasons match the level** — a reason appears only if its predicate set the chosen tier.

### 7. Feature mapping (`features.py`)

Turns the blast radius into the *screens* QA cares about. An "affected feature" is an entry point
in the blast radius — a function in a UI-layer path (`web/`, `views/`, `routes/`, …) or named
`*_page` / `*_view` / `*_route`. `humanize()` turns `tax_settings_page` into "Tax Settings".
If a repo has no UI layer, it falls back to call-graph roots (functions nothing calls).

---

## The two AI seams

### Seam 1 — fuzzy test mapping (`ai/fuzzy.py`)

**Input:** plain-English test descriptions + the list of changed symbols.
**Output:** suggested `test → symbol` links with a confidence score.
A manual test case ("Verify the invoice shows correct tax") has no mechanical link to
`calculate_tax`; bridging that is genuinely semantic. Output is always framed as a suggestion
QA confirms — never asserted as fact.

### Seam 2 — narration (`ai/narrator.py`)

**Input:** the fully-computed `RiskReport` (deterministic data).
**Output:** a Jira comment in QA language — *Tax Settings, Checkout* instead of function names.
The model only writes prose over data it's given. It cannot change a risk tier, invent a screen,
or fabricate a fix SHA — those come from the deterministic spine. Recurrence facts carry literal
commit SHAs the QA lead can `git show`.

Both seams use Groq (`llama-3.3-70b-versatile`) at `temperature=0`.

---

## Output (`jira/client.py`)

Posts to `POST /rest/api/3/issue/{ticket}/comment`. `_adf_blocks()` converts the plain-text
comment into Atlassian Document Format — blank lines become separate paragraphs, single newlines
become `hardBreak` nodes — so bullet lists survive (a single ADF text node would collapse them).

---

## Design decisions worth knowing

- **Loom as a library, not a subprocess** — direct SQLite, no roundtrip.
- **Tracer owns its blast-radius CTE** — Loom's native blast-radius reports depth 0 for all
  nodes; Tracer needs true hop distances for scoring and feature proximity.
- **Coverage demoted, not trusted** — TESTED_BY is file-level. Better to lean on signals that are
  reliable (recurrence, line-level defects, complexity) than to gate on a noisy one.
- **Fix-shape corroboration is load-bearing** — without it, a "fix: add helper" commit (pure
  addition) would fire a false "this broke before" warning and lose the room in a demo.
- **Auto-index on run** — a missing graph would silently produce an empty blast radius; Tracer
  builds it instead of under-reporting.
