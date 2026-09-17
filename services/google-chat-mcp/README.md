# Ruvos Google Chat MCP (middle layer)

Ruvos-owned **remote HTTP MCP** that lets Cursor Team Marketplace authenticate via **our OAuth Authorization Server** (DCR + PKCE) while proxying Google Chat API calls server-side.

```
Cursor ──DCR/OAuth──► ruvos-google-chat-mcp (FastMCP OAuthProxy)
                           │
                           ├──► Google OAuth (GOOGLE_CLIENT_ID/SECRET)
                           └──► chatmcp.googleapis.com (user Bearer, per request)
```

The Cursor plugin **does not** point at `chatmcp.googleapis.com` directly. Users never paste Google client secrets into Cursor.

## Tools (chat-min)

| Tool | Description |
|------|-------------|
| `search_conversations` | Find spaces/DMs by name or participants |
| `list_messages` | Read messages from a known conversation |
| `search_messages` | Search message content across spaces |
| `send_message` | Send a message to a conversation |

Interactive Chat app features (slash commands, cards, webhooks) are **not** exposed.

## AuthZ locks

| Control | Implementation |
|---------|----------------|
| User-scoped only | Every tool calls `get_access_token()`; no admin/act-as endpoints |
| Fail-closed | Missing/invalid token → 401; upstream errors propagate |
| No cross-user act-as | Token subject bound per request; no impersonation API |
| Redirect allowlist (exact) | `http://localhost:8787/callback`, `https://www.cursor.com/agents/mcp/oauth/callback` |
| State/nonce + PKCE | FastMCP OAuthProxy (dual PKCE, consent binding cookie) |
| Tokens encrypted at rest | Fernet-wrapped storage; per-user upstream token sets |
| No secrets in logs | Log redaction filter strips token-like substrings |
| Revoke on disconnect | `upstream_revocation_endpoint` → `oauth2.googleapis.com/revoke` |
| No shared broker token | OAuthProxy token factory; clients get FastMCP JWTs only |
| Chat-min scopes | `chat.spaces.readonly`, `chat.memberships.readonly`, `chat.messages.readonly`, `chat.messages.create` |

## OAuth scopes

```
openid
https://www.googleapis.com/auth/userinfo.email
https://www.googleapis.com/auth/chat.spaces.readonly
https://www.googleapis.com/auth/chat.memberships.readonly
https://www.googleapis.com/auth/chat.messages.readonly
https://www.googleapis.com/auth/chat.messages.create
```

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
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  --project=PROJECT_ID
```

### 2. Configure Google Chat app (interactive features OFF)

1. [Google Chat API Configuration](https://console.cloud.google.com/apis/api/chat.googleapis.com/hangouts-chat)
2. Create/configure the Chat app with a name and logo.
3. **Disable** interactive features (slash commands, link unfurling, @mentions handling).
4. Connection settings: leave as API-only (no webhook URL required for this MCP).

### 3. OAuth consent screen + client

1. [OAuth consent screen](https://console.cloud.google.com/apis/credentials/consent) — Internal (Ruvos Workspace) or External with test users.
2. Add the chat-min scopes listed above.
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

### 5. Build and deploy to Cloud Run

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
  --set-env-vars BASE_URL=https://google-chat-mcp.ruvos.com \
  --set-secrets \
    GOOGLE_CLIENT_ID=google-chat-mcp-client-id:latest,\
    GOOGLE_CLIENT_SECRET=google-chat-mcp-client-secret:latest,\
    JWT_SIGNING_KEY=google-chat-mcp-jwt-key:latest,\
    STORAGE_ENCRYPTION_KEY=google-chat-mcp-storage-key:latest
```

Replace `BASE_URL` with the Cloud Run URL or custom domain mapped to the service.

### 6. Custom domain (recommended)

Map `google-chat-mcp.ruvos.com` → Cloud Run service. Update:

- `BASE_URL` env var
- Google OAuth redirect URI
- `plugins/ruvos-google-chat/mcp.json` URL (if different from default)

### 7. Multi-instance (optional)

For >1 Cloud Run instance, set `REDIS_URL` to a shared Redis (Memorystore) so OAuth state is consistent across replicas.

### 8. Verify deployment

```bash
curl -s https://google-chat-mcp.ruvos.com/health
curl -s https://google-chat-mcp.ruvos.com/.well-known/oauth-authorization-server | jq .
```

### 9. Update Cursor Team Marketplace plugin

After deploy, confirm `plugins/ruvos-google-chat/mcp.json` points at `{BASE_URL}/mcp` and bump plugin version to `0.3.0`. Re-import marketplace in Cursor Dashboard.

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
| `REDIS_URL` | No | Shared storage for multi-instance |
| `USE_MEMORY_STORAGE` | No | `true` for local dev only |

## License

MIT — see repository root.
