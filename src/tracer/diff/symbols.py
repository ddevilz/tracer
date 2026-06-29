"""diff/symbols.py — extract changed symbols (name, kind, line span) from a FileDiff.

Resolves symbols on BOTH sides of the diff:
  - added lines      → enclosing symbol in the HEAD (working-tree) source
  - removed lines    → enclosing symbol in the BASE source (so pure deletions are visible)

Uses tree-sitter where available; regex fallback otherwise.
"""

from __future__ import annotations

import re
from pathlib import Path

from tracer.diff.parser import FileDiff
from tracer.history.blame import base_source
from tracer.models import ChangedSymbol

# Language detection by extension. Only languages with a tree-sitter grammar wired below
# get sound extraction; others fall back to regex (which is best-effort — see _EXT_LANG note).
_EXT_LANG: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".java": "java",
}

# Best-effort regex-only extensions (no tree-sitter grammar wired). Kept separate so the
# caller/report can be honest that these are heuristic.
_REGEX_ONLY_EXT = {".go", ".rb", ".rs", ".cs", ".kt", ".php", ".cpp", ".cc", ".cxx"}

# Regex fallback patterns — require a definition keyword to avoid matching ordinary calls.
_FUNC_PATTERNS: list[re.Pattern] = [
    re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\("),                       # Python/Ruby def
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)\s*[\(<]"),  # JS/TS
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*[\(<]"),          # Rust
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*[\(<]"),               # Go (with receiver)
    re.compile(r"^\s*fun\s+(\w+)\s*[\(<]"),                                 # Kotlin
]

# (name, kind, start_line, end_line)
SymbolSpan = tuple[str, str, int, int]


def _symbols_via_regex(source_lines: list[str], changed_lines: set[int]) -> list[SymbolSpan]:
    found: list[SymbolSpan] = []
    seen: set[str] = set()
    for lineno, line in enumerate(source_lines, start=1):
        if lineno not in changed_lines:
            continue
        for pat in _FUNC_PATTERNS:
            m = pat.match(line)
            if m:
                name = m.group(1)
                if name not in seen:
                    seen.add(name)
                    found.append((name, "function", lineno, lineno))
                break
    return found


def _symbols_via_treesitter(
    source: str, lang: str, changed_lines: set[int]
) -> list[SymbolSpan]:
    """tree-sitter: function/method/class nodes overlapping changed_lines, with spans."""
    try:
        import tree_sitter_java as tsjava
        import tree_sitter_javascript as tsjs
        import tree_sitter_python as tsp
        import tree_sitter_typescript as tsts
        from tree_sitter import Language, Parser

        lang_map = {
            "python": lambda: Language(tsp.language()),
            "typescript": lambda: Language(tsts.language_typescript()),
            "tsx": lambda: Language(tsts.language_tsx()),
            "javascript": lambda: Language(tsjs.language()),
            "java": lambda: Language(tsjava.language()),
        }
        if lang not in lang_map:
            return []

        parser = Parser(lang_map[lang]())
        tree = parser.parse(source.encode())

        symbol_types = {
            "function_definition", "function_declaration", "method_definition",
            "class_definition", "class_declaration", "method_declaration",
        }
        results: list[SymbolSpan] = []
        seen: set[str] = set()

        def walk(node):
            if node.type in symbol_types:
                start = node.start_point[0] + 1
                end = node.end_point[0] + 1
                if set(range(start, end + 1)) & changed_lines:
                    name_node = node.child_by_field_name("name")
                    name = name_node.text.decode() if name_node else f"<{node.type}>"
                    kind = "class" if "class" in node.type else "function"
                    if name not in seen:
                        seen.add(name)
                        results.append((name, kind, start, end))
            for child in node.children:
                walk(child)

        walk(tree.root_node)
        return results
    except Exception:
        return []


def _extract(source: str, lang: str, changed_lines: set[int]) -> list[SymbolSpan]:
    if not changed_lines or not source:
        return []
    spans = _symbols_via_treesitter(source, lang, changed_lines) if lang else []
    if not spans:
        spans = _symbols_via_regex(source.splitlines(), changed_lines)
    return spans


def extract_changed_symbols(
    file_diff: FileDiff,
    repo_path: str | Path,
    base_ref: str = "HEAD",
) -> list[ChangedSymbol]:
    """Return ChangedSymbol list for one FileDiff, covering added AND removed lines.

    base_ref is the ref the diff was taken against — used to fetch pre-image source
    so deletions resolve to the symbol they were removed from.
    """
    ext = Path(file_diff.path).suffix.lower()
    lang = _EXT_LANG.get(ext, "")
    out: dict[str, ChangedSymbol] = {}

    # ── HEAD side: added lines → symbol in the working-tree file ──
    head_path = Path(repo_path) / file_diff.path
    added = set(file_diff.added_lines)
    if added and head_path.exists():
        head_src = head_path.read_text(encoding="utf-8", errors="replace")
        for name, kind, start, end in _extract(head_src, lang, added):
            out[name] = ChangedSymbol(
                name=name, path=file_diff.path, kind=kind,
                start_line=start, end_line=end, side="head",
            )

    # ── BASE side: removed lines → symbol in the pre-image file (P0.2) ──
    removed = set(file_diff.base_changed_lines)
    if removed:
        base_src = base_source(repo_path, base_ref, file_diff.path)
        if base_src:
            for name, kind, start, end in _extract(base_src, lang, removed):
                if name in out:
                    out[name].via_deletion = True  # also had additions
                else:
                    out[name] = ChangedSymbol(
                        name=name, path=file_diff.path, kind=kind,
                        start_line=start, end_line=end, side="base",
                        via_deletion=True,
                    )

    return list(out.values())
