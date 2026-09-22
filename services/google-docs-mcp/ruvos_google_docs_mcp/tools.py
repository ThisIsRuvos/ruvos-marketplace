"""User-scoped Google Docs MCP tools (fail-closed, in-place Docs API only)."""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token

from ruvos_google_docs_mcp.blocks import NATIVE_TOC_ERROR, BlockError, document_url
from ruvos_google_docs_mcp.config import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_PIXELS,
    MAX_TITLE_CHARS,
)
from ruvos_google_docs_mcp.docs_client import (
    IN_PLACE_NOTE,
    DocsApiError,
    apply_header_footer,
    apply_structured_body,
    batch_update_document,
    create_document,
    insert_inline_image,
    insert_table_of_contents,
    normalize_document_id,
    read_document_summary,
    validate_batch_requests,
)

_HANDOFF_BAN = (
    "The deliverable is a Google Doc edited in place via the Docs API "
    "(documents.batchUpdate). Do not upload or hand off HTML, Word/.docx, "
    "or raw markdown as the final artifact."
)

CREATE_DOC_DESCRIPTION = (
    "Create a blank Google Doc owned by the authenticated user and return its "
    "documentId and docs.google.com URL. Optionally write the initial body in the "
    "same call by passing structured blocks (heading H1–H3, paragraph, bullets, "
    "numbered, table, page_break). page_break compiles to insertPageBreak "
    "(the page break and the newline Docs inserts after it). "
    "A toc block is rejected: the Google Docs API cannot "
    "insert a native TOC. Write the headings, then use Doc UI "
    "Insert → Table of contents. "
    "A horizontal_rule block is rejected: the Google Docs API cannot insert a "
    "horizontal rule. Write the paragraphs, then use Doc UI "
    "Insert → Horizontal line. "
    "A bookmark block is rejected: the Google Docs API cannot insert a bookmark. "
    "Use Doc UI Insert → Bookmark. createNamedRange is not a bookmark. "
    "An in-Doc heading jump is anchor on the heading plus "
    "links: [{text, heading}] on a heading, paragraph, or list item. "
    "The compiler reads the read-only headingId and writes updateTextStyle "
    "link.heading. "
    "Optional color (foreground) and backgroundColor or highlight "
    "(character highlight) on a heading, paragraph, list item, or table cell, plus "
    "spans: [{text, backgroundColor}] to highlight one phrase. Colors are #RRGGBB "
    "or RGB floats from 0 to 1. The compiler emits updateTextStyle; Docs indexes "
    "are UTF-16 code units. Callers do not hand-write those indexes. "
    + _HANDOFF_BAN
)

GET_DOC_DESCRIPTION = (
    "Read a Google Doc by documentId or docs.google.com URL. Returns the title, "
    "URL, plain text, and an outline of headings, paragraphs, lists, tables, and "
    "page breaks. "
    "If a table of contents was added in the Doc UI, the outline includes "
    "{type: toc, entries: [...]} from that element. This tool does not insert one. "
    "If a horizontal line was added in the Doc UI, the outline includes "
    "{type: horizontal_rule}. This tool does not insert one. "
    "A heading includes headingId when Docs assigned one. Text that links to a "
    "heading includes headingLinks: [{text, headingId}]. This tool does not "
    "create bookmarks. "
    "The outline is the document body only. Headers and footers "
    "are omitted. "
    "Plain text does not include text color; confirm color in the Doc UI. "
    "Use this before a follow-up edit on the same documentId. "
    + _HANDOFF_BAN
)

REPLACE_BODY_DESCRIPTION = (
    "Replace or append a Google Doc body in place. blocks is a list of "
    "{type: heading, level: 1|2|3, text, color?, backgroundColor?, spans?}, "
    "{type: paragraph, text, color?, backgroundColor?, spans?}, "
    "{type: bullets|numbered, items: [text or {text, color?, backgroundColor?, spans?}]}, "
    "{type: table, header: true, rows: [[cell or {text, color?, backgroundColor?}, ...], ...]}. "
    "{type: page_break} compiles to insertPageBreak between the surrounding blocks "
    "(aliases pagebreak, page-break, insert_page_break). "
    "{type: toc} fails closed. The Google Docs API cannot insert a native TOC. "
    "Write headings here, then use Doc UI Insert → Table of contents. "
    "{type: horizontal_rule} fails closed (aliases hr, horizontal-rule, "
    "insert_horizontal_rule). The Google Docs API cannot insert a horizontal "
    "rule. Write the paragraphs, then use Doc UI Insert → Horizontal line. "
    "{type: bookmark} fails closed. The Google Docs API cannot insert a bookmark. "
    "Use Doc UI Insert → Bookmark. createNamedRange is not a jump target. "
    "For a heading jump, set anchor on the heading (a name in this blocks list, "
    "not a bookmark id) and links: [{text, heading: anchor}] on a heading, "
    "paragraph, or list item. links[].headingId is the read-only id from get_doc "
    "when the heading is already in the Doc. The compiler writes updateTextStyle "
    "with textStyle.link.heading.id and fields link. "
    "color is foreground. backgroundColor (alias highlight) is a character highlight, "
    "not paragraph shading. Pass #RGB, #RRGGBB, or RGB floats from 0 to 1 "
    "(Docs rgbColor). spans is a list of {text, color?, backgroundColor?} and styles "
    "the first matching phrase; the compiler writes updateTextStyle UTF-16 indexes, "
    "so callers do not hand-write ranges. Named colors are not accepted. "
    "mode=replace clears the existing body first; mode=append inserts at the end. "
    "Headings, lists, tables, and text color are written with documents.batchUpdate. "
    "A second call on the same documentId is how a follow-up edit sticks. "
    + _HANDOFF_BAN
)

