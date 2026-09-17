"""Server-side proxy to Google's Chat MCP (chatmcp.googleapis.com).

The Cursor plugin never talks to chatmcp.googleapis.com directly; this module
forwards tool calls with the authenticated user's Google Bearer token.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from ruvos_google_chat_mcp.config import CHATMCP_URL

# Chat MCP proxy tools — chat-min four plus memberships and read-state.
ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "search_conversations",
        "list_messages",
        "search_messages",
        "send_message",
        "list_memberships",
        "mark_as_read",
        "mark_as_unread",
    }
)


class ChatMcpError(Exception):
    """Raised when the upstream Chat MCP returns an error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


async def call_chatmcp_tool(
    access_token: str,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    timeout: float = 60.0,
) -> Any:
    """Invoke a single tool on chatmcp.googleapis.com with the user's Bearer token."""
    if tool_name not in ALLOWED_TOOLS:
        raise ChatMcpError(
            f"Tool '{tool_name}' is not exposed by this server. "
            f"Allowed: {', '.join(sorted(ALLOWED_TOOLS))}"
        )

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            CHATMCP_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json=payload,
        )

    if response.status_code == 401:
        raise ChatMcpError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code >= 400:
        raise ChatMcpError(
            f"Chat MCP upstream error (HTTP {response.status_code})",
            status_code=response.status_code,
        )

    body = _parse_response_body(response)
    if "error" in body:
        err = body["error"]
        message = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise ChatMcpError(f"Chat MCP tool error: {message}")

    result = body.get("result")
    if result is None:
        return body

    # MCP tools/call wraps content in structuredContent or content blocks.
    if isinstance(result, dict):
        if "structuredContent" in result:
            return result["structuredContent"]
        content = result.get("content")
        if isinstance(content, list) and content:
            first = content[0]
            if isinstance(first, dict) and first.get("type") == "text":
                text = first.get("text", "")
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return text
    return result


def _parse_response_body(response: httpx.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")
    text = response.text.strip()

    if "text/event-stream" in content_type or text.startswith("event:"):
        return _parse_sse_json(text)

    try:
        parsed = response.json()
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except json.JSONDecodeError:
        return {"result": text}


def _parse_sse_json(text: str) -> dict[str, Any]:
    """Extract the last JSON data line from an SSE response."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("data:"):
            data = line[5:].strip()
            if data and data != "[DONE]":
                try:
                    parsed = json.loads(data)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    continue
    return {"result": text}
