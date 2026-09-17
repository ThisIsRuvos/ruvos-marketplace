"""User-scoped Google Chat REST calls not exposed via Chat MCP."""

from __future__ import annotations

from typing import Any

import httpx

from ruvos_google_chat_mcp.config import CHAT_API_URL, CHAT_SPACES_CREATE_SCOPE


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


def _extract_error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error", {})
        if isinstance(error, dict):
            return error.get("message", response.text)
    except Exception:
        pass
    return response.text or "unknown error"