INSERT_IMAGE_DESCRIPTION = (
    "Insert a PNG, JPEG, or GIF into a Google Doc in place on documentId. "
    "Pass image_base64 (standard base64 or a data:image/...;base64 URL) or "
    "image_path (a .png, .jpg, .jpeg, or .gif file on the MCP server). "
    f"Limits: those three formats, {MAX_IMAGE_BYTES} bytes (5 MiB), and "
    f"{MAX_IMAGE_PIXELS} pixels. Optional index (UTF-16 body location; default "
    "is the end of the body), width_pt, and height_pt (points, native size if "
    "omitted). The server uploads the bytes with drive.file, then insertInlineImage. "
    "A hosted image URL is not accepted. Full drive scope is not used. "
    "Non-PHI images only. NFRHC and other PHI-adjacent images wait on the same "
    "Workspace BAA confirmation as PHI-adjacent Doc text. "
    + _HANDOFF_BAN
)

BATCH_UPDATE_DOC_DESCRIPTION = (
    "Apply raw Google Docs documents.batchUpdate requests to an existing documentId "
    "in place (insertText, updateTextStyle, updateParagraphStyle, createParagraphBullets, "
    "insertTable, insertPageBreak, replaceAllText, createHeader, createFooter, and other allowed edits). "
    "insertTableOfContents is rejected: the Google Docs API cannot insert a native TOC. "
    "Write headings with create_doc or replace_body, then use Doc UI "
    "Insert → Table of contents. "
    "insertHorizontalRule is rejected: the Google Docs API cannot insert a "
    "horizontal rule. Write the paragraphs, then use Doc UI "
    "Insert → Horizontal line. "
    "createBookmark, insertBookmark, and createNamedRange are rejected. "
    "A named range is not a heading bookmark. Use Doc UI Insert → Bookmark "
    "for a bookmark. To jump to a heading, prefer replace_body links, or send "
    "updateTextStyle with textStyle.link.heading.id set to the headingId from "
    "get_doc and fields link. "
    "updateTextStyle is allowlisted. foregroundColor and backgroundColor use rgbColor "
    "floats from 0 to 1, not 0–255. Range indexes are UTF-16 code units and endIndex "
    "is exclusive. insertText and updateParagraphStyle may target a header or footer "
    "segmentId. Prefer create_doc or replace_body blocks for color, including a phrase "
    "span, so you do not compute indexes. Use this for a surgical follow-up edit after "
    "create_doc, replace_body, or set_header_footer — for example replaceAllText — and "
    "then refresh the Doc. Returns the Docs API replies plus the document URL. "
    + _HANDOFF_BAN
)

INSERT_TOC_DESCRIPTION = (
    "Fail closed. " + NATIVE_TOC_ERROR + " "
    "insert_toc does not call documents.batchUpdate. "
    "There is no synthetic table of contents and no Apps Script. "
    + _HANDOFF_BAN
)

SET_HEADER_FOOTER_DESCRIPTION = (
    "Set the default and optional first-page header and/or footer on an existing "
    "Google Doc in place. header and footer each accept "
    '{default: "text", first_page: "text", page_number: true}. '
    "default is shown on every page, or on pages after the first when first_page "
    "is set (that turns on useFirstPageHeaderFooter for both the header and the "
    "footer). page_number right-aligns the default segment via updateParagraphStyle. "
    'Example: header {"default": "Ruvos — Confidential"} and footer {"page_number": true}. '
    "The Docs API cannot insert a live AutoText PAGE_NUMBER field. If one is already "
    "in the segment it is kept and pageNumber.liveField is true; otherwise the footer "
    "or header segment is created and pageNumber.liveField is false — add the number "
    "in the Doc UI with Insert > Page numbers. "
    "get_doc's outline stays body-only and omits headers and footers. Body and tables "
    "are left unchanged. "
    + _HANDOFF_BAN
)


