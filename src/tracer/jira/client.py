"""jira/client.py — post a comment to a Jira ticket.

Reads JIRA_URL, JIRA_EMAIL, JIRA_API_TOKEN from env / .env file.
"""

from __future__ import annotations

import os

import httpx
from dotenv import load_dotenv

load_dotenv()


class JiraClient:
    def __init__(self) -> None:
        self.base_url = os.environ["JIRA_URL"].rstrip("/")
        self.email = os.environ["JIRA_EMAIL"]
        self.token = os.environ["JIRA_API_TOKEN"]
        self._auth = (self.email, self.token)

    def post_comment(self, ticket: str, body: str) -> str:
        """Post a comment to ticket (e.g. PROJ-123). Returns comment URL."""
        url = f"{self.base_url}/rest/api/3/issue/{ticket}/comment"
        payload = {"body": {"type": "doc", "version": 1, "content": _adf_blocks(body)}}
        resp = httpx.post(url, json=payload, auth=self._auth, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return data.get("self", url)


def _adf_blocks(body: str) -> list[dict]:
    """Convert plain text into ADF paragraph blocks.

    ADF text nodes do not render '\\n'. Blank lines separate paragraphs; single
    newlines within a paragraph become hardBreak nodes so bullet lists survive.
    """
    blocks: list[dict] = []
    for para in body.split("\n\n"):
        para = para.strip("\n")
        if not para:
            continue
        lines = para.split("\n")
        content: list[dict] = []
        for i, line in enumerate(lines):
            if i > 0:
                content.append({"type": "hardBreak"})
            if line:
                content.append({"type": "text", "text": line})
        if content:
            blocks.append({"type": "paragraph", "content": content})
    if not blocks:
        blocks = [{"type": "paragraph", "content": [{"type": "text", "text": body or " "}]}]
    return blocks
