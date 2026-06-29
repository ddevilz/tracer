"""features.py — map a code change to the user-facing features (screens) it affects.

Deterministic: an "affected feature" is an entry point in the change's blast radius —
a function with no incoming CALLS (top of the call chain) or one living in a UI-layer
path. The human-readable label is derived by a fixed name transform. No AI here; the
narrator only turns this structured list into prose.
"""

from __future__ import annotations

import re

# Path fragments that mark a user-facing / entry-point layer.
_UI_PATH = re.compile(
    r"(^|[/\\])(web|ui|views?|pages?|routes?|controllers?|api|handlers?|screens?)[/\\]",
    re.IGNORECASE,
)

# Name suffixes that mark a screen/flow entry point.
_ENTRY_SUFFIX = re.compile(
    r"_(page|view|screen|route|handler|endpoint|flow|controller)$", re.IGNORECASE
)


def is_ui_path(path: str) -> bool:
    return bool(_UI_PATH.search(path))


def is_ui_feature(name: str, path: str) -> bool:
    """True if this node is a USER-FACING feature: a UI-layer file or a *_page/_view name.

    Deliberately NOT triggered by in_degree==0 alone — an uncalled backend helper is a
    graph root but not a screen a tester clicks. Use is_root() for that weaker fallback.
    """
    return is_ui_path(path) or bool(_ENTRY_SUFFIX.search(name))


def is_root(in_degree: int) -> bool:
    """True if nothing calls this node — a call-graph root (weak entry-point fallback)."""
    return in_degree == 0


def humanize(name: str) -> str:
    """tax_settings_page → 'Tax Settings'; checkoutFlow → 'Checkout'; main → 'Main'."""
    base = _ENTRY_SUFFIX.sub("", name)
    # snake_case and camelCase → words
    base = re.sub(r"(?<!^)(?=[A-Z])", "_", base)
    words = [w for w in re.split(r"[_\-\s]+", base) if w]
    if not words:
        return name
    return " ".join(w.capitalize() for w in words)
