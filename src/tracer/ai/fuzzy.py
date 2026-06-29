"""ai/fuzzy.py — AI seam 1: map test descriptions → code symbols.

Uses Groq (llama-3.3-70b-versatile). Outputs suggestions QA must confirm.
"""

from __future__ import annotations

import json

from groq import Groq

from tracer.models import ChangedSymbol, FuzzyLink

_CLIENT: Groq | None = None


def _client() -> Groq:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = Groq()  # reads GROQ_API_KEY from env
    return _CLIENT


_SYSTEM = """\
You map test descriptions to code symbols. Output JSON only.
Rules:
- Only suggest a mapping if there is genuine semantic connection.
- If no symbol fits, omit that test from the output.
- Never invent symbols not in the provided list.
- Confidence 0.0–1.0: use < 0.6 for weak connections.
"""

_USER_TMPL = """\
Changed symbols:
{symbols_json}

Test descriptions:
{tests_json}

Return a JSON array. Each element:
{{
  "test_description": "<exact string from input>",
  "suggested_symbol": "<symbol name>",
  "suggested_path": "<symbol path>",
  "confidence": <float 0.0-1.0>,
  "reasoning": "<one sentence>"
}}
"""


def suggest_links(
    test_descriptions: list[str],
    changed_symbols: list[ChangedSymbol],
    model: str = "llama-3.3-70b-versatile",
) -> list[FuzzyLink]:
    """Return AI-suggested test→symbol links. Empty list if no descriptions."""
    if not test_descriptions or not changed_symbols:
        return []

    symbols_data = [
        {"name": s.name, "path": s.path, "kind": s.kind}
        for s in changed_symbols
    ]
    prompt = _USER_TMPL.format(
        symbols_json=json.dumps(symbols_data, indent=2),
        tests_json=json.dumps(test_descriptions, indent=2),
    )

    resp = _client().chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": prompt},
        ],
        max_tokens=1024,
        temperature=0.0,
        response_format={"type": "json_object"},
    )

    raw = resp.choices[0].message.content or ""
    try:
        parsed = json.loads(raw)
        # Groq wraps in object when response_format=json_object; unwrap if needed
        items = parsed if isinstance(parsed, list) else next(
            (v for v in parsed.values() if isinstance(v, list)), []
        )
    except (json.JSONDecodeError, StopIteration):
        return []

    links: list[FuzzyLink] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        links.append(FuzzyLink(
            test_description=item.get("test_description", ""),
            suggested_symbol=item.get("suggested_symbol", ""),
            suggested_path=item.get("suggested_path", ""),
            confidence=float(item.get("confidence", 0.0)),
            reasoning=item.get("reasoning", ""),
        ))
    return links
