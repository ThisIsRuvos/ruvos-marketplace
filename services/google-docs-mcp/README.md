# Ruvos Google Docs MCP (middle layer)

Ruvos-owned **remote HTTP MCP** so Cursor can create and edit Google Docs **in place** through our OAuth Authorization Server (DCR + PKCE). The server calls the Docs API (`documents.create`, `documents.get`, `documents.batchUpdate`) with the signed-in user's token.

```
Cursor ──DCR/OAuth──► ruvos-google-docs-mcp (FastMCP OAuthProxy)
                           │
                           ├──► Google OAuth (existing Ruvos client)
                           └──► docs.googleapis.com (user Bearer, per request)
```

The Cursor plugin does **not** point at a featured Google Drive MCP. Users never paste a Google client secret into Cursor. This server does not upload HTML, Word/`.docx`, or markdown. Inline images are PNG, JPEG, or GIF bytes uploaded with `drive.file`, then inserted with `insertInlineImage`. Callers do not pass a hosted image URL.

## Why this is a sibling of Google Chat

`services/google-chat-mcp` is the Ruvos OAuth middle layer (GoogleProvider, DCR, exact-match Cursor redirects, encrypted tokens, revoke-on-disconnect, Memorystore TLS). Docs reuses that pattern.

Docs scopes are **not** added to the Chat Connect consent. `https://www.googleapis.com/auth/documents` is all-docs write; Chat users should not be asked for it. Ops reuse the **same Google OAuth client** (add scopes + one redirect URI). Do not create a second Google client.

## Tools

| Tool | Docs API | Description |
|------|----------|-------------|
| `create_doc` | `documents.create`, then `batchUpdate` if `blocks` is set | Create a Doc; return `documentId` + URL |
| `get_doc` | `documents.get` | Title, URL, plain text, body outline, `headingId` when Docs assigned one. Headers and footers are omitted |
| `replace_body` | `documents.batchUpdate` | Replace or append headings (H1–H3), paragraphs, bullets, numbered lists, tables, page breaks (`insertPageBreak`), optional text color and highlight, and in-Doc heading links (`updateTextStyle` `link.heading`). `{type: toc}`, `{type: horizontal_rule}`, and `{type: bookmark}` fail closed |
| `insert_toc` | none | Fails closed. The Docs API cannot insert a native table of contents |
| `set_header_footer` | `documents.batchUpdate` | Default vs first-page header/footer text, optional page-number slot |
| `batch_update_doc` | `documents.batchUpdate` | Raw allowed requests on the same `documentId` (follow-up edit) |
| `insert_image` | Drive `files.create` (`drive.file`) then `insertInlineImage` | PNG, JPEG, or GIF bytes into the Doc. Optional index and point size |

Tables are inserted in their own `batchUpdate`, then cell text is written from a fresh `documents.get`. The Docs API shifts cell indexes if you write them in the same batch as `insertTable`.

`get_doc` requests `body` and `lists` only. `outlineScope` is `body`. Header and footer segments are not part of the outline or the plain text. A table of contents already in the body (added with Doc UI Insert → Table of contents) is an outline block `{type: "toc", entries: [...]}`. That read does not create the TOC. Confirm those entries in the Doc UI.

`set_header_footer` writes `header` / `footer` objects: `default` (every page, or pages after the first), `first_page` (turns on `useFirstPageHeaderFooter`), and `page_number`. `page_number: true` right-aligns the default segment with `updateParagraphStyle`. A live page-number field (`AutoText` `PAGE_NUMBER`) is kept when it is already in the segment. `documents.batchUpdate` has no request that inserts one, so a new segment reports `pageNumber.liveField: false`. Add the number in the Doc UI (Insert → Page numbers) on that segment. Headers and footers use the `documents` scope only.

`batch_update_doc` allowlists edit request keys (`insertText`, `updateTextStyle`, `replaceAllText`, `updateParagraphStyle`, `insertTable`, `insertPageBreak`, `createHeader`, `createFooter`, `insertInlineImage`, …). `updateTextStyle` was already allowlisted. `insertPageBreak` was already on that list; a `page_break` block now compiles to it. `insertTableOfContents` and `insertHorizontalRule` are rejected: the Docs API returns HTTP 400 for those unknown names. `createBookmark`, `insertBookmark`, and `createNamedRange` are rejected too. A named range is not a heading bookmark. `insertText` and `updateParagraphStyle` may target a header or footer `segmentId`. Other keys are rejected.

