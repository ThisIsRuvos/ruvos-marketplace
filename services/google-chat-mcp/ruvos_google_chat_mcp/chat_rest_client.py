"""User-scoped Google Chat REST calls not exposed via Chat MCP."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from ruvos_google_chat_mcp.config import (
    CHAT_API_URL,
    CHAT_MEMBERSHIPS_READONLY_SCOPE,
    CHAT_SPACES_CREATE_SCOPE,
    CHAT_USERS_READSTATE_SCOPE,
)

_READ_TIMESTAMP = "1970-01-01T00:00:00Z"


class ChatRestError(Exception):
    """Raised when the Chat REST API returns an error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


async def setup_direct_message(
    access_token: str,
    other_user_email: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Create or return an existing 1:1 DM via spaces.setup (chat.spaces.create).

    AuthZ locks:
    - Exactly one other human membership; caller is implicit (no act-as).
    - DIRECT_MESSAGE only — not named spaces or group chats.
    """
    email = other_user_email.strip()
    if not email or "@" not in email:
        raise ChatRestError(
            "open_direct_message requires a resolved email address for the other user."
        )

    payload = {
        "space": {
            "spaceType": "DIRECT_MESSAGE",
            "singleUserBotDm": False,
        },
        "memberships": [
            {
                "member": {
                    "name": f"users/{email}",
                    "type": "HUMAN",
                }
            }
        ],
    }

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{CHAT_API_URL}/spaces:setup",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )

    if response.status_code == 401:
        raise ChatRestError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code == 403:
        raise ChatRestError(
            f"Creating a DM requires OAuth scope {CHAT_SPACES_CREATE_SCOPE}. "
            "Disconnect and reconnect Google Chat in Cursor to re-consent.",
            status_code=403,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not open direct message with {email}: {detail}",
            status_code=response.status_code,
        )

    space = response.json()
    conversation_id = space.get("name")
    if not conversation_id:
        raise ChatRestError("Chat API returned a space without a conversation id.")

    return {
        "conversationId": conversation_id,
        "spaceType": space.get("spaceType"),
        "created": True,
    }


async def list_memberships(
    access_token: str,
    conversation_id: str,
    *,
    page_size: int | None = None,
    page_token: str | None = None,
    membership_filter: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """List space memberships via Chat REST (chat.memberships.readonly)."""
    space_name = _normalize_space_id(conversation_id)
    params: dict[str, Any] = {}
    if page_size is not None:
        params["pageSize"] = min(max(page_size, 1), 50)
    if page_token is not None:
        params["pageToken"] = page_token
    if membership_filter == "JOINED_AND_INVITED":
        params["showInvited"] = True

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            f"{CHAT_API_URL}/{space_name}/members",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
        )

    if response.status_code == 401:
        raise ChatRestError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code == 403:
        raise ChatRestError(
            f"Listing memberships requires OAuth scope {CHAT_MEMBERSHIPS_READONLY_SCOPE}. "
            "Disconnect and reconnect Google Chat in Cursor to re-consent.",
            status_code=403,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not list memberships for {space_name}: {detail}",
            status_code=response.status_code,
        )

    return response.json()


async def mark_as_read(
    access_token: str,
    *,
    conversation_ids: list[str] | None = None,
    thread_ids: list[str] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Mark conversations/threads read via Chat REST (chat.users.readstate)."""
    return await _update_read_state(
        access_token,
        conversation_ids=conversation_ids,
        thread_ids=thread_ids,
        read=True,
        timeout=timeout,
    )


async def mark_as_unread(
    access_token: str,
    *,
    conversation_ids: list[str] | None = None,
    thread_ids: list[str] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Mark conversations/threads unread via Chat REST (chat.users.readstate)."""
    return await _update_read_state(
        access_token,
        conversation_ids=conversation_ids,
        thread_ids=thread_ids,
        read=False,
        timeout=timeout,
    )


async def _update_read_state(
    access_token: str,
    *,
    conversation_ids: list[str] | None,
    thread_ids: list[str] | None,
    read: bool,
    timeout: float,
) -> dict[str, Any]:
    failed_conversations: dict[str, dict[str, Any]] = {}
    failed_threads: dict[str, dict[str, Any]] = {}
    last_read_time = (
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        if read
        else _READ_TIMESTAMP
    )

    async with httpx.AsyncClient(timeout=timeout) as client:
        for index, conversation_id in enumerate(conversation_ids or []):
            try:
                space_name = _normalize_space_id(conversation_id)
            except ChatRestError as exc:
                failed_conversations[str(index)] = _status_from_error(exc)
                continue

            resource_name = f"users/me/{space_name}/spaceReadState"
            response = await client.patch(
                f"{CHAT_API_URL}/{resource_name}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                params={"updateMask": "lastReadTime"},
                json={
                    "name": resource_name,
                    "lastReadTime": last_read_time,
                },
            )
            if response.status_code >= 400:
                failed_conversations[str(index)] = _status_from_response(response)

        for index, thread_id in enumerate(thread_ids or []):
            try:
                resource_name = _normalize_thread_read_state_name(thread_id)
            except ChatRestError as exc:
                failed_threads[str(index)] = _status_from_error(exc)
                continue

            response = await client.patch(
                f"{CHAT_API_URL}/{resource_name}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                params={"updateMask": "lastReadTime"},
                json={
                    "name": resource_name,
                    "lastReadTime": last_read_time,
                },
            )
            if response.status_code >= 400:
                failed_threads[str(index)] = _status_from_response(response)

    if failed_conversations or failed_threads:
        if _only_scope_errors(failed_conversations, failed_threads):
            raise ChatRestError(
                f"Updating read state requires OAuth scope {CHAT_USERS_READSTATE_SCOPE}. "
                "Disconnect and reconnect Google Chat in Cursor to re-consent.",
                status_code=403,
            )

    return {
        "failedConversationReadStates": failed_conversations,
        "failedThreadReadStates": failed_threads,
    }


def _normalize_space_id(conversation_id: str) -> str:
    value = conversation_id.strip()
    if not value.startswith("spaces/"):
        raise ChatRestError(
            f"conversationId must be a space resource name (spaces/...), got: {value!r}"
        )
    return value


def _normalize_thread_read_state_name(thread_id: str) -> str:
    value = thread_id.strip()
    prefix = "spaces/"
    if not value.startswith(prefix) or "/threads/" not in value:
        raise ChatRestError(
            "threadId must be spaces/{space}/threads/{thread}, "
            f"got: {value!r}"
        )
    return f"users/me/{value}/threadReadState"


def _status_from_error(exc: ChatRestError) -> dict[str, Any]:
    return {
        "code": exc.status_code or 3,
        "message": str(exc),
    }


def _status_from_response(response: httpx.Response) -> dict[str, Any]:
    return {
        "code": response.status_code,
        "message": _extract_error_message(response),
    }


def _only_scope_errors(
    failed_conversations: dict[str, dict[str, Any]],
    failed_threads: dict[str, dict[str, Any]],
) -> bool:
    failures = list(failed_conversations.values()) + list(failed_threads.values())
    return bool(failures) and all(item.get("code") == 403 for item in failures)


def _extract_error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error", {})
        if isinstance(error, dict):
            return error.get("message", response.text)
    except Exception:
        pass
    return response.text or "unknown error"
