"""page_break blocks compile to insertPageBreak. TOC stays fail-closed."""

from __future__ import annotations

from pathlib import Path

import pytest

from ruvos_google_docs_mcp.blocks import (
    PAGE_BREAK_UTF16,
    BlockError,
    compile_text_run,
    insert_page_break_request,
    summarize_document,
    utf16_len,
    validate_blocks,
)
from ruvos_google_docs_mcp.config import (
    DOCUMENTS_SCOPE,
    DRIVE_FILE_SCOPE,
    OAUTH_SCOPES,
)
from ruvos_google_docs_mcp.docs_client import (
    ALLOWED_BATCH_REQUESTS,
    apply_structured_body,
    validate_batch_requests,
)
from ruvos_google_docs_mcp.tools import (
    CREATE_DOC_DESCRIPTION,
    REPLACE_BODY_DESCRIPTION,
)

BEFORE = "Synthetic note on page 1. No patient data."
AFTER = "Synthetic note on page 2. No patient data."
_PLUGIN_README = (
    Path(__file__).resolve().parents[3] / "plugins" / "ruvos-google-docs" / "README.md"
)


def test_insert_page_break_stays_allowlisted_without_new_scopes() -> None:
    assert "insertPageBreak" in ALLOWED_BATCH_REQUESTS
    assert "insertTableOfContents" not in ALLOWED_BATCH_REQUESTS
    assert OAUTH_SCOPES == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        DOCUMENTS_SCOPE,
        DRIVE_FILE_SCOPE,
    )
    cleaned = validate_batch_requests(
        [{"insertPageBreak": {"location": {"index": 4}}}]
    )
    assert cleaned == [{"insertPageBreak": {"location": {"index": 4}}}]
    assert insert_page_break_request(index=4) == cleaned[0]
    with pytest.raises(BlockError, match=">= 1"):
        insert_page_break_request(index=0)


def test_page_break_aliases_normalize() -> None:
    for block_type in (
        "page_break",
        "Page_Break",
        "pagebreak",
        "page-break",
        "page break",
        "insert_page_break",
        "insertpagebreak",
    ):
        blocks = validate_blocks(
            [
                {"type": "paragraph", "text": "Before"},
                {"type": block_type},
                {"type": "paragraph", "text": "After"},
            ]
        )
        assert [block["type"] for block in blocks] == [
            "paragraph",
            "page_break",
            "paragraph",
        ]


def test_page_break_rejects_text_items_and_color() -> None:
    with pytest.raises(BlockError, match="does not take text"):
        validate_blocks([{"type": "page_break", "text": "hidden"}])
    with pytest.raises(BlockError, match="does not take items or rows"):
        validate_blocks([{"type": "page_break", "items": ["nope"]}])
    with pytest.raises(BlockError, match="does not take color"):
        validate_blocks([{"type": "page_break", "color": "#000000"}])


