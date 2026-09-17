"""User-scoped Google Chat MCP tools (fail-closed, no cross-user act-as)."""

from __future__ import annotations

import re
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token

from ruvos_google_chat_mcp.app_message_registry import (
    extract_message_name_from_app_send_result,
    mark_app_sent_message,
)
from ruvos_google_chat_mcp.chat_client import ChatMcpError, call_chatmcp_tool
from ruvos_google_chat_mcp.chat_rest_client import (
    ChatRestError,
    delete_message as delete_message_rest,
    edit_message as edit_message_rest,
    list_memberships as list_memberships_rest,
    mark_as_read as mark_as_read_rest,
    mark_as_unread as mark_as_unread_rest,
    send_message as send_message_rest,
    setup_direct_message,
)
from ruvos_google_chat_mcp.people_client import PeopleApiError, search_directory_people

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _require_user_token() -> tuple[str, str]:
    """Return (google_access_token, user_subject). Fail closed if unauthenticated."""
    token = get_access_token()
    if token is None or not token.token:
        raise PermissionError("Authentication required. Connect Google Chat in Cursor.")

    subject = token.subject or token.claims.get("sub")
    if not subject:
        raise PermissionError("Authenticated token missing user identity.")

    return token.token, str(subject)


def _looks_like_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value.strip()))


def _extract_conversations(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, dict):
        conversations = result.get("conversations")
        if isinstance(conversations, list):
            return [c for c in conversations if isinstance(c, dict)]
    return []


def _conversation_id(conversation: dict[str, Any]) -> str | None:
    for key in ("conversationId", "name", "id"):
        value = conversation.get(key)
        if isinstance(value, str) and value.startswith("spaces/"):
            return value
    return None


async def _resolve_single_email(
    access_token: str,
    query_or_email: str,
) -> dict[str, Any]:
    """Resolve a query or email to one person, or return ambiguous candidates."""
    value = query_or_email.strip()
    if not value:
        raise ValueError("query_or_email must not be empty.")

    if _looks_like_email(value):
        return {"email": value.lower()}

    search = await search_directory_people(access_token, value)
    people = search.get("people") or []
    if not people:
        return {
            "status": "no_match",
            "message": f"No directory matches for '{value}'.",
            "people": [],
        }

    unique_emails: list[str] = []
    seen: set[str] = set()
    for person in people:
        email = person.get("email")
        if isinstance(email, str) and email.lower() not in seen:
            seen.add(email.lower())
            unique_emails.append(email)

    if len(unique_emails) == 1:
        return {"email": unique_emails[0]}

    return {
        "status": "ambiguous",
        "message": (
            f"Multiple directory matches for '{value}'. "
            "Pick one email and retry with find_direct_message or open_direct_message."
        ),
        "candidates": people,
    }


async def _find_existing_dm(
    access_token: str,
    email: str,
) -> dict[str, Any]:
    """Search for an existing 1:1 DM with the given email."""
    result = await call_chatmcp_tool(
        access_token,
        "search_conversations",
        {"participants": [email]},
    )
    conversations = _extract_conversations(result)
    for conversation in conversations:
        conversation_id = _conversation_id(conversation)
        if conversation_id:
            return {
                "status": "found",
                "conversationId": conversation_id,
                "conversation": conversation,
            }

    return {
        "status": "no_existing_dm",
        "message": f"No existing direct message with {email}.",
        "email": email,
    }