### Page break

`{"type": "page_break"}` on `create_doc` or `replace_body` becomes one `insertPageBreak` at the block boundary. Aliases are `pagebreak`, `page-break`, and `insert_page_break`. The block does not take text, items, or color. Put the words in the blocks before and after it.

The Docs API inserts a page break followed by a newline, so the break occupies two UTF-16 units. The compiler inserts the surrounding text first, then the break, and shifts later style ranges by those two units per break. A later table in the same call starts after that. No new OAuth scope. No Apps Script. No re-consent.

`get_doc` reports a page break already in the body as `{"type": "page_break"}`. Confirm the new page in the Doc UI. Soft-prove steps are in the plugin README: non-PHI text before the break and non-PHI text after it.

### Text color

`create_doc` and `replace_body` take optional color on a heading, paragraph, list item, or table cell:

- `color` — foreground. `#RGB`, `#RRGGBB`, or RGB floats from 0 to 1 (`{"red": 0.07058823529411765, "green": 0.1607843137254902, "blue": 0.28627450980392155}` is `#122949`, or `[red, green, blue]`).
- `backgroundColor` — character highlight. `highlight` is the same field. Pass one of them, not both. This is not paragraph shading.
- `spans` — `[{"text": "this phrase", "backgroundColor": "#FFF3B0"}]` on a heading, paragraph, or list item. The first match is styled. Table cells do not take spans; set `backgroundColor` on the cell.

Docs `rgbColor` channels are floats from 0 to 1, not 0–255. A `#RRGGBB` value is converted (`channel / 255`). Named colors are not a palette. The compiler writes `updateTextStyle` after the paragraph style. Range indexes are UTF-16 code units and `endIndex` is exclusive. The trailing newline is left unstyled. Callers of `create_doc` and `replace_body` do not hand-write those indexes. The builder is `update_text_style_request` in `ruvos_google_docs_mcp/text_style.py`.

`get_doc` returns the words, not the colors. Confirm color in the Doc UI. A raw `batch_update_doc` `updateTextStyle` still works when you already know a UTF-16 range: `foregroundColor.color.rgbColor` and `fields` of `foregroundColor` and/or `backgroundColor`.

OAuth scopes are unchanged. Text color uses `documents` only.

### Table of contents

The Google Docs API cannot insert a native TOC. `documents.batchUpdate` rejects `insertTableOfContents` with HTTP 400 (`Unknown name "insertTableOfContents"`). That field is not in `ALLOWED_BATCH_REQUESTS`.

`{"type": "toc"}` (and `table_of_contents`) fails in `validate_blocks` before `documents.get` or `batchUpdate`. `insert_toc` raises the same error and does not call the Docs API. `batch_update_doc` rejects a raw `insertTableOfContents` request with the same message: use Doc UI **Insert → Table of contents** after headings are written via MCP.

There is no synthetic TOC and no Apps Script. No new OAuth scope. No Drive call. No re-consent.

`get_doc` can list entries when a TOC element is already in the body. MCP did not put it there. Soft-prove steps are in the plugin README: headings via MCP, TOC via the Doc UI.

### Horizontal rule

The Google Docs API cannot insert a horizontal rule. The published `documents.batchUpdate` Request schema (discovery `docs.googleapis.com/$discovery/rest?version=v1`) includes `insertPageBreak` and `insertSectionBreak` and does not include `insertHorizontalRule`. `HorizontalRule` is a `ParagraphElement` that `documents.get` can return after the Doc UI inserts a line. Sending the unknown name is HTTP 400, the same class of failure as `insertTableOfContents`. `insertHorizontalRule` is not in `ALLOWED_BATCH_REQUESTS`.

`{"type": "horizontal_rule"}` (aliases `hr`, `horizontal-rule`, `insert_horizontal_rule`) fails in `validate_blocks` before `documents.get` or `batchUpdate`. `batch_update_doc` rejects a raw `insertHorizontalRule` request with the same message: use Doc UI **Insert → Horizontal line** after the surrounding paragraphs are written via MCP.

There is no line of underscores, no table-border substitute, and no Apps Script. No new OAuth scope. No Drive call. No re-consent. `page_break` still compiles to `insertPageBreak`. The TOC path stays fail-closed.

