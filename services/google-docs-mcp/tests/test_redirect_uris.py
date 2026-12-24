"""Exact-match OAuth client redirect allowlist for Cursor and hosted Claude."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from ruvos_google_docs_mcp.auth import build_auth_provider
from ruvos_google_docs_mcp.config import CURSOR_REDIRECT_URIS, Settings

_EXPECTED_REDIRECT_URIS = (
    "http://localhost:8787/callback",
    "https://www.cursor.com/agents/mcp/oauth/callback",
    "https://claude.ai/api/mcp/auth_callback",
)

_REJECTED_REDIRECT_URIS = (
    "https://claude.com/api/mcp/auth_callback",
    "https://claude.ai/api/mcp/auth_callback/",
    "https://claude.ai/api/mcp/auth_callback?x=1",
    "http://claude.ai/api/mcp/auth_callback",
    "https://claude.ai/api/mcp/oauth/callback",
    "https://*.claude.ai/api/mcp/auth_callback",
    "https://evil.example/callback",
    "http://localhost:3118/callback",
)


def test_cursor_redirect_uris_exact_entries() -> None:
    assert CURSOR_REDIRECT_URIS == _EXPECTED_REDIRECT_URIS
    assert len(CURSOR_REDIRECT_URIS) == 3


def test_cursor_redirect_uris_have_no_wildcards() -> None:
    assert all("*" not in uri for uri in CURSOR_REDIRECT_URIS)


def test_cursor_redirect_uris_reject_near_misses() -> None:
    for uri in _REJECTED_REDIRECT_URIS:
        assert uri not in CURSOR_REDIRECT_URIS


@patch("ruvos_google_docs_mcp.auth.GoogleProvider")
def test_build_auth_provider_passes_allowed_client_redirect_uris(
    mock_google_provider: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("USE_MEMORY_STORAGE", "1")
    monkeypatch.delenv("REDIS_URL", raising=False)
    settings = Settings(
        google_client_id="test-client-id",
        google_client_secret="test-client-secret",
        base_url="https://google-docs-mcp.example.com",
        jwt_signing_key="test-jwt-signing-key",
        storage_encryption_key="n1YtgGYT4Ox1QF0lRw65ONIzJbF_CJ-yfAZitF5hKtc=",
        port=8080,
        host="0.0.0.0",
        log_level="INFO",
    )

    build_auth_provider(settings)

    mock_google_provider.assert_called_once()
    kwargs = mock_google_provider.call_args.kwargs
    assert kwargs["allowed_client_redirect_uris"] == list(CURSOR_REDIRECT_URIS)
