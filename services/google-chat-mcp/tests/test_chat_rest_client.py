"""Unit tests for Chat REST ownership resolution and app-send hardening."""

from __future__ import annotations

import pytest

from ruvos_google_chat_mcp.app_message_registry import (
    extract_message_name_from_app_send_result,
    is_app_sent_message,
    mark_app_sent_message,
    use_test_registry,
)
from ruvos_google_chat_mcp.chat_rest_client import (
    ChatRestError,
    _assert_user_can_mutate_message,
    _assert_user_owns_message,
    _is_app_or_bot_sender,
    _sender_matches_authenticated_user,
)


AUTHENTICATED_USER = {
    "name": "users/francis@ruvos.com",
    "email": "francis@ruvos.com",
    "sub": "104087917902803317744",
}

# Live App Send shape (v0.5.2): Chat REST GET returns HUMAN + matching user id.
APP_SEND_MESSAGE_FIXTURE = {
    "name": "spaces/AAAA/messages/HXdsQCgjiBw",
    "sender": {
        "name": "users/104087917902803317744",
        "type": "HUMAN",
        "displayName": "Francis",
    },
    "text": "App Send test",
    "createTime": "2026-09-17T12:00:00.000000Z",
}


@pytest.fixture
def app_sent_registry() -> set[str]:
    registry: set[str] = set()
    use_test_registry(registry)
    yield registry
    use_test_registry(None)


class TestSenderMatchesAuthenticatedUser:
    def test_matches_by_canonical_numeric_user_id_and_email(self) -> None:
        sender = {
            "name": "users/123456789",
            "type": "HUMAN",
            "email": "francis@ruvos.com",
        }
        assert _sender_matches_authenticated_user(sender, AUTHENTICATED_USER)

    def test_matches_by_email_alias_name(self) -> None:
        sender = {
            "name": "users/francis@ruvos.com",
            "type": "HUMAN",
        }
        assert _sender_matches_authenticated_user(sender, AUTHENTICATED_USER)

    def test_matches_by_numeric_user_id_without_sender_email(self) -> None:
        sender = {
            "name": "users/104087917902803317744",
            "type": "HUMAN",
        }
        assert _sender_matches_authenticated_user(sender, AUTHENTICATED_USER)

    def test_rejects_other_numeric_user_id_without_sender_email(self) -> None:
        sender = {
            "name": "users/987654321",
            "type": "HUMAN",
        }
        assert not _sender_matches_authenticated_user(sender, AUTHENTICATED_USER)

    def test_rejects_other_user(self) -> None:
        sender = {
            "name": "users/987654321",
            "type": "HUMAN",
            "email": "other@ruvos.com",
        }
        assert not _sender_matches_authenticated_user(sender, AUTHENTICATED_USER)


class TestIsAppOrBotSender:
    def test_rejects_bot_type(self) -> None:
        sender = {"name": "users/app", "type": "BOT"}
        assert _is_app_or_bot_sender(sender)

    def test_rejects_bots_resource_name(self) -> None:
        sender = {"name": "bots/123", "type": "HUMAN"}
        assert _is_app_or_bot_sender(sender)

    def test_rejects_non_users_resource_name(self) -> None:
        sender = {"name": "apps/chat-mcp", "type": "HUMAN"}
        assert _is_app_or_bot_sender(sender)

    def test_rejects_missing_sender_name(self) -> None:
        sender = {"type": "HUMAN"}
        assert _is_app_or_bot_sender(sender)

    def test_allows_human_users_resource(self) -> None:
        sender = {
            "name": "users/104087917902803317744",
            "type": "HUMAN",
        }
        assert not _is_app_or_bot_sender(sender)