`get_doc` reports `{type: "horizontal_rule"}` when a horizontal-line element is already in the body. MCP did not put it there. An API-inserted rule cannot be soft-proved. The plugin README says to write the paragraphs with MCP and add the line in the Doc UI.

### Heading links and bookmarks

The Google Docs API cannot insert a bookmark. The published `documents.batchUpdate` Request schema (discovery `docs.googleapis.com/$discovery/rest?version=v1`) includes `createNamedRange` and does not include `createBookmark` or `insertBookmark`. `ParagraphStyle.headingId` is read-only. `createNamedRange` is not a bookmark and is not a jump target. `createBookmark`, `insertBookmark`, and `createNamedRange` are not accepted batch keys.

`{"type": "bookmark"}` (aliases `insert_bookmark`, `heading_bookmark`, `named_range`, `create_named_range`) fails in `validate_blocks` before `documents.get` or `batchUpdate`. `batch_update_doc` rejects those request names with the same message: use Doc UI **Insert → Bookmark**.

There is no named range standing in for a bookmark, and no Apps Script. No new OAuth scope. No Drive call. No re-consent. `page_break` still compiles to `insertPageBreak`. The TOC path and the horizontal-rule path stay fail-closed.

An in-Doc heading jump is supported on the same `updateTextStyle` key. Set `anchor` on a heading and `links: [{text, heading}]` on a heading, paragraph, or list item in that `blocks` list. `anchor` is a caller name, not a bookmark id. After the body write, `documents.get` reads `paragraphStyle.headingId` and a follow-up `updateTextStyle` sets `textStyle.link.heading.id` with `fields` of `link`. If Docs does not return a heading id, the call fails and does not invent one.

`links[].headingId` is for a heading already in the Doc (the id from `get_doc`). That request is part of the text batch. `get_doc` returns `headingId` on headings and `headingLinks: [{text, headingId}]` when a text run already links to one. Confirm the click in the Doc UI. Soft-prove steps are in the plugin README: non-PHI H1 and H2, and a phrase that jumps to the H2.

`insert_image` does not take a hosted URL. It uploads the bytes with Drive multipart (`uploadType=multipart`, 5 MiB cap), shares that staging file as anyone-with-the-link for the Docs fetch, calls `insertInlineImage`, then deletes the staging file in a `finally` path even when the insert fails. The Docs API fetches the image URI without the user token and will not accept raw bytes, so the short-lived link is required. That URL is redacted from logs. Full `drive` is not used. If Workspace policy blocks anyone-with-the-link, the insert fails closed and the staging file is still deleted when Drive allows it. Non-PHI images only until the Workspace BAA covers Docs. NFRHC and other PHI-adjacent images use the same BAA gate as Doc text.

### Out of scope / soft later

These are not first-class blocks or helpers:

| Item | Status |
|------|--------|
| Live AutoText page number | Still the documented limit on `set_header_footer`. `page_number: true` right-aligns the segment. The Docs API cannot insert a new `PAGE_NUMBER` field. |
| Creating a bookmark | Fail closed. Use Doc UI Insert → Bookmark. Heading jumps are the section above. |

File a separate issue if one of those should become a helper.

## AuthZ locks

| Control | Implementation |
|---------|----------------|
| User-scoped only | Every tool calls `get_access_token()`; no admin/act-as |
| Fail-closed | Missing token → error; upstream errors propagate; unknown batch keys rejected |
| Redirect allowlist (exact) | `http://localhost:8787/callback`, `https://www.cursor.com/agents/mcp/oauth/callback`, `https://claude.ai/api/mcp/auth_callback` |
| State/nonce + PKCE | FastMCP OAuthProxy |
| Tokens encrypted at rest | Fernet-wrapped storage |
| No secrets in logs | Log redaction filter |
| Revoke on disconnect | `upstream_revocation_endpoint` → `oauth2.googleapis.com/revoke` |
| No shared broker token | Clients receive FastMCP JWTs only |
| No file handoff | In-place `batchUpdate` only. No HTML, Word, or markdown upload. Images are bytes in, Doc copy stored, staging Drive file deleted |
| Token vault | Encrypted server-side token store. Never paste tokens into Chat, issues, or logs |
| Workspace user | Connect as a Frans Workspace user for EA tooling. Docs belong in that Workspace, not personal Gmail |

