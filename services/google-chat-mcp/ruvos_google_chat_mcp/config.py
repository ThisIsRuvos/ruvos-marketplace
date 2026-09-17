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

# Cursor MCP OAuth redirect URIs — exact-match allowlist only.
CURSOR_REDIRECT_URIS: tuple[str, ...] = (
    "http://localhost:8787/callback",
    "https://www.cursor.com/agents/mcp/oauth/callback",
)

CHATMCP_URL = "https://chatmcp.googleapis.com/mcp/v1"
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
