"""Ensure edit/delete never call Chat REST mutate for app-sent messages."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from ruvos_google_chat_mcp.app_message_registry import mark_app_sent_message, use_test_registry
from ruvos_google_chat_mcp.chat_rest_client import ChatRestError, delete_message, edit_message

AUTHENTICATED_USER = {
    "name": "users/francis@ruvos.com",
    "email": "francis@ruvos.com",
    "sub": "104087917902803317744",
}

APP_SEND_MESSAGE = {
    "name": "spaces/AAAA/messages/HXdsQCgjiBw",
    "sender": {
        "name": "users/104087917902803317744",
        "type": "HUMAN",
    },
    "text": "App Send test",
}


@pytest.fixture
def app_sent_registry() -> set[str]:
    registry: set[str] = set()
    use_test_registry(registry)
    yield registry
    use_test_registry(None)


@pytest.mark.asyncio
async def test_edit_message_skips_patch_for_registered_app_send(
    app_sent_registry: set[str],
) -> None:
    message_name = APP_SEND_MESSAGE["name"]
    await mark_app_sent_message(message_name)

    with (
        patch(
            "ruvos_google_chat_mcp.chat_rest_client.get_authenticated_user",
            new=AsyncMock(return_value=AUTHENTICATED_USER),
        ),
        patch(
            "ruvos_google_chat_mcp.chat_rest_client.get_message",
            new=AsyncMock(return_value=APP_SEND_MESSAGE),
        ),
        patch("httpx.AsyncClient") as client_cls,
    ):
        with pytest.raises(ChatRestError, match="app/bot messages"):
            await edit_message("token", message_name, "updated text")
        client_cls.assert_not_called()


@pytest.mark.asyncio
async def test_delete_message_skips_delete_for_registered_app_send(
    app_sent_registry: set[str],
) -> None:
    message_name = APP_SEND_MESSAGE["name"]
    await mark_app_sent_message(message_name)

    with (
        patch(
            "ruvos_google_chat_mcp.chat_rest_client.get_authenticated_user",
            new=AsyncMock(return_value=AUTHENTICATED_USER),
        ),
        patch(
            "ruvos_google_chat_mcp.chat_rest_client.get_message",
            new=AsyncMock(return_value=APP_SEND_MESSAGE),
        ),
        patch("httpx.AsyncClient") as client_cls,
    ):
        with pytest.raises(ChatRestError, match="app/bot messages"):
            await delete_message("token", message_name)
        client_cls.assert_not_called()


@pytest.mark.asyncio
async def test_edit_message_calls_patch_for_user_send(app_sent_registry: set[str]) -> None:
    message_name = "spaces/AAAA/messages/userMsg123"
    user_message = {
        "name": message_name,
        "sender": {
            "name": "users/104087917902803317744",
            "type": "HUMAN",
        },
        "text": "hello",
    }

    patch_response = httpx.Response(
        200,
        json={**user_message, "text": "updated"},
        request=httpx.Request("PATCH", "https://chat.googleapis.com/v1/" + message_name),
    )

    with (
        patch(
            "ruvos_google_chat_mcp.chat_rest_client.get_authenticated_user",
            new=AsyncMock(return_value=AUTHENTICATED_USER),
        ),
        patch(
            "ruvos_google_chat_mcp.chat_rest_client.get_message",
            new=AsyncMock(return_value=user_message),
        ),
        patch("httpx.AsyncClient") as client_cls,
    ):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.patch = AsyncMock(return_value=patch_response)
        client_cls.return_value = client

        result = await edit_message("token", message_name, "updated")
        client.patch.assert_awaited_once()
        assert result["messageName"] == message_name