## OAuth scopes

```
openid
https://www.googleapis.com/auth/userinfo.email
https://www.googleapis.com/auth/documents
https://www.googleapis.com/auth/drive.file
```

`documents` is the create/edit scope for `documents.create`, `documents.get`, and `documents.batchUpdate`. `drive.file` uploads an image this app creates so `insertInlineImage` can run. Edits stay on that Doc. This server does not export the Doc and does not re-upload HTML, Word, or markdown.

Not requested:

| Scope | Why it is absent |
|-------|------------------|
| `https://www.googleapis.com/auth/drive` | Broader than files this app creates. Image upload uses `drive.file` only. |
| Gmail scopes | Not used. The shared OAuth client does not gain them from this Connect. |
| Calendar scopes | Not used. Same rule. |

Chat scopes stay on the Chat Connect flow. They are not part of this authorization request.

**Re-consent** after `drive.file` is added on the Google consent screen: disconnect and reconnect **Ruvos Google Docs** in Cursor, then approve the new screen. Existing tokens do not gain the scope. Chat Connect is unchanged. Steps: [`plugins/ruvos-google-docs/README.md`](../../plugins/ruvos-google-docs/README.md).

## Workspace BAA

Docs and Drive are Workspace-covered only if Ruvos has an active Google Workspace BAA **and** the Doc lives in that Workspace (not personal Gmail). Confirm the BAA covers Docs before NFRHC or any PHI-adjacent assessment, including a PHI-adjacent image, is written into a native Doc. Images use that same gate as Doc text. If the BAA is absent or unclear, keep those assessments and images in the GitLab wiki or in non-PHI Drive folders until James or Frans confirms.

Soft-prove a **non-PHI sample Doc** and a **non-PHI PNG** first. NFRHC text and images wait on the BAA confirmation. Steps: [`plugins/ruvos-google-docs/README.md`](../../plugins/ruvos-google-docs/README.md).

## Local development

```bash
cd services/google-docs-mcp
cp .env.example .env   # fill in values; reuse the Chat Google client id/secret
pip install -e ".[dev]"
export $(grep -v '^#' .env | xargs)
export USE_MEMORY_STORAGE=true
ruvos-google-docs-mcp
```

MCP endpoint: `http://localhost:8080/mcp`  
OAuth metadata: `http://localhost:8080/.well-known/oauth-authorization-server`

```bash
pytest
```

## GCP / Cloud Run deploy checklist

### 1. Enable the Docs API (same Ruvos GCP project as Chat)

```bash
gcloud services enable \
  docs.googleapis.com \
  drive.googleapis.com \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  --project=PROJECT_ID
```

`insert_image` uploads through Drive with `drive.file`. It does not use full `drive`.

### 2. Extend the existing OAuth client (do not create a new one)

1. Open the OAuth client already used by `google-chat-mcp`.
2. Add authorized redirect URI: `https://google-docs-mcp.ruvos.com/auth/callback`
3. On the OAuth consent screen, add `https://www.googleapis.com/auth/documents` and `https://www.googleapis.com/auth/drive.file`. Do not add Gmail, Calendar, or full `drive`.
4. Keep using that client's `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` (Secret Manager). Do not commit them. Do not put them in the Cursor plugin or in Chat. User tokens stay in this service's encrypted store.

### 3. Generate signing keys for this service only

```bash
python3 -c "import secrets; print('JWT_SIGNING_KEY=' + secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print('STORAGE_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

Store in Secret Manager. Do **not** reuse Chat's `JWT_SIGNING_KEY` or `STORAGE_ENCRYPTION_KEY` (those keys are Chat's token store). Keep this service's keys stable across deploys.

### 4. Redis

Use the same Memorystore instance as Chat with a **different DB index** (for example `/1` instead of Chat's `/0`) so DCR registrations do not collide. `REDIS_CA_CERT` is required for `rediss://` (same fail-closed TLS behavior as Chat). `ALLOW_REDIS_INSECURE_TLS=1` is local/non-prod only.

### 5. Build and deploy

