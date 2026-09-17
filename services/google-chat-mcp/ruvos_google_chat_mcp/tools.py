"""User-scoped Google Chat MCP tools (fail-closed, no cross-user act-as)."""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token

from ruvos_google_chat_mcp.chat_client import call_chatmcp_tool


def _require_user_token() -> tuple[str, str]:
    """Return (google_access_token, user_subject). Fail closed if unauthenticated."""
    token = get_access_token()
    if token is None or not token.token:
        raise PermissionError("Authentication required. Connect Google Chat in Cursor.")

    subject = token.subject or token.claims.get("sub")
    if not subject:
        raise PermissionError("Authenticated token missing user identity.")

    return token.token, str(subject)


def register_tools(mcp: FastMCP) -> None:
    """Register the chat-min tool surface on the FastMCP server."""

    @mcp.tool(
        name="search_conversations",
        description=(
            "Search Google Chat conversations (spaces, DMs, group chats) by display "
            "name or participants. Returns conversation metadata, not message content."
        ),
    )
    async def search_conversations(
        space_name_query: str | None = None,
        page_size: int | None = None,
        page_token: str | None = None,
        participants: list[str] | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        arguments: dict[str, Any] = {}
        if space_name_query is not None:
            arguments["spaceNameQuery"] = space_name_query
        if page_size is not None:
            arguments["pageSize"] = page_size
        if page_token is not None:
            arguments["pageToken"] = page_token
        if participants is not None:
            arguments["participants"] = participants
        return await call_chatmcp_tool(access_token, "search_conversations", arguments)

    @mcp.tool(
        name="list_messages",
        description=(
            "List messages from a Google Chat conversation in Markdown format. "
            "Requires a conversationId (e.g. spaces/AAAA...)."
        ),
    )
    async def list_messages(
        conversation_id: str,
        thread_id: str | None = None,
        page_size: int | None = None,
        page_token: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        arguments: dict[str, Any] = {"conversationId": conversation_id}
        if thread_id is not None:
            arguments["threadId"] = thread_id
        if page_size is not None:
            arguments["pageSize"] = page_size
        if page_token is not None:
            arguments["pageToken"] = page_token
        if start_time is not None:
            arguments["startTime"] = start_time
        if end_time is not None:
            arguments["endTime"] = end_time
        return await call_chatmcp_tool(access_token, "list_messages", arguments)

    @mcp.tool(
        name="search_messages",
        description=(
            "Search Google Chat message content by keywords, sender, time range, "
            "and other filters. Returns messages in Markdown format."
        ),
    )
    async def search_messages(
        search_parameters: dict[str, Any] | None = None,
        page_size: int | None = None,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        arguments: dict[str, Any] = {}
        if search_parameters is not None:
            arguments["searchParameters"] = search_parameters
        if page_size is not None:
            arguments["pageSize"] = page_size
        if page_token is not None:
            arguments["pageToken"] = page_token
        return await call_chatmcp_tool(access_token, "search_messages", arguments)

    @mcp.tool(
        name="send_message",
        description=(
            "Send a Google Chat message to a conversation. Supports Markdown formatting. "
            "Use search_conversations to find conversationId values."
        ),
    )
    async def send_message(
        conversation_id: str,
        message_text: str,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        arguments: dict[str, Any] = {
            "conversationId": conversation_id,
            "messageText": message_text,
        }
        if thread_id is not None:
            arguments["threadId"] = thread_id
        return await call_chatmcp_tool(access_token, "send_message", arguments)
