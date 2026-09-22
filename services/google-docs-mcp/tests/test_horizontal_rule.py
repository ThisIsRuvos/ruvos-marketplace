"""Horizontal rule inserts fail closed. The Docs API has no such batchUpdate field.

Paragraphs are still written with documents.batchUpdate. The line is
Insert → Horizontal line in the Doc UI. No underscore run. No table border.
No Apps Script. page_break and the fail-closed TOC stay as they are.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ruvos_google_docs_mcp.blocks import (
    NATIVE_HORIZONTAL_RULE_ERROR,
    BlockError,
    compile_text_run,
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
    BATCH_UPDATE_DOC_DESCRIPTION,
    CREATE_DOC_DESCRIPTION,
    REPLACE_BODY_DESCRIPTION,
)

ABOVE = "Synthetic note above the line. No patient data."
BELOW = "Synthetic note below the line. No patient data."
_PACKAGE = Path(__file__).resolve().parents[1] / "ruvos_google_docs_mcp"
_PLUGIN_README = (
    Path(__file__).resolve().parents[3] / "plugins" / "ruvos-google-docs" / "README.md"
)
_SERVICE_README = Path(__file__).resolve().parents[1] / "README.md"


def test_insert_horizontal_rule_is_not_allowlisted() -> None:
    assert "insertHorizontalRule" not in ALLOWED_BATCH_REQUESTS
    assert "insertPageBreak" in ALLOWED_BATCH_REQUESTS
    assert "insertTableOfContents" not in ALLOWED_BATCH_REQUESTS
    assert OAUTH_SCOPES == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        DOCUMENTS_SCOPE,
        DRIVE_FILE_SCOPE,
    )
    with pytest.raises(BlockError, match="cannot insert a horizontal rule") as caught:
        validate_batch_requests(
            [{"insertHorizontalRule": {"location": {"index": 1}}}]
        )
    assert str(caught.value) == NATIVE_HORIZONTAL_RULE_ERROR
    assert "Insert → Horizontal line" in str(caught.value)
    assert "underscores" in str(caught.value)
    assert "table border" in str(caught.value)

    cleaned = validate_batch_requests(
        [{"insertPageBreak": {"location": {"index": 4}}}]
    )
    assert cleaned == [{"insertPageBreak": {"location": {"index": 4}}}]


def test_horizontal_rule_block_and_aliases_fail_closed_before_any_request() -> None:
    for block_type in (
        "horizontal_rule",
        "HR",
        "hr",
        "horizontal-rule",
        "horizontal rule",
        "insert_horizontal_rule",
    ):
        with pytest.raises(BlockError, match="cannot insert a horizontal rule") as caught:
            validate_blocks(
                [
                    {"type": "paragraph", "text": ABOVE},
                    {"type": block_type},
                    {"type": "paragraph", "text": BELOW},
                ]
            )
        assert str(caught.value) == NATIVE_HORIZONTAL_RULE_ERROR

    with pytest.raises(BlockError, match="cannot insert a horizontal rule"):
        validate_blocks(
            [{"type": "horizontal_rule", "text": "________", "items": ["nope"]}]
        )


def test_source_never_builds_an_insert_horizontal_rule_request() -> None:
    """The invalid field must not appear as a request object key."""
    for path in _PACKAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert '{"insertHorizontalRule"' not in text
        assert "{'insertHorizontalRule'" not in text


def test_tool_copy_does_not_claim_mcp_inserts_a_horizontal_rule() -> None:
    for description in (
        CREATE_DOC_DESCRIPTION,
        REPLACE_BODY_DESCRIPTION,
        BATCH_UPDATE_DOC_DESCRIPTION,
    ):
        assert "Insert → Horizontal line" in description
        assert "insertHorizontalRule builds" not in description
        assert "insertHorizontalRule is allowlisted" not in description
    assert "horizontal_rule" in CREATE_DOC_DESCRIPTION
    assert "insert_horizontal_rule" in REPLACE_BODY_DESCRIPTION
    assert "insertHorizontalRule is rejected" in BATCH_UPDATE_DOC_DESCRIPTION
    assert "insertPageBreak" in REPLACE_BODY_DESCRIPTION
    assert "Insert → Table of contents" in CREATE_DOC_DESCRIPTION


def test_readmes_document_ui_horizontal_line_not_an_api_insert() -> None:
    plugin = _PLUGIN_README.read_text(encoding="utf-8")
    service = _SERVICE_README.read_text(encoding="utf-8")
    for text in (plugin, service):
        assert "Google Docs API cannot insert a horizontal rule" in text
        assert "Insert → Horizontal line" in text
        assert "insertHorizontalRule" in text
        assert "No new OAuth scope" in text
        assert "is allowlisted" not in text
        assert "________" not in text
    assert '{"type": "horizontal_rule"}' in plugin
    assert "page_break" in plugin
    assert "Insert → Table of contents" in plugin


def test_outline_reads_a_horizontal_rule_the_doc_ui_already_inserted() -> None:
    document = {
        "documentId": "abcdefghij",
        "title": "Docs MCP horizontal rule sample (non-PHI)",
        "revisionId": "rev",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                _paragraph(1, 1 + utf16_len(ABOVE + "\n"), ABOVE + "\n"),
                {
                    "startIndex": 40,
                    "endIndex": 42,
                    "paragraph": {
                        "elements": [
                            {"startIndex": 40, "endIndex": 41, "horizontalRule": {}},
                            {
                                "startIndex": 41,
                                "endIndex": 42,
                                "textRun": {"content": "\n"},
                            },
                        ],
                        "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                    },
                },
                _paragraph(42, 42 + utf16_len(BELOW + "\n"), BELOW + "\n"),
            ]
        },
    }
    summary = summarize_document(document)
    assert [block["type"] for block in summary["outline"]] == [
        "paragraph",
        "horizontal_rule",
        "paragraph",
    ]
    assert summary["outline"][1] == {"type": "horizontal_rule"}
    assert ABOVE in summary["text"]
    assert BELOW in summary["text"]


def test_paragraph_compile_does_not_emit_a_horizontal_rule_request() -> None:
    blocks = validate_blocks(
        [
            {"type": "paragraph", "text": ABOVE},
            {"type": "page_break"},
            {"type": "paragraph", "text": BELOW},
        ]
    )
    requests, _inserted, _plan = compile_text_run(blocks, insert_at=1)
    assert all("insertHorizontalRule" not in request for request in requests)
    assert any("insertPageBreak" in request for request in requests)
    assert requests[0]["insertText"]["text"] == ABOVE + "\n" + BELOW + "\n"


def test_compile_text_run_rejects_a_horizontal_rule_block() -> None:
    with pytest.raises(BlockError, match="cannot insert a horizontal rule") as caught:
        compile_text_run(
            [
                {"type": "paragraph", "text": ABOVE},
                {"type": "horizontal_rule"},
                {"type": "paragraph", "text": BELOW},
            ],
            insert_at=1,
        )
    assert str(caught.value) == NATIVE_HORIZONTAL_RULE_ERROR


@pytest.mark.asyncio
async def test_horizontal_rule_block_does_not_call_the_docs_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_get(*_args, **_kwargs):
        raise AssertionError("horizontal_rule must fail before documents.get")

    async def fail_batch(*_args, **_kwargs):
        raise AssertionError("horizontal_rule must fail before documents.batchUpdate")

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fail_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fail_batch,
    )

    with pytest.raises(BlockError, match="cannot insert a horizontal rule") as caught:
        await apply_structured_body(
            "user-token",
            "abcd1234ef",
            [
                {"type": "paragraph", "text": ABOVE},
                {"type": "hr"},
                {"type": "paragraph", "text": BELOW},
            ],
            mode="replace",
        )
    assert str(caught.value) == NATIVE_HORIZONTAL_RULE_ERROR


@pytest.mark.asyncio
async def test_surrounding_paragraphs_never_send_insert_horizontal_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        return {
            "documentId": "abcd1234ef",
            "title": "Docs MCP horizontal rule sample (non-PHI)",
            "revisionId": "1",
            "body": {
                "content": [
                    {"endIndex": 1, "sectionBreak": {}},
                    {
                        "startIndex": 1,
                        "endIndex": 12,
                        "paragraph": {
                            "elements": [
                                {
                                    "startIndex": 1,
                                    "endIndex": 12,
                                    "textRun": {"content": "old\n"},
                                }
                            ],
                            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                        },
                    },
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

    await apply_structured_body(
        "user-token",
        "abcd1234ef",
        [
            {"type": "paragraph", "text": ABOVE},
            {"type": "paragraph", "text": BELOW},
        ],
        mode="replace",
    )

    assert batches
    assert all(
        "insertHorizontalRule" not in request
        for batch in batches
        for request in batch
    )
    text = batches[0][1]["insertText"]["text"]
    assert text == ABOVE + "\n" + BELOW + "\n"
    assert "____" not in text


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
