"""FastMCP application entrypoint."""

from __future__ import annotations

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from ruvos_google_docs_mcp.auth import build_auth_provider, install_log_redaction
from ruvos_google_docs_mcp.config import GOOGLE_REVOKE_URL, Settings
from ruvos_google_docs_mcp.tools import register_tools


def create_app(settings: Settings | None = None) -> FastMCP:
    """Create the configured FastMCP server."""
    install_log_redaction()
    cfg = settings or Settings.from_env()

    auth = build_auth_provider(cfg)
    # Enable upstream token revocation when Cursor disconnects (POST /revoke).
    auth._upstream_revocation_endpoint = GOOGLE_REVOKE_URL

    mcp = FastMCP(
        name="Ruvos Google Docs",
        instructions=(
            "Create and edit Google Docs in place for the authenticated user via the "
            "Docs API (documents.batchUpdate). Use create_doc to mint a Doc, "
            "replace_body for headings (H1–H3), bullets, numbered lists, tables, "
            "page breaks (page_break block → insertPageBreak), "
            "optional text color and highlight (updateTextStyle RGB 0–1, including "
            "one highlighted phrase), and full body replace, set_header_footer for "
            "default vs first-page header "
            "and footer text (optional page-number slot), insert_image for a PNG, "
            "JPEG, or GIF uploaded with drive.file (not a hosted URL, not full drive), "
            "get_doc to read the body back (the outline omits headers and footers; "
            "a toc block appears only when the Doc UI already has a table of contents). "
            "The Google Docs API cannot insert a native TOC. "
            "{type: toc} and insert_toc fail closed. Write headings with MCP, then "
            "use Doc UI Insert → Table of contents. "
            "The Google Docs API cannot insert a horizontal rule. "
            "{type: horizontal_rule} fails closed. Write the paragraphs with MCP, "
            "then use Doc UI Insert → Horizontal line. "
            "The Google Docs API cannot insert a bookmark. {type: bookmark} fails "
            "closed. Use Doc UI Insert → Bookmark. Do not use createNamedRange as "
            "a bookmark. To jump to a heading, set anchor on the heading and "
            "links[{text, heading}] on the text. That writes updateTextStyle "
            "link.heading from the read-only headingId. "
            "Use batch_update_doc for a follow-up edit on the same documentId "
            "(for example replaceAllText). "
            "The deliverable is the Google Doc URL. Do not upload HTML, Word/.docx, "
            "or raw markdown as the final artifact. Do not use the featured Google "
            "Drive connector to create the file — it cannot style or replace the body. "
            "All operations are user-scoped."
        ),
        auth=auth,
    )

    register_tools(mcp)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "ruvos-google-docs-mcp"})

    return mcp
