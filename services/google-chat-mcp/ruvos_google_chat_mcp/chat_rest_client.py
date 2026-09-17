"""User-scoped Google Chat REST calls not exposed via Chat MCP."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from ruvos_google_chat_mcp.app_message_registry import is_app_sent_message
from ruvos_google_chat_mcp.config import (
    CHAT_API_URL,
    CHAT_MEMBERSHIPS_READONLY_SCOPE,
    CHAT_MESSAGES_CREATE_SCOPE,
    CHAT_MESSAGES_SCOPE,
    CHAT_SPACES_CREATE_SCOPE,
    CHAT_USERS_READSTATE_SCOPE,
    USERINFO_URL,
)

_READ_TIMESTAMP = "1970-01-01T00:00:00Z"

APP_BOT_MESSAGE_ERROR = (
    "Cannot edit/delete: message was not authored by you "
    "(app/bot messages are not supported in this wave)."
)


class ChatRestError(Exception):
    """Raised when the Chat REST API returns an error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


async def get_authenticated_user(
    access_token: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Return the authenticated human identity from OAuth userinfo claims.

    Chat REST has no standalone ``GET /users/me`` resource. Identity for
    edit/delete ownership checks comes from OpenID userinfo (``openid`` +
    ``userinfo.email`` scopes): ``sub`` is the numeric Google account id used
    in message ``sender.name`` (``users/{id}``), and ``email`` is normalized
    to ``users/{email}`` for alias comparison.
    """
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )

    if response.status_code == 401:
        raise ChatRestError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not resolve authenticated Chat user: {detail}",
            status_code=response.status_code,
        )

    claims = response.json()
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        raise ChatRestError(
            "OAuth userinfo did not return an email address (fail closed)."
        )

    normalized_email = email.strip().lower()
    return {
        "name": f"users/{normalized_email}",
        "email": normalized_email,
        "sub": claims.get("sub"),
    }


async def get_message(
    access_token: str,
    message_name: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Fetch a message by resource name (spaces/.../messages/...)."""
    resource_name = _normalize_message_name(message_name)

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            f"{CHAT_API_URL}/{resource_name}",
            headers={"Authorization": f"Bearer {access_token}"},
        )

    if response.status_code == 401:
        raise ChatRestError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code == 404:
        raise ChatRestError(
            f"Message not found: {resource_name}",
            status_code=404,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not fetch message {resource_name}: {detail}",
            status_code=response.status_code,
        )

    return response.json()


