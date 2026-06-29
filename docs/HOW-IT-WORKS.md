# How Tracer Works — Plain English

No jargon. If you've never seen the code, start here.

---

## The problem it solves

A developer changes one function. QA now has to figure out: **what might this break, and what
should we actually test?**

In a big codebase that's genuinely hard. The changed function might be used by ten other things,
which are used by ten more, and somewhere up the chain is the "Checkout" screen a customer uses.
Miss that connection and you ship a bug.

People do this by hand today — reading code, asking the developer, guessing. It's slow and easy
to get wrong.

**Tracer does it mechanically.** You give it the change; it tells you the screens to test and
why — and it flags if you're about to re-break something that was already fixed once.

---

## The one big idea

> **Be a calculator, not a fortune teller.**

Most of Tracer is *lookups and rules* — the same way a calculator adds numbers. It follows the
actual connections in the code and the actual history in git. It does **not** ask an AI "what do
you think will break?" because an AI can confidently make that up, and QA people (rightly) don't
trust a tool that guesses.

AI is used in only two narrow places, both where the job is genuinely about *language*, not
*judgement*:
1. Matching a hand-written test like *"check the tax is right"* to the `calculate_tax` function.
2. Writing the final summary in plain English so a QA lead can read it.

Everything else is mechanical.

---

## What happens when you run it, step by step

Imagine a developer changed the `get_tax_rate` function and you run `tracer --dry-run`.

### Step 1 — "What exactly changed?"

Tracer reads the git diff and pinpoints the **functions** that changed — not just files, but the
specific functions. It even catches *deletions*: if the developer removed a safety check, Tracer
still knows which function lost it. (Deleting a check is one of the riskiest things you can do, so
this matters.)

### Step 2 — "What depends on this?"

Tracer has a **map of the codebase** (built by a tool called Loom) showing which function calls
which. It walks outward from `get_tax_rate` to find *everything* that relies on it, directly or
through a chain:

```
get_tax_rate  ←  calculate_tax  ←  generate_invoice  ←  Invoice screen
                                                     ←  Checkout screen
              ←  Tax Settings screen
```

This fan-out is the **blast radius** — the full set of things that could be affected.

### Step 3 — "Which of these are actual screens?"

A QA tester doesn't test `generate_invoice` — they test the **Invoice screen**. So Tracer keeps
walking out to the *user-facing entry points* (the pages/screens) and translates the technical
names into readable ones: `tax_settings_page` → **"Tax Settings"**.

Result: *"This change affects the Tax Settings, Checkout, Invoice Detail, and Monthly Report
screens."* That's something QA can act on immediately.

### Step 4 — "Has this code been buggy before?"

Tracer looks at git history. It finds commits that fixed bugs, and — crucially — checks whether
the *current* change is touching the **exact lines a past fix touched**.

If yes, that's a **recurrence warning**: *"You're editing code that was fixed before for bug X.
The same kind of bug could come back. Test that behaviour hard."* It even gives the commit ID so
the QA lead can look it up themselves.

> **A subtle but important detail:** Tracer ignores fake "fixes." If a commit *says* "fix" in its
> message but actually just *added* new code (didn't change anything broken), it doesn't count as
> a real fix. Without this check, Tracer would cry wolf — and one false alarm in a demo loses
> people's trust.

### Step 5 — "How risky is each thing?"

Tracer assigns **HIGH / MEDIUM / LOW** to each affected function using plain rules:
- Re-touching a previously-fixed line → **HIGH** (the strongest signal).
- Fixed for bugs 2+ times before, or a very complex function with history → **HIGH**.
- Used by lots of things, or complex, or changes often → **MEDIUM**.
- Nothing notable → **LOW**.

It deliberately does **not** treat "has no tests" as a reason to panic — that data (from the code
map) is unreliable, so it's shown as a side note, not used to inflate the score. Fewer signals,
trusted more.

### Step 6 — "Write it up for a human."

Finally, the AI takes all that computed data and writes a short Jira comment in normal language:

```
WHAT TO TEST — Tax Settings, Checkout, Invoice Detail, Monthly Report.
WHY IT MATTERS — This change re-touches code fixed before (commit 444cb3d) for a crash on
  empty tax categories. Test empty categories thoroughly.
SUGGESTED TEST ORDER — Tax Settings first.
```

The AI is only *writing* here. Every fact — the screens, the risk levels, the commit ID — was
computed mechanically in steps 1–5. The AI can't change a risk level or invent a screen.

---

## Why this design is the point

It would be easy to make Tracer "more AI-powered" — let a model read the diff and opine on risk.
That's the wrong move for a skeptical audience. The moment a QA expert asks *"so where's the AI
and what was it trained on?"*, an honest answer of *"only in matching test names and writing the
summary — the analysis itself follows your actual call graph and git history"* is far more
convincing than *"the AI figures it out."*

**More AI = more to distrust. Using it surgically signals judgement.**

---

## A note on the code map (Loom)

Tracer needs that map of who-calls-who. It's built by [Loom](https://github.com/ddevilz/loom),
which scans the code (no AI, just parsing) into a small local database. Tracer **builds it
automatically** the first time you run, so you don't have to think about it. If you've made new
commits and want the map refreshed, add `--reindex`.

---

## In one sentence

> Tracer follows the real connections in your code and the real history in git to tell QA which
> screens to test and whether you're about to reopen an old bug — using AI only to translate, never
> to decide.