def test_compile_places_content_on_either_side_of_the_break() -> None:
    blocks = validate_blocks(
        [
            {"type": "heading", "level": 1, "text": "Docs MCP page break sample"},
            {"type": "paragraph", "text": BEFORE},
            {"type": "page_break"},
            {"type": "paragraph", "text": AFTER, "color": "#000000"},
        ]
    )
    requests, inserted, _plan = compile_text_run(blocks, insert_at=1)
    heading = "Docs MCP page break sample\n"
    before = BEFORE + "\n"
    after = AFTER + "\n"
    text = heading + before + after
    break_at = 1 + utf16_len(heading + before)

    assert requests[0]["insertText"] == {
        "location": {"index": 1},
        "text": text,
    }
    assert requests[1] == {"insertPageBreak": {"location": {"index": break_at}}}
    assert inserted == utf16_len(text) + PAGE_BREAK_UTF16
    assert all("insertTableOfContents" not in request for request in requests)

    styles = [
        request["updateParagraphStyle"]
        for request in requests
        if "updateParagraphStyle" in request
    ]
    assert styles[0]["paragraphStyle"]["namedStyleType"] == "HEADING_1"
    assert styles[0]["range"]["endIndex"] == 1 + utf16_len(heading)
    assert styles[1]["range"] == {
        "startIndex": 1 + utf16_len(heading),
        "endIndex": break_at,
    }
    assert styles[2]["paragraphStyle"]["namedStyleType"] == "NORMAL_TEXT"
    assert styles[2]["range"]["startIndex"] == break_at + PAGE_BREAK_UTF16
    assert styles[2]["range"]["endIndex"] == break_at + PAGE_BREAK_UTF16 + utf16_len(after)

    paints = [
        request["updateTextStyle"]
        for request in requests
        if "updateTextStyle" in request
    ]
    assert len(paints) == 1
    assert paints[0]["range"]["startIndex"] == break_at + PAGE_BREAK_UTF16
    assert paints[0]["range"]["endIndex"] == break_at + PAGE_BREAK_UTF16 + utf16_len(AFTER)
    assert paints[0]["textStyle"]["foregroundColor"]["color"]["rgbColor"] == {
        "red": 0.0,
        "green": 0.0,
        "blue": 0.0,
    }


def test_consecutive_breaks_and_a_leading_break_shift_later_indexes() -> None:
    blocks = validate_blocks(
        [
            {"type": "page_break"},
            {"type": "paragraph", "text": "A😀"},
            {"type": "page_break"},
            {"type": "page_break"},
            {"type": "bullets", "items": ["Next"]},
        ]
    )
    requests, inserted, _plan = compile_text_run(blocks, insert_at=1)
    emoji = "A😀\n"
    bullet = "Next\n"
    assert requests[0]["insertText"]["text"] == emoji + bullet
    breaks = [request["insertPageBreak"]["location"]["index"] for request in requests if "insertPageBreak" in request]
    assert breaks == [1, 1 + PAGE_BREAK_UTF16 + utf16_len(emoji), 1 + 2 * PAGE_BREAK_UTF16 + utf16_len(emoji)]
    bullet_req = next(request["createParagraphBullets"] for request in requests if "createParagraphBullets" in request)
    bullet_start = breaks[-1] + PAGE_BREAK_UTF16
    assert bullet_req["range"]["startIndex"] == bullet_start
    assert bullet_req["range"]["endIndex"] == bullet_start + utf16_len(bullet)
    assert inserted == PAGE_BREAK_UTF16 * 3 + utf16_len(emoji + bullet)


def test_outline_reads_a_page_break_between_paragraphs() -> None:
    document = {
        "documentId": "abcdefghij",
        "title": "Docs MCP page break sample (non-PHI)",
        "revisionId": "rev",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                _paragraph(1, 8, BEFORE + "\n"),
                {
                    "startIndex": 8,
                    "endIndex": 10,
                    "paragraph": {
                        "elements": [
                            {"startIndex": 8, "endIndex": 9, "pageBreak": {}},
                            {
                                "startIndex": 9,
                                "endIndex": 10,
                                "textRun": {"content": "\n"},
                            },
                        ],
                        "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                    },
                },
                _paragraph(10, 16, AFTER + "\n"),
            ]
        },
    }
    summary = summarize_document(document)
    assert [block["type"] for block in summary["outline"]] == [
        "paragraph",
        "page_break",
        "paragraph",
    ]
    assert summary["outline"][1] == {"type": "page_break"}
    assert BEFORE in summary["text"]
    assert AFTER in summary["text"]


def test_readme_documents_the_non_phi_page_break_soft_prove() -> None:
    text = _PLUGIN_README.read_text(encoding="utf-8")
    assert "Docs MCP page break sample (non-PHI)" in text
    assert BEFORE in text
    assert AFTER in text
    assert '{"type": "page_break"}' in text
    assert "No new OAuth scope" in text
    assert "No Apps Script" in text
    assert "is allowlisted" not in text
    assert "page_break" in CREATE_DOC_DESCRIPTION
    assert "insertPageBreak" in REPLACE_BODY_DESCRIPTION
    assert "Insert → Table of contents" in CREATE_DOC_DESCRIPTION


