"""Jira ADF rendering tests — multiline body must not collapse (P1)."""

from __future__ import annotations

from tracer.jira.client import _adf_blocks


def test_blank_lines_become_separate_paragraphs():
    blocks = _adf_blocks("para one\n\npara two")
    assert len(blocks) == 2
    assert all(b["type"] == "paragraph" for b in blocks)


def test_single_newlines_become_hardbreaks():
    blocks = _adf_blocks("line a\nline b")
    assert len(blocks) == 1
    types = [c["type"] for c in blocks[0]["content"]]
    assert "hardBreak" in types
    texts = [c["text"] for c in blocks[0]["content"] if c["type"] == "text"]
    assert texts == ["line a", "line b"]


def test_empty_body_is_safe():
    blocks = _adf_blocks("")
    assert len(blocks) == 1
    assert blocks[0]["type"] == "paragraph"


def test_bullet_list_survives():
    body = "Summary:\n  - item one\n  - item two"
    blocks = _adf_blocks(body)
    assert len(blocks) == 1
    texts = [c["text"] for c in blocks[0]["content"] if c["type"] == "text"]
    assert "  - item one" in texts
    assert "  - item two" in texts
