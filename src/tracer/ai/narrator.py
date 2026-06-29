"""ai/narrator.py — AI seam 2: risk rows → Jira comment text.

Uses Groq (llama-3.3-70b-versatile). Input is fully deterministic data.
"""

from __future__ import annotations

from groq import Groq

from tracer.models import RiskLevel, RiskReport

_CLIENT: Groq | None = None


def _client() -> Groq:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = Groq()  # reads GROQ_API_KEY from env
    return _CLIENT


_SYSTEM = """\
You write a QA test-scope note for a Jira ticket, addressed to a QA lead who does NOT
read code. Plain text. No markdown headers. No function names in the prose unless a
feature label is unavailable. Translate code into the SCREENS/FEATURES a tester clicks.

Write these sections, in order, each as short plain sentences:

WHAT TO TEST — Name the affected screens/features (from "Affected features"). Tell the
tester which user flows to exercise. Lead with this. If a feature is reached only
indirectly, still name it — a change upstream can break it.

WHY IT MATTERS / BUG HISTORY — If "Defect recurrence" is present, say plainly that this
change touches code that was fixed before for a specific bug, cite the fix id and what it
fixed, and warn the same class of bug could return — test that exact behavior hard. This
is the most important part when present.

SUGGESTED TEST ORDER — One or two sentences prioritizing the riskiest feature first.

Rules: factual, direct, no hype, max 250 words. Do not invent screens not listed. Do not
add caveats about AI or data quality. If test-mapping suggestions are present, frame them
as "suggested — confirm" in one sentence.
"""


def _build_prompt(report: RiskReport) -> str:
    lines = [f"Change summary: {report.diff_summary}", ""]

    # Lead with the user-facing features — this is what QA acts on.
    if report.affected_features:
        lines.append("Affected features (screens/flows reachable from this change):")
        for f in report.affected_features:
            reach = "directly changed" if f.hops == 0 else f"reached via {f.hops} call hop(s)"
            lines.append(f"  - {f.label}  ({reach}; backed by {f.via_symbol})")
        lines.append("")

    high = [r for r in report.risk_rows if r.risk == RiskLevel.HIGH]
    medium = [r for r in report.risk_rows if r.risk == RiskLevel.MEDIUM]

    if high or medium:
        lines.append("Risk signals (technical, for context — do not echo verbatim):")
        for level, rows in [("HIGH", high), ("MEDIUM", medium)]:
            for r in rows:
                reason_str = "; ".join(r.reasons) if r.reasons else "—"
                lines.append(f"  - [{level}] {r.symbol_name}: {reason_str}")
        lines.append("")

    # The bug-history / recurrence signal — surfaced prominently.
    recur_rows = [r for r in report.risk_rows if r.recurrence]
    if recur_rows:
        lines.append("Defect recurrence (this change re-touches PREVIOUSLY-FIXED code):")
        for r in recur_rows:
            for rec in r.recurrence:
                date = f" on {rec.fix_date}" if rec.fix_date else ""
                lines.append(
                    f"  - {r.symbol_name} was fixed before by commit {rec.fix_sha}{date} — "
                    f'"{rec.fix_msg}". The same lines are changing again.'
                )
        lines.append("")

    if report.fuzzy_links:
        lines.append("Suggested test mappings (QA must confirm):")
        for fl in report.fuzzy_links:
            lines.append(
                f'  - "{fl.test_description}" → {fl.suggested_symbol}'
                f" (confidence {fl.confidence:.0%})"
            )

    return "\n".join(lines)


def narrate(
    report: RiskReport,
    model: str = "llama-3.3-70b-versatile",
) -> str:
    """Return Jira comment string from RiskReport."""
    if not report.risk_rows:
        return (
            f"Tracer: {report.diff_summary}. "
            "No high-risk symbols found in the call graph. "
            "Standard regression suite should suffice."
        )

    prompt = _build_prompt(report)
    resp = _client().chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": prompt},
        ],
        max_tokens=512,
        temperature=0.0,
    )
    return (resp.choices[0].message.content or "").strip()