def register_tools(mcp: FastMCP) -> None:
    """Register chat-min plus people/DM tools on the FastMCP server."""

    @mcp.tool(
        name="search_people",
        description=(
            "Search your Google Workspace directory for people by name, nickname, or "
            "email. Use this before find_direct_message or open_direct_message when you "
            "only have a name — never pass bare names into search_conversations.participants "
            "(participants requires email addresses only)."
        ),
    )
    async def search_people(
        query: str,
        page_size: int | None = None,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            return await search_directory_people(
                access_token,
                query,
                page_size=page_size or 25,
                page_token=page_token,
            )
        except PeopleApiError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="find_direct_message",
        description=(
            "Find an existing 1:1 Google Chat direct message with someone. Provide an "
            "email, or a name/nickname query (which runs search_people first). If the "
            "query is ambiguous, returns candidates — never guesses. Does not create a "
            "new DM; use open_direct_message to create one."
        ),
    )
    async def find_direct_message(
        query_or_email: str,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            resolved = await _resolve_single_email(access_token, query_or_email)
        except PeopleApiError as exc:
            raise PermissionError(str(exc)) from exc

        if "email" not in resolved:
            return resolved

        try:
            return await _find_existing_dm(access_token, resolved["email"])
        except ChatMcpError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="open_direct_message",
        description=(
            "Open a 1:1 Google Chat direct message with someone by email or directory "
            "query. Finds an existing DM first; if none exists, creates one via "
            "spaces.setup as the authenticated user (exactly one other human — no "
            "group chats or named spaces). Ambiguous queries return candidates instead "
            "of guessing."
        ),
    )
    async def open_direct_message(
        query_or_email: str,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            resolved = await _resolve_single_email(access_token, query_or_email)
        except PeopleApiError as exc:
            raise PermissionError(str(exc)) from exc

        if "email" not in resolved:
            return resolved

        email = resolved["email"]
        try:
            existing = await _find_existing_dm(access_token, email)
            if existing.get("status") == "found":
                return {
                    "status": "found",
                    "conversationId": existing["conversationId"],
                    "email": email,
                    "created": False,
                }

            created = await setup_direct_message(access_token, email)
            return {
                "status": "opened",
                "conversationId": created["conversationId"],
                "email": email,
                "created": True,
            }
        except (ChatMcpError, ChatRestError) as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="search_conversations",
        description=(
            "Search Google Chat spaces and group chats by display name "
            "(space_name_query). For finding people or DMs, use search_people then "
            "find_direct_message or open_direct_message — do not pass bare names into "
            "participants (email addresses only)."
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
        try:
            return await call_chatmcp_tool(access_token, "search_conversations", arguments)
        except ChatMcpError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="list_messages",
        description=(
            "List messages from a Google Chat conversation in Markdown format. "
            "Requires a conversationId (e.g. spaces/AAAA...) from search_conversations, "
            "find_direct_message, or open_direct_message."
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
        try:
            return await call_chatmcp_tool(access_token, "list_messages", arguments)
        except ChatMcpError as exc:
            raise PermissionError(str(exc)) from exc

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
        try:
            return await call_chatmcp_tool(access_token, "search_messages", arguments)
        except ChatMcpError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="send_message",
        description=(
            "DEFAULT path for conversational Google Chat: send a message as the "
            "authenticated human (not the Chat app). Use for tell/DM/reply requests — "
            "e.g. 'send X a message', 'tell Y …', 'DM Z'. Message appears as you in "
            "Chat (no App badge / not 'for You'). Supports plain text; use "
            "search_conversations for spaces or open_direct_message / "
            "find_direct_message for DMs. Do NOT use for system notifications — use "
            "app_send_message instead."
        ),
    )
    async def send_message(
        conversation_id: str,
        message_text: str,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            return await send_message_rest(
                access_token,
                conversation_id,
                message_text,
                thread_id=thread_id,
            )
        except ChatRestError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="app_send_message",
        description=(
            "App Send: post as the Chat MCP app (shows App · for You badge). Use ONLY "
            "for system notifications, digests, or bot-style alerts — or when the user "
            "explicitly asks for App Send. Never use for conversational tell/DM/reply "
            "(use send_message instead). Supports Markdown formatting via the Chat MCP "
            "proxy. App Send messages cannot be edited or deleted via edit_message / "
            "delete_message in this wave."
        ),
    )
    async def app_send_message(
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
        try:
            result = await call_chatmcp_tool(access_token, "send_message", arguments)
        except ChatMcpError as exc:
            raise PermissionError(str(exc)) from exc

        message_name = extract_message_name_from_app_send_result(result)
        if message_name:
            await mark_app_sent_message(message_name)
        return result

    @mcp.tool(
        name="edit_message",
        description=(
            "Edit the text of a Google Chat message authored by the authenticated user "
            "(user REST send only). Requires messageName from a prior send_message "
            "response (spaces/.../messages/...). Fail closed on app-authored or "
            "other-user messages. Text-only update (no cards). Do not use for App Send "
            "messages."
        ),
    )
    async def edit_message(
        message_name: str,
        message_text: str,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            return await edit_message_rest(
                access_token,
                message_name,
                message_text,
            )
        except ChatRestError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="delete_message",
        description=(
            "Delete a Google Chat message authored by the authenticated user "
            "(user REST send only). Requires messageName from a prior send_message "
            "response (spaces/.../messages/...). Fail closed on app-authored or "
            "other-user messages. Do not use for App Send messages."
        ),
    )
    async def delete_message(
        message_name: str,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            return await delete_message_rest(access_token, message_name)
        except ChatRestError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="list_memberships",
        description=(
            "List members of a Google Chat space or group chat. Requires a known "
            "conversationId (spaces/...) from search_conversations or a prior DM lookup."
        ),
    )
    async def list_memberships(
        conversation_id: str,
        page_size: int | None = None,
        page_token: str | None = None,
        membership_filter: str | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        try:
            return await list_memberships_rest(
                access_token,
                conversation_id,
                page_size=page_size,
                page_token=page_token,
                membership_filter=membership_filter,
            )
        except ChatRestError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="mark_as_read",
        description=(
            "Mark Google Chat conversations or threads as read for the authenticated "
            "user. Provide conversationIds and/or threadIds from prior list/search "
            "results."
        ),
    )
    async def mark_as_read(
        conversation_ids: list[str] | None = None,
        thread_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        if not conversation_ids and not thread_ids:
            raise ValueError(
                "At least one of conversation_ids or thread_ids is required."
            )
        try:
            return await mark_as_read_rest(
                access_token,
                conversation_ids=conversation_ids,
                thread_ids=thread_ids,
            )
        except ChatRestError as exc:
            raise PermissionError(str(exc)) from exc

    @mcp.tool(
        name="mark_as_unread",
        description=(
            "Mark Google Chat conversations or threads as unread for the authenticated "
            "user. Provide conversationIds and/or threadIds from prior list/search "
            "results."
        ),
    )
    async def mark_as_unread(
        conversation_ids: list[str] | None = None,
        thread_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        if not conversation_ids and not thread_ids:
            raise ValueError(
                "At least one of conversation_ids or thread_ids is required."
            )
        try:
            return await mark_as_unread_rest(
                access_token,
                conversation_ids=conversation_ids,
                thread_ids=thread_ids,
            )
        except ChatRestError as exc:
            raise PermissionError(str(exc)) from exc
