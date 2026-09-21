"""User-scoped Google Docs API client (create, get, batchUpdate).

Edits are applied in place on a Google Doc. This client does not upload HTML,
Word/.docx, or markdown files.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from ruvos_google_docs_mcp.blocks import (
    BlockError,
    body_end_index,
    build_cell_fill_requests,
    compile_text_run,
    delete_body_request,
    document_url,
    find_table_element,
    insert_table_request,
    segment_blocks,
    summarize_document,
    table_start_indexes,
    validate_blocks,
)
from ruvos_google_docs_mcp.headers import (
    HeaderFooterSlot,
    compile_segment_requests,
    create_segment_request,
    created_segment_id,
    normalize_header_footer,
    page_number_status,
    segment_for,
    style_id,
    use_first_page_request,
)
from ruvos_google_docs_mcp.config import (
    DOCS_API_URL,
    DOCUMENTS_SCOPE,
    MAX_BATCH_REQUESTS,
)

_DOC_URL_RE = re.compile(
    r"docs\.google\.com/document/d/([a-zA-Z0-9_-]+)",
    re.IGNORECASE,
)
_DOC_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,128}$")

# Body edits, plus header/footer creation. insertText, deleteContentRange, and
# updateParagraphStyle stay allowed when their range uses a header or footer
# segmentId. Unknown keys are rejected so this cannot become a file-upload proxy.
ALLOWED_BATCH_REQUESTS = frozenset(
    {
        "insertText",
        "deleteContentRange",
        "updateTextStyle",
        "updateParagraphStyle",
        "createParagraphBullets",
        "deleteParagraphBullets",
        "insertTable",
        "insertTableRow",
        "insertTableColumn",
        "deleteTableRow",
        "deleteTableColumn",
        "updateTableCellStyle",
        "updateTableColumnProperties",
        "updateTableRowStyle",
        "mergeTableCells",
        "unmergeTableCells",
        "pinTableHeaderRows",
        "replaceAllText",
        "updateDocumentStyle",
        "insertPageBreak",
        "insertSectionBreak",
        "insertInlineImage",
        "createHeader",
        "createFooter",
    }
)

# Body + lists only. Headers and footers are omitted so get_doc's outline stays
# a body outline.
_GET_FIELDS = "documentId,title,revisionId,body,lists"
_HEADER_FOOTER_FIELDS = "documentId,title,documentStyle,headers,footers,body"

IN_PLACE_NOTE = (
    "Edited the Google Doc in place via documents.batchUpdate. "
    "Refresh the Doc to see the change. "
    "The deliverable is this Google Doc — not HTML, Word/.docx, or a markdown upload."
)


class DocsApiError(Exception):
    """Raised when the Docs API returns an error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def normalize_document_id(value: str) -> str:
    """Accept a document id or a docs.google.com/document/d/... URL."""
    if not isinstance(value, str):
        raise BlockError("document_id must be a string.")
    raw = value.strip()
    match = _DOC_URL_RE.search(raw)
    if match:
        return match.group(1)
    if _DOC_ID_RE.match(raw):
        return raw
    raise BlockError(
        "document_id must be a Google Doc id or a "
        "https://docs.google.com/document/d/<id>/edit URL."
    )


def validate_batch_requests(requests: Any) -> list[dict[str, Any]]:
    """Fail closed unless every entry is one allowed documents.batchUpdate request."""
    if not isinstance(requests, list) or not requests:
        raise BlockError("requests must be a non-empty list of Docs API request objects.")
    if len(requests) > MAX_BATCH_REQUESTS:
        raise BlockError(f"requests exceeds the limit of {MAX_BATCH_REQUESTS}.")

    cleaned: list[dict[str, Any]] = []
    for index, request in enumerate(requests):
        if not isinstance(request, dict) or len(request) != 1:
            raise BlockError(
                f"requests[{index}] must be an object with exactly one Docs API request key."
            )
        key = next(iter(request))
        if key not in ALLOWED_BATCH_REQUESTS:
            raise BlockError(
                f"requests[{index}] uses unsupported request '{key}'. "
                "Only Google Docs documents.batchUpdate edits are accepted "
                "(insertText, updateParagraphStyle, insertTable, createHeader, "
                "createFooter, ...), including insertText and updateParagraphStyle "
                "on a header or footer segmentId. "
                "Do not upload HTML, Word/.docx, or markdown."
            )
        cleaned.append(request)
    return cleaned


