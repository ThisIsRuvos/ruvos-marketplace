"""Environment-driven configuration (no secrets in repo)."""

from __future__ import annotations

import os
from dataclasses import dataclass

# Chat-min scopes: read/search spaces & messages, send messages only.
CHAT_MIN_SCOPES: tuple[str, ...] = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/chat.messages.readonly",
    "https://www.googleapis.com/auth/chat.messages.create",
)

# People + DM create + read-state scopes (additive to chat-min).
DIRECTORY_READONLY_SCOPE = "https://www.googleapis.com/auth/directory.readonly"
CHAT_MEMBERSHIPS_READONLY_SCOPE = (
    "https://www.googleapis.com/auth/chat.memberships.readonly"
)
CHAT_SPACES_CREATE_SCOPE = "https://www.googleapis.com/auth/chat.spaces.create"
CHAT_USERS_READSTATE_SCOPE = "https://www.googleapis.com/auth/chat.users.readstate"
CHAT_MESSAGES_SCOPE = "https://www.googleapis.com/auth/chat.messages"
CHAT_MESSAGES_CREATE_SCOPE = "https://www.googleapis.com/auth/chat.messages.create"

# Full OAuth scope set for Connect (Arch AuthZ 2026-09-17 + dual-send 2026-09-17).
OAUTH_SCOPES: tuple[str, ...] = CHAT_MIN_SCOPES + (
    DIRECTORY_READONLY_SCOPE,
    CHAT_SPACES_CREATE_SCOPE,
    CHAT_USERS_READSTATE_SCOPE,
    CHAT_MESSAGES_SCOPE,
)

# Exact-match allowlist for Cursor and hosted Claude MCP OAuth callbacks (no wildcards).
CURSOR_REDIRECT_URIS: tuple[str, ...] = (
    "http://localhost:8787/callback",
    "https://www.cursor.com/agents/mcp/oauth/callback",
    "https://claude.ai/api/mcp/auth_callback",
)

CHATMCP_URL = "https://chatmcp.googleapis.com/mcp/v1"
PEOPLE_API_URL = "https://people.googleapis.com/v1"
CHAT_API_URL = "https://chat.googleapis.com/v1"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


@dataclass(frozen=True, slots=True)
class Settings:
    google_client_id: str
    google_client_secret: str
    base_url: str
    jwt_signing_key: str
    storage_encryption_key: str
    port: int
    host: str
    log_level: str

    @classmethod
    def from_env(cls) -> Settings:
        missing = [
            name
            for name, value in {
                "GOOGLE_CLIENT_ID": os.environ.get("GOOGLE_CLIENT_ID"),
                "GOOGLE_CLIENT_SECRET": os.environ.get("GOOGLE_CLIENT_SECRET"),
                "BASE_URL": os.environ.get("BASE_URL"),
                "JWT_SIGNING_KEY": os.environ.get("JWT_SIGNING_KEY"),
                "STORAGE_ENCRYPTION_KEY": os.environ.get("STORAGE_ENCRYPTION_KEY"),
            }.items()
            if not value
        ]
        if missing:
            raise RuntimeError(
                f"Missing required environment variables: {', '.join(missing)}"
            )

        return cls(
            google_client_id=os.environ["GOOGLE_CLIENT_ID"],
            google_client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
            base_url=os.environ["BASE_URL"].rstrip("/"),
            jwt_signing_key=os.environ["JWT_SIGNING_KEY"],
            storage_encryption_key=os.environ["STORAGE_ENCRYPTION_KEY"],
            port=int(os.environ.get("PORT", "8080")),
            host=os.environ.get("HOST", "0.0.0.0"),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        )
