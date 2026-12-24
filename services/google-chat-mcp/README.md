# Ruvos Google Chat MCP (middle layer)

Ruvos-owned **remote HTTP MCP** that lets Cursor Team Marketplace authenticate via **our OAuth Authorization Server** (DCR + PKCE) while proxying Google Chat API calls server-side.

```
Cursor ──DCR/OAuth──► ruvos-google-chat-mcp (FastMCP OAuthProxy)
                           │
                           ├──► Google OAuth (GOOGLE_CLIENT_ID/SECRET)
                           ├──► chatmcp.googleapis.com (user Bearer, per request)
                           ├──► people.googleapis.com (directory search)
                           ├──► chat.googleapis.com (DM create, memberships, read-state)
```

The Cursor plugin **does not** point at `chatmcp.googleapis.com` or People MCP directly. Users never paste Google client secrets into Cursor.

## Tools

### Chat-min (search/read via Chat MCP proxy)

| Tool | Description |
|------|-------------|
| `search_conversations` | Find spaces/group chats by display name (`space_name_query`) |
| `list_messages` | Read messages from a known conversation |
| `search_messages` | Search message content across spaces |

### Messaging (dual send + edit/delete, 2026-09-17)

| Tool | Path | Description |
|------|------|-------------|
| `send_message` | Chat REST | **Default** — send as the authenticated human (tell/DM/reply) |
| `app_send_message` | Chat MCP proxy | App Send — system notifications only (App · for You badge) |
| `edit_message` | Chat REST | Edit text of user-authored messages only (fail closed otherwise) |
| `delete_message` | Chat REST | Delete user-authored messages only (fail closed otherwise) |

### People + DM + read-state (2026-09-17)

| Tool | Description |
|------|-------------|
| `search_people` | Search Workspace directory by name, nickname, or email |
| `find_direct_message` | Find existing 1:1 DM (ambiguous query → candidates, never guesses) |
| `open_direct_message` | Find or create 1:1 DM via `spaces.setup` (user-scoped, one other human) |
| `list_memberships` | List members of a known space/conversation |
| `mark_as_read` | Mark conversations/threads read for the authenticated user |
| `mark_as_unread` | Mark conversations/threads unread for the authenticated user |

### Agent routing (tool descriptions)

- **Spaces** → `search_conversations(space_name_query=…)`
- **People / DMs** → `search_people` → `find_direct_message` or `open_direct_message` → `send_message`
- **Conversational tell/DM/reply** → `send_message` (appears as the human)
- **System/notification or explicit App Send** → `app_send_message` (App badge)
- **Edit/delete** → `edit_message` / `delete_message` only after `send_message` (user-authored `messageName`)
- **Never** pass bare names into `search_conversations.participants` (emails only)

Interactive Chat app features (slash commands, cards, webhooks) are **not** exposed.

## AuthZ locks

| Control | Implementation |
|---------|----------------|
| User-scoped only | Every tool calls `get_access_token()`; no admin/act-as endpoints |
| Fail-closed | Missing/invalid token → 401; upstream errors propagate |
| No cross-user act-as | Token subject bound per request; no impersonation API |
| Redirect allowlist (exact) | `http://localhost:8787/callback`, `https://www.cursor.com/agents/mcp/oauth/callback`, `https://claude.ai/api/mcp/auth_callback` |
| State/nonce + PKCE | FastMCP OAuthProxy (dual PKCE, consent binding cookie) |
| Tokens encrypted at rest | Fernet-wrapped storage; per-user upstream token sets |
| No secrets in logs | Log redaction filter strips token-like substrings |
| Revoke on disconnect | `upstream_revocation_endpoint` → `oauth2.googleapis.com/revoke` |
| No shared broker token | OAuthProxy token factory; clients get FastMCP JWTs only |
| One Connect only | Do not add a separate People MCP Connect in Cursor |
| `search_people` | `directory.readonly` only — no `contacts.readonly` fallback |
| `find_direct_message` | Resolve to one email; ambiguous → candidates, never guess; no create |
| `open_direct_message` | Find-first; create via REST `spaces.setup` with `chat.spaces.create` (not broad `chat.spaces`); exactly one other human |
| `list_memberships` | List members via Chat REST; `chat.memberships.readonly` |
| `mark_as_read` / `mark_as_unread` | Update read state via Chat REST; `chat.users.readstate` |
| `send_message` | User-authored send via Chat REST; `chat.messages.create` + `chat.messages` |
| `app_send_message` | App Send via Chat MCP proxy (unchanged chatmcp path) |
| `edit_message` / `delete_message` | User REST send only; fail closed before mutate via app-send registry + sender checks (`sub` ↔ numeric `users/{id}`, email aliases, reject `bots/` / non-`users/`); `chat.messages` |