def _require_user_token() -> tuple[str, str]:
    """Return (google_access_token, user_subject). Fail closed if unauthenticated."""
    token = get_access_token()
    if token is None or not token.token:
        raise PermissionError(
            "Authentication required. Connect Ruvos Google Docs in Cursor."
        )

    subject = token.subject or token.claims.get("sub")
    if not subject:
        raise PermissionError("Authenticated token missing user identity.")

    return token.token, str(subject)


def _clean_title(title: str) -> str:
    if not isinstance(title, str):
        raise BlockError("title must be a string.")
    cleaned = title.strip()
    if not cleaned:
        raise BlockError("title must not be empty.")
    if len(cleaned) > MAX_TITLE_CHARS:
        raise BlockError(f"title exceeds {MAX_TITLE_CHARS} characters.")
    if "\x00" in cleaned or "\r" in cleaned or "\n" in cleaned:
        raise BlockError("title must be a single line.")
    return cleaned


def register_tools(mcp: FastMCP) -> None:
    """Register create / read / in-place edit tools."""

    @mcp.tool(name="create_doc", description=CREATE_DOC_DESCRIPTION)
    async def create_doc(
        title: str,
        blocks: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        cleaned_title = _clean_title(title)
        created = await create_document(access_token, cleaned_title)
        if not blocks:
            created["message"] = (
                "Created a Google Doc. Call replace_body or batch_update_doc on this "
                "documentId to edit it in place. " + IN_PLACE_NOTE
            )
            return created

        try:
            written = await apply_structured_body(
                access_token,
                created["documentId"],
                blocks,
                mode="replace",
            )
        except DocsApiError as exc:
            raise DocsApiError(
                f"Created Google Doc {created['documentId']} ({created['url']}) "
                f"but the body write failed: {exc}",
                status_code=exc.status_code,
            ) from exc
        except BlockError as exc:
            raise BlockError(
                f"Created Google Doc {created['documentId']} ({created['url']}) "
                f"but the body write failed: {exc}"
            ) from exc
        written["title"] = written.get("title") or created["title"]
        written["message"] = "Created a Google Doc and wrote the body in place. " + IN_PLACE_NOTE
        return written

    @mcp.tool(name="get_doc", description=GET_DOC_DESCRIPTION)
    async def get_doc(document_id: str) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        return await read_document_summary(
            access_token,
            normalize_document_id(document_id),
        )

    @mcp.tool(name="replace_body", description=REPLACE_BODY_DESCRIPTION)
    async def replace_body(
        document_id: str,
        blocks: list[dict[str, Any]],
        mode: str = "replace",
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        return await apply_structured_body(
            access_token,
            normalize_document_id(document_id),
            blocks,
            mode=mode,
        )

    @mcp.tool(name="set_header_footer", description=SET_HEADER_FOOTER_DESCRIPTION)
    async def set_header_footer(
        document_id: str,
        header: dict[str, Any] | None = None,
        footer: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        return await apply_header_footer(
            access_token,
            normalize_document_id(document_id),
            header,
            footer,
        )

    @mcp.tool(name="batch_update_doc", description=BATCH_UPDATE_DOC_DESCRIPTION)
    async def batch_update_doc(
        document_id: str,
        requests: list[dict[str, Any]],
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        doc_id = normalize_document_id(document_id)
        cleaned = validate_batch_requests(requests)
        result = await batch_update_document(access_token, doc_id, cleaned)
        return {
            "documentId": doc_id,
            "url": document_url(doc_id),
            "replies": result.get("replies"),
            "writeControl": result.get("writeControl"),
            "message": IN_PLACE_NOTE,
        }

    @mcp.tool(name="insert_toc", description=INSERT_TOC_DESCRIPTION)
    async def insert_toc(
        document_id: str,
        index: int | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        normalize_document_id(document_id)
        return await insert_table_of_contents(
            access_token,
            document_id,
            index,
        )

    @mcp.tool(name="insert_image", description=INSERT_IMAGE_DESCRIPTION)
    async def insert_image(
        document_id: str,
        image_base64: str | None = None,
        image_path: str | None = None,
        index: int | None = None,
        width_pt: float | None = None,
        height_pt: float | None = None,
    ) -> dict[str, Any]:
        access_token, _user = _require_user_token()
        return await insert_inline_image(
            access_token,
            normalize_document_id(document_id),
            image_base64=image_base64,
            image_path=image_path,
            index=index,
            width_pt=width_pt,
            height_pt=height_pt,
        )
