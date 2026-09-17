# Ruvos Marketplace

Cursor / Grok Bot **Team Marketplace** for Ruvos plugins.

## Layout

- `.cursor-plugin/marketplace.json` — marketplace manifest
- `plugins/<name>/` — one Cursor plugin per folder (Gmail-shaped)
- `services/google-chat-mcp/` — Ruvos OAuth middle-layer MCP server (FastMCP + Cloud Run)

## Plugins

| Plugin | Path |
|--------|------|
| Ruvos Google Chat | `plugins/ruvos-google-chat/` |

## Install (Ruvos)

1. Admin: Dashboard → Plugins → Team Marketplaces → **Import from Repo** → GitHub URL below.
2. Marketplace Access: All Members. Auto Refresh on.
3. Customize → install **Ruvos Google Chat** → Connect (OAuth via Ruvos AS; no Google client secret in Cursor).

## Deploy (Google Chat MCP server)

See [`services/google-chat-mcp/README.md`](services/google-chat-mcp/README.md) for GCP/Cloud Run checklist.

## Repo

https://github.com/ThisIsRuvos/ruvos-marketplace

## License

MIT
