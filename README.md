# Ruvos Marketplace

Cursor / Grok Bot **Team Marketplace** for Ruvos plugins.

## Layout

- `.cursor-plugin/marketplace.json` — marketplace manifest
- `plugins/<name>/` — one Cursor plugin per folder (Gmail-shaped)
- `services/google-chat-mcp/` — Ruvos OAuth middle-layer MCP server for Google Chat (FastMCP + Cloud Run)
- `services/google-docs-mcp/` — sibling MCP for in-place Google Docs edits (same DCR pattern, Docs API `batchUpdate`)

## Plugins

| Plugin | Path |
|--------|------|
| Ruvos Google Chat | `plugins/ruvos-google-chat/` |
| Ruvos Google Docs | `plugins/ruvos-google-docs/` |
| Grant Getter | `plugins/grant-getter/` |

## Install (Ruvos)

1. Admin: Dashboard → Plugins → Team Marketplaces → **Import from Repo** → GitHub URL below.
2. Marketplace Access: All Members. Auto Refresh on.
3. Customize → install **Ruvos Google Chat** and/or **Ruvos Google Docs** → Connect (OAuth via Ruvos AS; no Google client secret in Cursor).

Google Docs edits the Doc in place (`documents.batchUpdate`), including body blocks, page breaks, in-Doc heading links, headers/footers, and inline images. The artifact is the Doc. A native table of contents is not a Docs API request: write headings with MCP, then use Doc UI Insert → Table of contents. A horizontal rule is not a Docs API request either: write the paragraphs with MCP, then use Doc UI Insert → Horizontal line. A bookmark is not a Docs API request: use Doc UI Insert → Bookmark. A heading jump is `anchor` on the heading plus `links[].heading`, which writes `updateTextStyle` `link.heading` from the read-only `headingId`. Scopes are `documents` and `drive.file` (plus openid and email). `drive.file` uploads an inline image; full `drive` and hosted image URLs are not used. Headers and footers stay on the `documents` scope. Confirm the Workspace BAA covers Docs before NFRHC or other PHI-adjacent text goes into a native Doc; soft-prove a non-PHI sample first. See [`plugins/ruvos-google-docs/README.md`](plugins/ruvos-google-docs/README.md).

## Deploy

- Google Chat MCP: [`services/google-chat-mcp/README.md`](services/google-chat-mcp/README.md)
- Google Docs MCP: [`services/google-docs-mcp/README.md`](services/google-docs-mcp/README.md) (reuse the Chat Google OAuth client; add Docs scopes and a redirect URI)

## Repo

https://github.com/ThisIsRuvos/ruvos-marketplace

## License

MIT