## OAuth scopes

```
openid
https://www.googleapis.com/auth/userinfo.email
https://www.googleapis.com/auth/chat.spaces.readonly
https://www.googleapis.com/auth/chat.memberships.readonly
https://www.googleapis.com/auth/chat.messages.readonly
https://www.googleapis.com/auth/chat.messages.create
https://www.googleapis.com/auth/chat.messages
https://www.googleapis.com/auth/directory.readonly
https://www.googleapis.com/auth/chat.spaces.create
https://www.googleapis.com/auth/chat.users.readstate
```

**Re-consent required** after deploy when scopes expand (including `chat.messages` for edit/delete) — disconnect and reconnect Google Chat in Cursor.

## Local development

```bash
cd services/google-chat-mcp
cp .env.example .env   # fill in values
pip install .
export $(grep -v '^#' .env | xargs)
export USE_MEMORY_STORAGE=true
ruvos-google-chat-mcp
```

MCP endpoint: `http://localhost:8080/mcp`  
OAuth metadata: `http://localhost:8080/.well-known/oauth-authorization-server`

## GCP / Cloud Run deploy checklist

### 1. Enable APIs (Ruvos GCP project)

```bash
gcloud services enable \
  chat.googleapis.com \
  chatmcp.googleapis.com \
  people.googleapis.com \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  redis.googleapis.com \
  --project=PROJECT_ID
```

### 2. Configure Google Chat app (interactive features OFF)

