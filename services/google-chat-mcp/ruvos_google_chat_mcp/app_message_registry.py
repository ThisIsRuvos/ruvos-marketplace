"""Durable registry of messageNames sent via app_send_message (Chat MCP proxy).

Chat REST ``GET /v1/{messageName}`` can return ``sender.type=HUMAN`` and a
``sender.name`` that matches the OAuth user for App Send messages — field-based
detection alone is insufficient (see ARCH-AUTHZ-DUAL-SEND). We record
messageNames at ``app_send_message`` time and consult this registry in
``edit_message`` / ``delete_message`` before any Chat REST mutate.
"""

from __future__ import annotations

import os
from typing import Any

from cryptography.fernet import Fernet
from key_value.aio.stores.memory import MemoryStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

from ruvos_google_chat_mcp.redis_store import build_redis_store

_KEY_PREFIX = "app_sent:"
_REGISTRY_VALUE: dict[str, bool] = {"registered": True}

_store: FernetEncryptionWrapper | MemoryStore | None = None
_test_registry: set[str] | None = None


def _normalize_message_name(message_name: str) -> str:
    return message_name.strip()


def _storage_key(message_name: str) -> str:
    return f"{_KEY_PREFIX}{_normalize_message_name(message_name)}"


def _build_store() -> FernetEncryptionWrapper | MemoryStore:
    redis_url = os.environ.get("REDIS_URL")
    if redis_url:
        encryption_key = os.environ.get("STORAGE_ENCRYPTION_KEY", "")
        store: FernetEncryptionWrapper | MemoryStore = FernetEncryptionWrapper(
            key_value=build_redis_store(redis_url),
            fernet=Fernet(encryption_key.encode()),
        )
        return store

    return MemoryStore()


async def _get_store() -> FernetEncryptionWrapper | MemoryStore:
    global _store
    if _store is None:
        _store = _build_store()
    return _store


def use_test_registry(registry: set[str] | None) -> None:
    """Swap in an in-memory set for unit tests (bypasses encrypted KV)."""
    global _test_registry
    _test_registry = registry


def extract_message_name_from_app_send_result(result: Any) -> str | None:
    """Extract ``spaces/.../messages/...`` from an ``app_send_message`` response."""
    if not isinstance(result, dict):
        return None

    message = result.get("message")
    if isinstance(message, dict):
        for key in ("messageId", "messageName", "name"):
            value = message.get(key)
            if _looks_like_message_name(value):
                return str(value).strip()

    for key in ("messageName", "messageId"):
        value = result.get(key)
        if _looks_like_message_name(value):
            return str(value).strip()

    return None


def _looks_like_message_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("spaces/")
        and "/messages/" in value
    )


async def mark_app_sent_message(message_name: str) -> None:
    """Record a messageName returned by ``app_send_message``."""
    normalized = _normalize_message_name(message_name)
    if not _looks_like_message_name(normalized):
        return

    if _test_registry is not None:
        _test_registry.add(normalized)
        return

    store = await _get_store()
    await store.put(_storage_key(normalized), _REGISTRY_VALUE)


async def is_app_sent_message(message_name: str) -> bool:
    """Return True when ``message_name`` was sent via ``app_send_message``."""
    normalized = _normalize_message_name(message_name)
    if not _looks_like_message_name(normalized):
        return False

    if _test_registry is not None:
        return normalized in _test_registry

    store = await _get_store()
    value = await store.get(_storage_key(normalized))
    return isinstance(value, dict) and value.get("registered") is True