```bash
PROJECT_ID=your-project
REGION=us-central1
SERVICE=google-docs-mcp
IMAGE=gcr.io/$PROJECT_ID/$SERVICE

gcloud builds submit --tag $IMAGE services/google-docs-mcp

gcloud run deploy $SERVICE \
  --image $IMAGE \
  --region $REGION \
  --platform managed \
  --allow-unauthenticated \
  --port 8080 \
  --set-env-vars BASE_URL=https://google-docs-mcp.ruvos.com,REDIS_URL=rediss://:AUTH@10.0.0.1:6378/1 \
  --set-secrets \
    GOOGLE_CLIENT_ID=google-chat-mcp-client-id:latest,\
    GOOGLE_CLIENT_SECRET=google-chat-mcp-client-secret:latest,\
    JWT_SIGNING_KEY=google-docs-mcp-jwt-key:latest,\
    STORAGE_ENCRYPTION_KEY=google-docs-mcp-storage-key:latest,\
    REDIS_CA_CERT=google-chat-mcp-redis-ca:latest
```

`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in that example point at the **existing Chat** secrets. JWT and storage keys are new secrets for this service.

### 6. Custom domain

Map `google-docs-mcp.ruvos.com` → this Cloud Run service. That host is what `plugins/ruvos-google-docs/mcp.json` calls.

### 7. Verify

```bash
curl -s https://google-docs-mcp.ruvos.com/health
curl -s https://google-docs-mcp.ruvos.com/.well-known/oauth-authorization-server | jq .
```

Install **Ruvos Google Docs** from the Team Marketplace and Connect as a Frans Workspace user. After `drive.file` ships, users must disconnect and reconnect so the token includes that scope. Soft-prove a non-PHI sample Doc first, including a local non-PHI PNG via `insert_image`, a page break via a `page_break` block (content before and after; the UI shows a new page), headings via MCP followed by Doc UI Insert → Table of contents, and an H1/H2 with `anchor` plus a `links` phrase that jumps to the H2 in the Doc UI. `{type: toc}` and `insert_toc` fail closed. A horizontal rule is the same kind of limit: write the paragraphs with MCP, then Doc UI Insert → Horizontal line. `{type: horizontal_rule}` fails closed and does not draw a substitute line. A bookmark is the same kind of limit: `{type: bookmark}` fails closed. Use Doc UI Insert → Bookmark. Do not send `createNamedRange` as a substitute. NFRHC text and PHI-adjacent images wait on the same BAA confirmation in the plugin README. Annie confirms the follow-up edit, the visible PNG, the page break, the TOC headings, and the heading-link click in the Doc UI. The prove-out artifact is that Doc.

Redeploy this Cloud Run service after merge so heading links and the fail-closed bookmark path are on the running server. Heading links do not change OAuth scopes and do not need a reconnect. `page_break` stays `insertPageBreak`. Sync the GitHub marketplace copy when the plugin README, tools, or scopes change. The redeploy and the marketplace sync are Eng follow-ups. Do not deploy from the merge request.

### Image limits

| Limit | Value |
|-------|--------|
| Formats | PNG, JPEG, GIF |
| Max decoded size | 5 MiB (Drive multipart upload) |
| Max pixels | 25,000,000 |
| Optional size | `width_pt` and `height_pt`, each at most 2000 points |
| Input | `image_base64` or MCP-host `image_path`. Not a hosted URL |

## Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GOOGLE_CLIENT_ID` | Yes | Existing Ruvos Google OAuth client id |
| `GOOGLE_CLIENT_SECRET` | Yes | Existing Ruvos Google OAuth client secret |
| `BASE_URL` | Yes | Public HTTPS URL (no trailing slash) |
| `JWT_SIGNING_KEY` | Yes | Signs FastMCP JWTs for this service |
| `STORAGE_ENCRYPTION_KEY` | Yes | Fernet key for encrypted token storage |
| `PORT` | No | HTTP port (Cloud Run sets it) |
| `HOST` | No | Bind address (default `0.0.0.0`) |
| `REDIS_URL` | **Yes (Cloud Run)** | Redis URL; use a different DB index than Chat |
| `REDIS_CA_CERT` | **Yes (`rediss://`)** | Memorystore server CA PEM |
| `ALLOW_REDIS_INSECURE_TLS` | No | `1` for local/non-prod only |
| `USE_MEMORY_STORAGE` | No | `true` for local dev only |

## License

MIT — see repository root.