1. [Google Chat API Configuration](https://console.cloud.google.com/apis/api/chat.googleapis.com/hangouts-chat)
2. Create/configure the Chat app with a name and logo.
3. **Disable** interactive features (slash commands, link unfurling, @mentions handling).
4. Connection settings: leave as API-only (no webhook URL required for this MCP).

### 3. OAuth consent screen + client

1. [OAuth consent screen](https://console.cloud.google.com/apis/credentials/consent) — Internal (Ruvos Workspace) or External with test users.
2. Add all scopes listed above (chat-min + `chat.messages` + directory + spaces.create + readstate).
3. Create **Web application** OAuth client:
   - **Authorized redirect URI:** `{BASE_URL}/auth/callback`
     - Example: `https://google-chat-mcp.ruvos.com/auth/callback`
   - Save `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

### 4. Generate signing keys

```bash
python3 -c "import secrets; print('JWT_SIGNING_KEY=' + secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print('STORAGE_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

Store in Secret Manager (do not commit).

**Keep `JWT_SIGNING_KEY` and `STORAGE_ENCRYPTION_KEY` stable across deploys.** Rotating either invalidates existing FastMCP JWTs issued to Cursor and encrypted upstream token blobs — users must disconnect and reconnect Google Chat.

### 5. Provision Redis (required for Cloud Run production)

Cloud Run **requires** shared Redis so OAuth state survives deploys and container restarts. Without `REDIS_URL`, FastMCP stores DCR registrations, PKCE/state nonces, and encrypted tokens on ephemeral container disk; a new revision or restart clears that state and Cursor shows **needsAuth**.

Use [Memorystore for Redis](https://cloud.google.com/memorystore/docs/redis) (or equivalent) reachable from the Cloud Run service (VPC connector / Direct VPC egress as appropriate for your project). With **SERVER_AUTHENTICATION** enabled, use a `rediss://` URL, e.g. `rediss://:AUTH@10.0.0.1:6378/0`.

**`REDIS_CA_CERT` is required** for `rediss://` URLs (Cloud Run / Memorystore). Set it to the Memorystore server CA PEM (from the instance details page or `gcloud redis instances describe`). Store it in Secret Manager and mount as an env var/secret on Cloud Run (e.g. secret `google-chat-mcp-redis-ca`). The service writes it once to `/tmp/memorystore-server-ca.pem` and passes it to `RedisStore` via `ssl_ca_certs` for full TLS verification. Without `REDIS_CA_CERT`, startup fails closed — there is no certificate-verify-off path in production. For local/non-prod only, `ALLOW_REDIS_INSECURE_TLS=1` may be set (do not use on Cloud Run).

This applies even with `max-instances=1` — instance replacement is normal on deploy.

### 6. Build and deploy to Cloud Run

```bash
PROJECT_ID=your-project
REGION=us-central1
SERVICE=google-chat-mcp
IMAGE=gcr.io/$PROJECT_ID/$SERVICE

gcloud builds submit --tag $IMAGE services/google-chat-mcp

gcloud run deploy $SERVICE \
  --image $IMAGE \
  --region $REGION \
  --platform managed \
  --allow-unauthenticated \
  --port 8080 \
  --set-env-vars BASE_URL=https://google-chat-mcp.ruvos.com,REDIS_URL=rediss://:AUTH@10.0.0.1:6378/0 \
  --set-secrets \
    GOOGLE_CLIENT_ID=google-chat-mcp-client-id:latest,\
    GOOGLE_CLIENT_SECRET=google-chat-mcp-client-secret:latest,\
    JWT_SIGNING_KEY=google-chat-mcp-jwt-key:latest,\
    STORAGE_ENCRYPTION_KEY=google-chat-mcp-storage-key:latest,\
    REDIS_CA_CERT=google-chat-mcp-redis-ca:latest
```

Replace `BASE_URL` with the Cloud Run URL or custom domain mapped to the service. Replace `REDIS_URL` with your Memorystore connection string (`rediss://:AUTH@host:6378/0` for SERVER_AUTHENTICATION). You may also supply `REDIS_URL` via Secret Manager: add `REDIS_URL=<your-secret>:latest` to `--set-secrets` instead of setting it in `--set-env-vars`.

### 7. Custom domain (recommended)

Map `google-chat-mcp.ruvos.com` → Cloud Run service. Update:

- `BASE_URL` env var
- Google OAuth redirect URI
- `plugins/ruvos-google-chat/mcp.json` URL (if different from default)

### 8. Verify deployment

```bash
curl -s https://google-chat-mcp.ruvos.com/health
curl -s https://google-chat-mcp.ruvos.com/.well-known/oauth-authorization-server | jq .
```

### 9. Update Cursor Team Marketplace plugin

After deploy, confirm `plugins/ruvos-google-chat/mcp.json` points at `{BASE_URL}/mcp` and bump plugin version. Re-import marketplace in Cursor Dashboard.

## Prove checklist (post deploy + re-consent)

1. `search_people` — query `"Ella"` and `edewet@ruvos.com`
2. `find_direct_message` — returns `conversationId` or explicit no-existing-DM
3. `open_direct_message` — opens/creates DM when none exists
4. `list_memberships` — on a known space
5. `mark_as_read` / `mark_as_unread` — once each
6. `send_message` — appears as the human in Chat UI (not App · for You)
7. `app_send_message` — still shows App · for You badge
8. `edit_message` / `delete_message` — on a user `send_message` result succeed; on an `app_send_message` result fail with app/bot error (no PATCH/DELETE)
9. Existing `search_conversations` / `list_messages` still green

## `open_direct_message` failure modes

| Condition | Behavior |
|-----------|----------|
| Ambiguous directory query | Returns `candidates`; does not create |
| User blocked by recipient (or vice versa) | Explicit Chat REST error; no retry-as-other-user |
| External / non-Workspace user | Explicit error from Chat API |
| Missing `chat.spaces.create` scope | Fail-closed 403 with re-consent message |
| DM already exists | Returns existing `conversationId` (`created: false`) |

## Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GOOGLE_CLIENT_ID` | Yes | Ruvos Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Yes | Ruvos Google OAuth client secret |
| `BASE_URL` | Yes | Public HTTPS URL (no trailing slash) |
| `JWT_SIGNING_KEY` | Yes | Signs FastMCP JWTs issued to Cursor |
| `STORAGE_ENCRYPTION_KEY` | Yes | Fernet key for encrypted token storage |
| `PORT` | No | HTTP port (Cloud Run sets automatically) |
| `HOST` | No | Bind address (default `0.0.0.0`) |
| `REDIS_URL` | **Yes (Cloud Run)** | Shared Redis (Memorystore) — `rediss://:AUTH@host:6378/0` with SERVER_AUTHENTICATION; service image includes `py-key-value-aio[redis]` |
| `REDIS_CA_CERT` | **Yes (Memorystore TLS)** | Memorystore server CA PEM for TLS verification (Secret Manager → Cloud Run env/secret); required for `rediss://` |
| `ALLOW_REDIS_INSECURE_TLS` | No | `1` for local/non-prod only — skips TLS cert verification on `rediss://` when CA is unset (never set on Cloud Run) |
| `USE_MEMORY_STORAGE` | No | `true` for local dev only (do not set on Cloud Run) |

## License

MIT — see repository root.
