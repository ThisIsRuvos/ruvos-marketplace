# Changelog

## 0.3.0

- Point remote HTTP MCP at Ruvos middle-layer (`https://google-chat-mcp.ruvos.com/mcp`) instead of `chatmcp.googleapis.com`.
- OAuth via Ruvos Authorization Server with DCR — users no longer paste Google client secrets into Cursor.
- Chat-min tools: `search_conversations`, `list_messages`, `search_messages`, `send_message`.
- AuthZ: user-scoped, fail-closed, exact-match Cursor redirect allowlist, encrypted per-user tokens, revoke on disconnect.

## 0.1.0

- Initial Ruvos packaging of Google's Chat remote MCP (direct `chatmcp.googleapis.com`).
