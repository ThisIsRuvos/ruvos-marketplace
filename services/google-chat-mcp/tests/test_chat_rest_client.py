"""Unit tests for Chat REST ownership resolution."""

from __future__ import annotations

import pytest

from ruvos_google_chat_mcp.chat_rest_client import (
    ChatRestError,
    _assert_user_owns_message,
    _sender_matches_authenticated_user,
)


AUTHENTICATED_USER = {
    "name": "users/francis@ruvos.com",
    "email": "francis@ruvos.com",
    "sub": "104087917902803317744",
}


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
