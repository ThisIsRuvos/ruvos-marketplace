"""FastMCP application entrypoint."""

from __future__ import annotations

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from ruvos_google_chat_mcp.auth import build_auth_provider, install_log_redaction
from ruvos_google_chat_mcp.config import GOOGLE_REVOKE_URL, Settings
from ruvos_google_chat_mcp.tools import register_tools


def create_app(settings: Settings | None = None) -> FastMCP:
    """Create the configured FastMCP server."""
    install_log_redaction()
    cfg = settings or Settings.from_env()

    auth = build_auth_provider(cfg)
    # Enable upstream token revocation when Cursor disconnects (POST /revoke).
    auth._upstream_revocation_endpoint = GOOGLE_REVOKE_URL

    mcp = FastMCP(
        name="Ruvos Google Chat",
        instructions=(
            "Search Google Chat spaces, read messages, and send messages on behalf "
            "of the authenticated user. All operations are user-scoped."
        ),
        auth=auth,
    )

    register_tools(mcp)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "ruvos-google-chat-mcp"})

    return mcp