@pytest.mark.asyncio
async def test_replace_body_sends_insert_page_break_between_the_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        assert token == "user-token"
        assert document_id == "abcd1234ef"
        return {
            "documentId": document_id,
            "title": "Docs MCP page break sample (non-PHI)",
            "revisionId": "1",
            "body": {
                "content": [
                    {"endIndex": 1, "sectionBreak": {}},
                    _paragraph(1, 2, "\n"),
                ]
            },
        }

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        batches.append(requests)
        return {"replies": [{} for _ in requests]}

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    summary = await apply_structured_body(
        "user-token",
        "abcd1234ef",
        [
            {"type": "paragraph", "text": BEFORE},
            {"type": "page_break"},
            {"type": "paragraph", "text": AFTER},
        ],
        mode="replace",
    )

    assert summary["documentId"] == "abcd1234ef"
    assert len(batches) == 1
    batch = batches[0]
    assert "deleteContentRange" not in batch[0]
    text = BEFORE + "\n" + AFTER + "\n"
    break_at = 1 + utf16_len(BEFORE + "\n")
    assert batch[0]["insertText"]["text"] == text
    assert batch[0]["insertText"]["location"]["index"] == 1
    assert batch[1]["insertPageBreak"]["location"]["index"] == break_at
    after_style = batch[3]["updateParagraphStyle"]["range"]
    assert after_style["startIndex"] == break_at + PAGE_BREAK_UTF16
    assert all("insertTableOfContents" not in request for request in batch)


@pytest.mark.asyncio
async def test_table_after_a_page_break_starts_after_the_break(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []
    stage = {"value": "initial"}
    before = "Before\n"
    break_at = 1 + utf16_len(before)
    table_start = break_at + PAGE_BREAK_UTF16

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        if stage["value"] == "initial":
            return {
                "documentId": document_id,
                "title": "sample",
                "revisionId": "1",
                "body": {"content": [{"endIndex": 2, "paragraph": {}}]},
            }
        return _table_document(table_start)

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        batches.append(requests)
        if any("insertTable" in request for request in requests):
            stage["value"] = "table"
        return {"replies": [{} for _ in requests]}

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    await apply_structured_body(
        "user-token",
        "abcd1234ef",
        [
            {"type": "paragraph", "text": "Before"},
            {"type": "page_break"},
            {"type": "table", "header": False, "rows": [["", ""]]},
        ],
        mode="replace",
    )

    assert batches[0][1]["insertPageBreak"]["location"]["index"] == break_at
    assert batches[1] == [
        {
            "insertTable": {
                "rows": 1,
                "columns": 2,
                "location": {"index": table_start},
            }
        }
    ]


def _paragraph(start: int, end: int, content: str) -> dict:
    return {
        "startIndex": start,
        "endIndex": end,
        "paragraph": {
            "elements": [
                {"startIndex": start, "endIndex": end, "textRun": {"content": content}}
            ],
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
        },
    }


def _table_document(start: int) -> dict:
    def cell(index: int) -> dict:
        return {
            "content": [
                {
                    "startIndex": index,
                    "endIndex": index + 1,
                    "paragraph": {
                        "elements": [
                            {
                                "startIndex": index,
                                "endIndex": index + 1,
                                "textRun": {"content": "\n"},
                            }
                        ]
                    },
                }
            ]
        }

    return {
        "documentId": "abcd1234ef",
        "title": "sample",
        "revisionId": "2",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                {
                    "startIndex": start,
                    "endIndex": start + 6,
                    "table": {
                        "rows": 1,
                        "columns": 2,
                        "tableRows": [
                            {"tableCells": [cell(start + 3), cell(start + 5)]}
                        ],
                    },
                },
            ]
        },
    }
