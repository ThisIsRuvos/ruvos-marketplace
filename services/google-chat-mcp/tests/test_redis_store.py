"""Unit tests for Memorystore TLS RedisStore helper."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from ruvos_google_chat_mcp.redis_store import (
    RedisTlsConfigError,
    _MEMORYSTORE_CA_PATH,
    _write_ca_cert_once,
    build_redis_store,
)

_SAMPLE_CA_PEM = """-----BEGIN CERTIFICATE-----
MIIBkTCB+wIJAKexample
-----END CERTIFICATE-----"""


@pytest.fixture(autouse=True)
def _clean_ca_file() -> None:
    if _MEMORYSTORE_CA_PATH.exists():
        _MEMORYSTORE_CA_PATH.unlink()


def test_write_ca_cert_once_creates_file_with_mode_0600() -> None:
    path = _write_ca_cert_once(_SAMPLE_CA_PEM)
    assert path == _MEMORYSTORE_CA_PATH
    assert path.exists()
    assert path.read_text(encoding="utf-8") == _SAMPLE_CA_PEM.strip() + "\n"
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_write_ca_cert_once_skips_rewrite_when_unchanged() -> None:
    _write_ca_cert_once(_SAMPLE_CA_PEM)
    mtime_before = _MEMORYSTORE_CA_PATH.stat().st_mtime
    _write_ca_cert_once(_SAMPLE_CA_PEM)
    assert _MEMORYSTORE_CA_PATH.stat().st_mtime == mtime_before


@patch("key_value.aio.stores.redis.RedisStore")
def test_build_redis_store_with_ca_cert(
    mock_redis_store: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REDIS_CA_CERT", _SAMPLE_CA_PEM)
    redis_url = "rediss://:secret@10.0.0.5:6378/0"

    build_redis_store(redis_url)

    mock_redis_store.assert_called_once_with(
        url=redis_url,
        ssl_ca_certs=str(_MEMORYSTORE_CA_PATH),
    )
    assert _MEMORYSTORE_CA_PATH.exists()


def test_build_redis_store_rediss_without_ca_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REDIS_CA_CERT", raising=False)
    monkeypatch.delenv("ALLOW_REDIS_INSECURE_TLS", raising=False)
    redis_url = "rediss://:secret@10.0.0.5:6378/0"

    with pytest.raises(RedisTlsConfigError, match="REDIS_CA_CERT is required"):
        build_redis_store(redis_url)

    assert not _MEMORYSTORE_CA_PATH.exists()


@patch("key_value.aio.stores.redis.RedisStore")
def test_build_redis_store_rediss_insecure_tls_only_when_explicitly_allowed(
    mock_redis_store: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REDIS_CA_CERT", raising=False)
    monkeypatch.setenv("ALLOW_REDIS_INSECURE_TLS", "1")
    redis_url = "rediss://:secret@10.0.0.5:6378/0"

    build_redis_store(redis_url)

    mock_redis_store.assert_called_once_with(url=redis_url, ssl_cert_reqs="none")
    assert not _MEMORYSTORE_CA_PATH.exists()


@patch("key_value.aio.stores.redis.RedisStore")
def test_build_redis_store_plain_redis_no_ssl_kwargs(
    mock_redis_store: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REDIS_CA_CERT", raising=False)
    redis_url = "redis://10.0.0.5:6379/0"

    build_redis_store(redis_url)

    mock_redis_store.assert_called_once_with(url=redis_url)
