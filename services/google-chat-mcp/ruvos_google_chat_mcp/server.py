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
            "Search Google Chat spaces, resolve people via Workspace directory, open "
            "direct messages, read messages, and send messages on behalf of the "
            "authenticated user. For spaces use search_conversations(space_name_query=…); "
            "for people use search_people then find_direct_message or open_direct_message. "
            "Never pass bare names into search_conversations.participants (emails only). "
            "Routing: conversational tell/DM/reply → send_message (appears as the human); "
            "system/notification or explicit App Send → app_send_message (App badge); "
            "edit_message/delete_message only on user-authored messages from send_message. "
            "All operations are user-scoped."
        ),
        auth=auth,
    )

    register_tools(mcp)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "ruvos-google-chat-mcp"})

    return mcp