async def create_document(
    access_token: str,
    title: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Create a blank Google Doc via documents.create. Returns id, title, and URL."""
    payload = await _request(
        "POST",
        f"{DOCS_API_URL}/documents",
        access_token,
        json_body={"title": title},
        timeout=timeout,
    )
    document_id = payload.get("documentId")
    if not isinstance(document_id, str) or not document_id:
        raise DocsApiError("Docs API create response did not include documentId.")
    return {
        "documentId": document_id,
        "title": payload.get("title") or title,
        "url": document_url(document_id),
    }


async def get_document(
    access_token: str,
    document_id: str,
    *,
    timeout: float = 30.0,
    fields: str | None = None,
) -> dict[str, Any]:
    """Fetch a document. The default mask is body + lists (no headers/footers)."""
    return await _request(
        "GET",
        f"{DOCS_API_URL}/documents/{document_id}",
        access_token,
        params={"fields": fields or _GET_FIELDS},
        timeout=timeout,
    )


async def batch_update_document(
    access_token: str,
    document_id: str,
    requests: list[dict[str, Any]],
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Apply documents.batchUpdate requests in place. Returns the API response."""
    if not requests:
        raise BlockError("Refusing to call batchUpdate with an empty request list.")
    return await _request(
        "POST",
        f"{DOCS_API_URL}/documents/{document_id}:batchUpdate",
        access_token,
        json_body={"requests": requests},
        timeout=timeout,
    )


async def apply_structured_body(
    access_token: str,
    document_id: str,
    blocks: Any,
    *,
    mode: str = "replace",
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Replace or append structured blocks via one or more batchUpdate calls.

    Tables are inserted in their own batchUpdate, then filled from a fresh
    documents.get, because the Docs API will not honor cell insert indexes in
    the same batch as insertTable.
    """
    if isinstance(mode, str):
        mode = mode.strip().lower()
    if mode not in ("replace", "append"):
        raise BlockError("mode must be 'replace' or 'append'.")

    normalized = validate_blocks(blocks)
    document = await get_document(access_token, document_id, timeout=timeout)
    end_index = body_end_index(document)
    cursor = 1 if mode == "replace" else max(end_index - 1, 1)
    pending_delete = delete_body_request(end_index) if mode == "replace" else None
    # Indexes of tables already in the body. A body delete drops them; text
    # inserted at ``cursor`` shifts any table that starts at or after it.
    # Used to tell the table we just inserted from a pre-existing one when
    # Docs places the new table at a shifted index.
    prior_table_starts = table_start_indexes(document)

    for kind, payload in segment_blocks(normalized):
        if kind == "text":
            text_requests, inserted = compile_text_run(payload, insert_at=cursor)
            batch: list[dict[str, Any]] = []
            if pending_delete is not None:
                batch.append(pending_delete)
                pending_delete = None
                prior_table_starts = []
            batch.extend(text_requests)
            if batch:
                await batch_update_document(
                    access_token, document_id, batch, timeout=timeout
                )
            if inserted:
                prior_table_starts = _shift_table_starts(
                    prior_table_starts, cursor, inserted
                )
            cursor += inserted
            continue

        rows = payload["rows"]
        batch = []
        if pending_delete is not None:
            batch.append(pending_delete)
            pending_delete = None
            prior_table_starts = []
        table_start = cursor
        batch.append(
            insert_table_request(
                index=table_start,
                rows=len(rows),
                columns=len(rows[0]),
            )
        )
        await batch_update_document(access_token, document_id, batch, timeout=timeout)
        document = await get_document(access_token, document_id, timeout=timeout)
        table_element = find_table_element(
            document,
            table_start,
            prior_table_starts=prior_table_starts,
        )
        fill = build_cell_fill_requests(
            table_element,
            rows,
            header=payload["header"],
        )
        if fill:
            await batch_update_document(
                access_token, document_id, fill, timeout=timeout
            )
            document = await get_document(access_token, document_id, timeout=timeout)
            table_element = find_table_element(
                document,
                table_start,
                prior_table_starts=prior_table_starts,
            )
        cursor = int(table_element["endIndex"])
        prior_table_starts = table_start_indexes(document)

    if pending_delete is not None:
        await batch_update_document(
            access_token, document_id, [pending_delete], timeout=timeout
        )

    updated = await get_document(access_token, document_id, timeout=timeout)
    summary = summarize_document(updated)
    summary["mode"] = mode
    summary["message"] = IN_PLACE_NOTE
    return summary


async def apply_header_footer(
    access_token: str,
    document_id: str,
    header: Any,
    footer: Any,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Set default and first-page header/footer text, with optional page numbers.

    Page numbers right-align the segment. A live AutoText PAGE_NUMBER field is
    kept when it is already present. The Docs API cannot insert a new one.
    Body content is left unchanged. get_doc still outlines the body only.
    """
    slots = normalize_header_footer(header, footer)
    document = await get_document(
        access_token,
        document_id,
        timeout=timeout,
        fields=_HEADER_FOOTER_FIELDS,
    )

    segment_ids: dict[tuple[str, str], str] = {}
    for side, slot in slots.items():
        if slot.writes_default() or slot.writes_first_page():
            document, segment_id = await _ensure_default_segment(
                access_token,
                document_id,
                document,
                side,
                timeout=timeout,
            )
            segment_ids[(side, "default")] = segment_id

    written: dict[str, Any] = {}
    for side, slot in slots.items():
        if not slot.writes_default():
            continue
        segment_id = segment_ids[(side, "default")]
        written[side] = await _write_segment(
            access_token,
            document_id,
            document,
            side,
            segment_id,
            slot.default_text,
            page_number=slot.page_number,
            timeout=timeout,
        )

    if any(slot.writes_first_page() for slot in slots.values()):
        document = await _ensure_first_page_segments(
            access_token,
            document_id,
            document,
            slots,
            timeout=timeout,
        )
        for side, slot in slots.items():
            if not slot.writes_first_page():
                continue
            id_key = "firstPageHeaderId" if side == "header" else "firstPageFooterId"
            segment_id = style_id(document, id_key)
            if not segment_id:
                url = document_url(document_id)
                raise DocsApiError(
                    f"The default {side} segment exists on {document_id} ({url}) "
                    "but the Docs API did not return a first-page "
                    f"{side} id after useFirstPageHeaderFooter was enabled."
                )
            segment_ids[(side, "first_page")] = segment_id
            await _write_segment(
                access_token,
                document_id,
                document,
                side,
                segment_id,
                slot.first_page_text,
                page_number=False,
                timeout=timeout,
            )
            side_result = written.setdefault(side, {})
            side_result["defaultSegmentId"] = segment_ids[(side, "default")]
            side_result["firstPageSegmentId"] = segment_id
            if slot.first_page_text is not None:
                side_result["firstPageText"] = slot.first_page_text

    result: dict[str, Any] = {
        "documentId": document_id,
        "url": document_url(document_id),
        "title": document.get("title"),
        "message": (
            "Updated the header/footer in place via documents.batchUpdate. "
            "Refresh the Doc to see it. get_doc's outline is the body only and "
            "omits headers and footers. " + IN_PLACE_NOTE
        ),
    }
    for side in ("header", "footer"):
        if side in slots:
            result[side] = written.get(side) or {"defaultSegmentId": segment_ids.get((side, "default"))}
    return result


async def _ensure_default_segment(
    access_token: str,
    document_id: str,
    document: dict[str, Any],
    side: str,
    *,
    timeout: float,
) -> tuple[dict[str, Any], str]:
    id_key = "defaultHeaderId" if side == "header" else "defaultFooterId"
    existing = style_id(document, id_key)
    if existing:
        return document, existing

    request = create_segment_request(side)
    try:
        reply = await batch_update_document(
            access_token,
            document_id,
            validate_batch_requests([request]),
            timeout=timeout,
        )
    except DocsApiError as exc:
        if exc.status_code != 400 or "already exists" not in str(exc).lower():
            raise
        document = await get_document(
            access_token,
            document_id,
            timeout=timeout,
            fields=_HEADER_FOOTER_FIELDS,
        )
        existing = style_id(document, id_key)
        if not existing:
            raise
        return document, existing

    segment_id = created_segment_id(reply, side)
    document = await get_document(
        access_token,
        document_id,
        timeout=timeout,
        fields=_HEADER_FOOTER_FIELDS,
    )
    if not style_id(document, id_key):
        style = dict(document.get("documentStyle") or {})
        style[id_key] = segment_id
        document = {**document, "documentStyle": style}
    return document, segment_id


async def _ensure_first_page_segments(
    access_token: str,
    document_id: str,
    document: dict[str, Any],
    slots: dict[str, HeaderFooterSlot],
    *,
    timeout: float,
) -> dict[str, Any]:
    needed = [
        ("header", "firstPageHeaderId"),
        ("footer", "firstPageFooterId"),
    ]
    required = [key for side, key in needed if slots.get(side) and slots[side].writes_first_page()]

    async def reload() -> dict[str, Any]:
        return await get_document(
            access_token,
            document_id,
            timeout=timeout,
            fields=_HEADER_FOOTER_FIELDS,
        )

    def ready(doc: dict[str, Any]) -> bool:
        return all(style_id(doc, key) for key in required)

    if ready(document):
        return document

    await batch_update_document(
        access_token,
        document_id,
        validate_batch_requests([use_first_page_request(True)]),
        timeout=timeout,
    )
    document = await reload()
    if ready(document):
        return document

    await batch_update_document(
        access_token,
        document_id,
        validate_batch_requests([use_first_page_request(False)]),
        timeout=timeout,
    )
    await batch_update_document(
        access_token,
        document_id,
        validate_batch_requests([use_first_page_request(True)]),
        timeout=timeout,
    )
    return await reload()


async def _write_segment(
    access_token: str,
    document_id: str,
    document: dict[str, Any],
    side: str,
    segment_id: str,
    text: str | None,
    *,
    page_number: bool,
    timeout: float,
) -> dict[str, Any]:
    segment = segment_for(document, side, segment_id)
    requests, live_field = compile_segment_requests(
        segment_id,
        segment,
        text,
        page_number=page_number,
    )
    if requests:
        await batch_update_document(
            access_token,
            document_id,
            validate_batch_requests(requests),
            timeout=timeout,
        )
    payload: dict[str, Any] = {"defaultSegmentId": segment_id}
    if text is not None:
        payload["defaultText"] = text
    if page_number:
        payload["pageNumber"] = page_number_status(
            requested=True,
            live_field=live_field,
            segment_id=segment_id,
        )
    return payload


async def read_document_summary(
    access_token: str,
    document_id: str,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    document = await get_document(access_token, document_id, timeout=timeout)
    summary = summarize_document(document)
    summary["message"] = (
        "Read the Google Doc in place. To change it, call replace_body, "
        "set_header_footer, or batch_update_doc on this documentId. "
        "The outline and plain text are the body only; headers and footers are omitted. "
        "Do not export to Word, HTML, or markdown."
    )
    return summary


async def _request(
    method: str,
    url: str,
    access_token: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.request(
            method,
            url,
            headers=headers,
            json=json_body,
            params=params,
        )
    return _parse_response(response)


def _parse_response(response: httpx.Response) -> dict[str, Any]:
    if response.status_code == 401:
        raise DocsApiError(
            "Google Docs authentication failed or token expired. "
            "Reconnect Ruvos Google Docs in Cursor.",
            status_code=401,
        )
    if response.status_code == 403:
        detail = _extract_error_message(response)
        raise DocsApiError(
            "Google Docs refused the call (HTTP 403). "
            f"Disconnect and reconnect Ruvos Google Docs so consent includes "
            f"{DOCUMENTS_SCOPE}. Detail: {detail}",
            status_code=403,
        )
    if response.status_code == 404:
        raise DocsApiError(
            "Google Doc not found or not visible to this user.",
            status_code=404,
        )
    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise DocsApiError(
            f"Docs API error (HTTP {response.status_code}): {detail}",
            status_code=response.status_code,
        )
    if not response.content:
        return {}
    payload = response.json()
    if not isinstance(payload, dict):
        raise DocsApiError("Docs API returned a non-object JSON body.")
    return payload


def _shift_table_starts(starts: list[int], at: int, delta: int) -> list[int]:
    """Move table indexes at or after ``at`` by ``delta`` UTF-16 units."""
    if delta == 0:
        return list(starts)
    return [start + delta if start >= at else start for start in starts]


def _extract_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except Exception:
        text = response.text.strip()
        return text[:300] if text else "empty error body"
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()[:500]
    if isinstance(error, str) and error.strip():
        return error.strip()[:500]
    return "unknown Docs API error"