async def send_message(
    access_token: str,
    conversation_id: str,
    message_text: str,
    *,
    thread_id: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Send a user-authored message via Chat REST (appears as the human, not the app)."""
    space_name = _normalize_space_id(conversation_id)
    text = message_text.strip()
    if not text:
        raise ChatRestError("message_text must not be empty.")

    payload: dict[str, Any] = {"text": message_text}
    if thread_id is not None:
        thread_value = thread_id.strip()
        if thread_value:
            payload["thread"] = {"name": _normalize_thread_name(thread_value)}

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{CHAT_API_URL}/{space_name}/messages",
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
            f"Sending messages requires OAuth scopes {CHAT_MESSAGES_CREATE_SCOPE} "
            f"and/or {CHAT_MESSAGES_SCOPE}. "
            "Disconnect and reconnect Google Chat in Cursor to re-consent.",
            status_code=403,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not send message to {space_name}: {detail}",
            status_code=response.status_code,
        )

    message = response.json()
    return {
        "message": message,
        "messageName": message.get("name"),
        "conversationId": space_name,
    }


async def edit_message(
    access_token: str,
    message_name: str,
    message_text: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Edit a user-authored message (text only). Fail closed on app/other-user messages."""
    resource_name = _normalize_message_name(message_name)
    text = message_text.strip()
    if not text:
        raise ChatRestError("message_text must not be empty.")

    user = await get_authenticated_user(access_token, timeout=timeout)
    existing = await get_message(access_token, resource_name, timeout=timeout)
    await _assert_user_can_mutate_message(resource_name, existing, user)

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.patch(
            f"{CHAT_API_URL}/{resource_name}",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            params={"updateMask": "text"},
            json={"text": message_text},
        )

    if response.status_code == 401:
        raise ChatRestError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code == 403:
        raise ChatRestError(
            f"Editing messages requires OAuth scope {CHAT_MESSAGES_SCOPE}. "
            "Disconnect and reconnect Google Chat in Cursor to re-consent.",
            status_code=403,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not edit message {resource_name}: {detail}",
            status_code=response.status_code,
        )

    message = response.json()
    return {"message": message, "messageName": message.get("name")}


async def delete_message(
    access_token: str,
    message_name: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Delete a user-authored message. Fail closed on app/other-user messages."""
    resource_name = _normalize_message_name(message_name)

    user = await get_authenticated_user(access_token, timeout=timeout)
    existing = await get_message(access_token, resource_name, timeout=timeout)
    await _assert_user_can_mutate_message(resource_name, existing, user)

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.delete(
            f"{CHAT_API_URL}/{resource_name}",
            headers={"Authorization": f"Bearer {access_token}"},
        )

    if response.status_code == 401:
        raise ChatRestError(
            "Google Chat authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code == 403:
        raise ChatRestError(
            f"Deleting messages requires OAuth scope {CHAT_MESSAGES_SCOPE}. "
            "Disconnect and reconnect Google Chat in Cursor to re-consent.",
            status_code=403,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise ChatRestError(
            f"Could not delete message {resource_name}: {detail}",
            status_code=response.status_code,
        )

    return {"messageName": resource_name, "deleted": True}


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


def _normalize_message_name(message_name: str) -> str:
    value = message_name.strip()
    if not value.startswith("spaces/") or "/messages/" not in value:
        raise ChatRestError(
            "messageName must be a message resource name (spaces/.../messages/...), "
            f"got: {value!r}"
        )
    return value


def _normalize_thread_name(thread_id: str) -> str:
    value = thread_id.strip()
    if value.startswith("spaces/") and "/threads/" in value:
        return value
    raise ChatRestError(
        "thread_id must be spaces/{space}/threads/{thread}, "
        f"got: {value!r}"
    )


async def _assert_user_can_mutate_message(
    message_name: str,
    message: dict[str, Any],
    authenticated_user: dict[str, Any],
) -> None:
    """Shared edit/delete gate: app-send registry, then sender ownership."""
    if await is_app_sent_message(message_name):
        raise ChatRestError(APP_BOT_MESSAGE_ERROR)
    _assert_user_owns_message(message, authenticated_user)


def _assert_user_owns_message(
    message: dict[str, Any],
    authenticated_user: dict[str, Any],
) -> None:
    """Fail closed unless the message sender is the authenticated human user."""
    sender = message.get("sender")
    if not isinstance(sender, dict):
        raise ChatRestError(
            "Cannot edit/delete: message has no sender (fail closed)."
        )

    if _is_app_or_bot_sender(sender):
        raise ChatRestError(APP_BOT_MESSAGE_ERROR)

    if not _sender_matches_authenticated_user(sender, authenticated_user):
        raise ChatRestError(
            "Cannot edit/delete: message was not authored by the authenticated user."
        )


def _is_app_or_bot_sender(sender: dict[str, Any]) -> bool:
    """Return True when REST sender metadata indicates an app/bot author."""
    sender_type = sender.get("type")
    if sender_type != "HUMAN":
        return True

    sender_name = sender.get("name")
    if not isinstance(sender_name, str) or not sender_name.strip():
        return True

    normalized_name = sender_name.strip()
    if normalized_name.startswith("bots/"):
        return True
    if not normalized_name.startswith("users/"):
        return True

    return False


def _sender_matches_authenticated_user(
    sender: dict[str, Any],
    authenticated_user: dict[str, Any],
) -> bool:
    """Return True when the message sender is the authenticated human user."""
    user_email = authenticated_user.get("email")
    user_name = authenticated_user.get("name")
    user_sub = authenticated_user.get("sub")

    sender_name = sender.get("name")
    if isinstance(sender_name, str):
        if isinstance(user_name, str) and sender_name == user_name:
            return True
        if user_email and sender_name.lower() == f"users/{user_email}".lower():
            return True
        if user_sub and sender_name == f"users/{user_sub}":
            return True

    sender_email = sender.get("email")
    if (
        isinstance(sender_email, str)
        and isinstance(user_email, str)
        and sender_email.strip().lower() == user_email
    ):
        return True

    return False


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
