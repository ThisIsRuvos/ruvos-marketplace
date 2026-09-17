"""Integration tests for app_message_registry against real key_value stores."""

from __future__ import annotations

import pytest
from key_value.aio.stores.memory import MemoryStore

from ruvos_google_chat_mcp.app_message_registry import (
    _REGISTRY_VALUE,
    _storage_key,
    is_app_sent_message,
    mark_app_sent_message,
    use_test_registry,
)


@pytest.fixture
def memory_store() -> MemoryStore:
    """Use a real MemoryStore (not the test-registry bypass)."""
    use_test_registry(None)
    store = MemoryStore()
    return store


@pytest.mark.asyncio
async def test_registry_value_is_mapping_for_store_put(memory_store: MemoryStore) -> None:
    """key_value BaseStore.put requires Mapping[str, Any], not bare str."""
    message_name = "spaces/AAAA/messages/HXdsQCgjiBw"
    key = _storage_key(message_name)

    await memory_store.put(key, _REGISTRY_VALUE)

    stored = await memory_store.get(key)
    assert isinstance(stored, dict)
    assert stored.get("registered") is True


@pytest.mark.asyncio
async def test_mark_and_is_app_sent_via_memory_store(
    memory_store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    message_name = "spaces/AAAA/messages/HXdsQCgjiBw"

    async def _get_store():
        return memory_store

    monkeypatch.setattr(
        "ruvos_google_chat_mcp.app_message_registry._get_store",
        _get_store,
    )

    assert not await is_app_sent_message(message_name)
    await mark_app_sent_message(message_name)
    assert await is_app_sent_message(message_name)
