# Tracer

**Deterministic regression scoping for QA.** Give Tracer a git diff; it tells your QA team
*which features to test and why* — grounded in the call graph, git history, and past bug fixes.
It posts the result as a plain-English Jira comment.

> **The principle:** *Deterministic where it can be, AI where it has to be.*
> The entire analysis spine — parsing the diff, walking the call graph, mining git history,
> detecting defect recurrence — is rules and lookups. AI is confined to **two seams**: matching
> fuzzy test descriptions to code, and writing the final human summary. AI never decides risk.

---

## What it does

When a developer changes code, QA has to answer: *what could this break, and what should we
test?* Answering that by hand is slow and error-prone. Tracer answers it mechanically:

1. **Reads the diff** → finds the exact functions that changed (including deletions).
2. **Walks the call graph** (via [Loom](https://github.com/ddevilz/loom)) → finds every
   feature/screen that transitively depends on the changed code — the *blast radius*.
3. **Mines git history** → which of those functions have been fixed for bugs before, and
   whether this change is **re-touching a previously-fixed line** (defect recurrence).
4. **Scores risk** deterministically → HIGH / MEDIUM / LOW with a specific, cite-able reason.
5. **Translates to QA language** → "Test the Tax Settings and Checkout screens. This code was
   fixed before for bug X — test that behaviour hard."
6. **Posts to Jira** as a readable comment.

### Example output

```
Features to test (screens reachable from this change):
  • Tax Settings (changed directly)
  • Checkout (via 4 hops)
  • Invoice Detail (via 4 hops)
  • Monthly Report (via 5 hops)

WHAT TO TEST — Tax Settings, Checkout, Invoice Detail, and Monthly Report.
WHY IT MATTERS / BUG HISTORY — This change re-touches code that was previously fixed by
  commit 444cb3d for a crash on empty tax categories. Test empty categories thoroughly —
  the same class of bug could return.
SUGGESTED TEST ORDER — Tax Settings first (directly changed and a known prior defect).
```

---

## Where AI is used (and where it isn't)

| Stage | AI? | Why |
|-------|-----|-----|
| Diff parsing → changed symbols | ❌ tree-sitter | exact, no guessing |
| Call-graph blast radius | ❌ SQL graph walk | deterministic traversal |
| Defect history / recurrence | ❌ git blame + log | facts you can `git show` |
| Risk scoring (HIGH/MED/LOW) | ❌ rules | reliable, auditable |
| **Test description → code symbol** | ✅ **Seam 1** | bridging human English to code is genuinely semantic |
| **Risk data → Jira prose** | ✅ **Seam 2** | turning a data table into a readable note |

Both AI outputs are framed as *suggestions a human confirms*, never as decisions.

---

## Install

```bash
git clone git@github.com:ddevilz/tracer.git
cd tracer
uv venv && uv pip install -e .
```

Requires Python 3.10+. Depends on [`loom-tool`](https://github.com/ddevilz/loom) for the code graph.

### Configure

Copy `.env.example` to `.env` and fill in:

```bash
GROQ_API_KEY=gsk_...           # for the two AI seams (uses llama-3.3-70b-versatile)
JIRA_URL=https://you.atlassian.net
JIRA_EMAIL=you@company.com
JIRA_API_TOKEN=...             # only needed to actually post to Jira
```

`.env` is gitignored — never commit it.

---

## Usage

```bash
# activate the venv so `tracer` is on PATH
source .venv/bin/activate

# analyze the working-tree diff vs HEAD, print the Jira comment (don't post)
cd /path/to/your/repo
tracer --dry-run

# analyze and POST to a Jira ticket
tracer --ticket PROJ-123

# analyze a specific commit range
tracer --base main --head HEAD --dry-run

# analyze a saved .diff file
tracer --diff changes.diff --dry-run

# force-rebuild the Loom graph first (use after new commits)
tracer --reindex --dry-run

# map your manual test cases to the change (AI seam 1)
tracer --tests "Verify invoice shows correct tax, Verify checkout charges card" --dry-run
```

### CLI flags

| Flag | Meaning |
|------|---------|
| `[repo]` | path to the git repo (default: current dir) |
| `--diff, -d` | analyze a saved `.diff` file instead of live git |
| `--base` | git base ref for the diff (default `HEAD`) |
| `--head` | git head ref (empty = working tree) |
| `--ticket, -t` | Jira ticket to post to (e.g. `PROJ-123`) |
| `--tests` | comma-separated manual test descriptions for fuzzy mapping |
| `--reindex` | rebuild the Loom graph before analyzing |
| `--dry-run` | print the Jira comment, don't post |
| `--db` | override the Loom DB path |

Exit codes: `0` success, `2` git error (bad ref / not a repo — *not* a silent false "all clear").

---

## How the graph gets built

Tracer relies on a **Loom** code graph (`~/.loom/projects/<repo>.db`). On every run it:

1. Checks whether the graph exists for this repo.
2. If empty → **builds it automatically** (incremental; only changed files re-parsed).
3. If present → uses it as-is. Pass `--reindex` to refresh after new commits.

So you don't have to run `loom analyze` manually — though you can.

---

## Documentation

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — module layout, data flow, design decisions.
- **[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md)** — plain-English walkthrough, no jargon.
- **[PLAN.md](PLAN.md)** — build history and roadmap (P0/P1/P2).

---

## Development

```bash
uv pip install -e . pytest
pytest tests/ -v          # 29 tests: foundation, recurrence, scoring, Jira ADF
ruff check src/ tests/
```

## License

MIT