class TestAssertUserOwnsMessage:
    def test_allows_user_authored_message(self) -> None:
        message = {
            "sender": {
                "name": "users/123456789",
                "type": "HUMAN",
                "email": "francis@ruvos.com",
            }
        }
        _assert_user_owns_message(message, AUTHENTICATED_USER)

    def test_allows_numeric_sender_without_email(self) -> None:
        message = {
            "sender": {
                "name": "users/104087917902803317744",
                "type": "HUMAN",
            }
        }
        _assert_user_owns_message(message, AUTHENTICATED_USER)

    def test_rejects_app_message_with_clear_error(self) -> None:
        message = {
            "sender": {
                "name": "users/app",
                "type": "BOT",
            }
        }
        with pytest.raises(ChatRestError, match="app/bot messages"):
            _assert_user_owns_message(message, AUTHENTICATED_USER)

    def test_rejects_bots_resource_name_with_app_bot_error(self) -> None:
        message = {
            "sender": {
                "name": "bots/123",
                "type": "HUMAN",
            }
        }
        with pytest.raises(ChatRestError, match="app/bot messages"):
            _assert_user_owns_message(message, AUTHENTICATED_USER)

    def test_rejects_other_human_message(self) -> None:
        message = {
            "sender": {
                "name": "users/987654321",
                "type": "HUMAN",
                "email": "other@ruvos.com",
            }
        }
        with pytest.raises(ChatRestError, match="not authored by the authenticated user"):
            _assert_user_owns_message(message, AUTHENTICATED_USER)

    def test_rejects_missing_sender(self) -> None:
        with pytest.raises(ChatRestError, match="no sender"):
            _assert_user_owns_message({}, AUTHENTICATED_USER)

    def test_live_app_send_shape_passes_field_checks_but_not_registry(self) -> None:
        """App Send GET shape is indistinguishable from user REST send by sender alone."""
        _assert_user_owns_message(APP_SEND_MESSAGE_FIXTURE, AUTHENTICATED_USER)


class TestAssertUserCanMutateMessage:
    @pytest.mark.asyncio
    async def test_rejects_registered_app_send_before_mutate(
        self, app_sent_registry: set[str]
    ) -> None:
        message_name = APP_SEND_MESSAGE_FIXTURE["name"]
        await mark_app_sent_message(message_name)

        with pytest.raises(ChatRestError, match="app/bot messages"):
            await _assert_user_can_mutate_message(
                message_name,
                APP_SEND_MESSAGE_FIXTURE,
                AUTHENTICATED_USER,
            )

    @pytest.mark.asyncio
    async def test_allows_unregistered_user_message(
        self, app_sent_registry: set[str]
    ) -> None:
        message = {
            "name": "spaces/AAAA/messages/userMsg123",
            "sender": {
                "name": "users/104087917902803317744",
                "type": "HUMAN",
            },
        }
        await _assert_user_can_mutate_message(
            message["name"],
            message,
            AUTHENTICATED_USER,
        )

    @pytest.mark.asyncio
    async def test_rejects_bot_sender_with_app_bot_error(
        self, app_sent_registry: set[str]
    ) -> None:
        message = {
            "name": "spaces/AAAA/messages/botMsg",
            "sender": {"name": "users/app", "type": "BOT"},
        }
        with pytest.raises(ChatRestError, match="app/bot messages"):
            await _assert_user_can_mutate_message(
                message["name"],
                message,
                AUTHENTICATED_USER,
            )


class TestAppMessageRegistry:
    @pytest.mark.asyncio
    async def test_mark_and_check(self, app_sent_registry: set[str]) -> None:
        message_name = "spaces/AAAA/messages/HXdsQCgjiBw"
        assert not await is_app_sent_message(message_name)
        await mark_app_sent_message(message_name)
        assert await is_app_sent_message(message_name)

    def test_extract_message_name_from_mcp_response(self) -> None:
        result = {
            "message": {
                "messageId": "spaces/AAAA/messages/HXdsQCgjiBw",
                "plaintextBody": "hello",
            }
        }
        assert (
            extract_message_name_from_app_send_result(result)
            == "spaces/AAAA/messages/HXdsQCgjiBw"
        )
