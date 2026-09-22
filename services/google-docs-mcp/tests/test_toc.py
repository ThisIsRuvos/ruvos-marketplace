"""Native TOC inserts fail closed. The Docs API has no such batchUpdate field.

Headings are still written with documents.batchUpdate. The table of contents
is Insert → Table of contents in the Doc UI. No synthetic TOC. No Apps Script.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ruvos_google_docs_mcp.blocks import (
    NATIVE_TOC_ERROR,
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
    insert_table_of_contents,
    validate_batch_requests,
)
from ruvos_google_docs_mcp.tools import (
    BATCH_UPDATE_DOC_DESCRIPTION,
    CREATE_DOC_DESCRIPTION,
    INSERT_TOC_DESCRIPTION,
    REPLACE_BODY_DESCRIPTION,
)

H1 = "Docs MCP sample"
H2 = "Scope"
NOTE = "Synthetic note. No patient data."
_PACKAGE = Path(__file__).resolve().parents[1] / "ruvos_google_docs_mcp"


def test_insert_table_of_contents_is_not_allowlisted() -> None:
    assert "insertTableOfContents" not in ALLOWED_BATCH_REQUESTS
    assert OAUTH_SCOPES == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        DOCUMENTS_SCOPE,
        DRIVE_FILE_SCOPE,
    )
    with pytest.raises(BlockError, match="cannot insert a native TOC") as caught:
        validate_batch_requests(
            [{"insertTableOfContents": {"location": {"index": 1}}}]
        )
    assert str(caught.value) == NATIVE_TOC_ERROR
    assert "Insert → Table of contents" in str(caught.value)

    cleaned = validate_batch_requests(
        [
            {
                "replaceAllText": {
                    "containsText": {"text": "DRAFT", "matchCase": True},
                    "replaceText": "FINAL",
                }
            }
        ]
    )
    assert cleaned[0]["replaceAllText"]["replaceText"] == "FINAL"


def test_toc_block_and_aliases_fail_closed_before_any_request() -> None:
    for block_type in ("toc", "TOC", "table_of_contents", "insert_toc"):
        with pytest.raises(BlockError, match="cannot insert a native TOC") as caught:
            validate_blocks(
                [
                    {"type": "heading", "level": 1, "text": H1},
                    {"type": block_type},
                    {"type": "heading", "level": 2, "text": H2},
                ]
            )
        assert str(caught.value) == NATIVE_TOC_ERROR

    with pytest.raises(BlockError, match="cannot insert a native TOC"):
        validate_blocks([{"type": "toc", "text": H1, "items": [H2]}])


def test_source_never_builds_an_insert_table_of_contents_request() -> None:
    """The invalid field must not appear as a request object key."""
    for path in _PACKAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert '{"insertTableOfContents"' not in text
        assert "{'insertTableOfContents'" not in text


def test_tool_copy_does_not_claim_mcp_inserts_a_toc() -> None:
    assert NATIVE_TOC_ERROR in INSERT_TOC_DESCRIPTION
    assert "Insert → Table of contents" in CREATE_DOC_DESCRIPTION
    assert "Insert → Table of contents" in REPLACE_BODY_DESCRIPTION
    assert "Insert → Table of contents" in BATCH_UPDATE_DOC_DESCRIPTION
    for description in (
        CREATE_DOC_DESCRIPTION,
        REPLACE_BODY_DESCRIPTION,
        BATCH_UPDATE_DOC_DESCRIPTION,
        INSERT_TOC_DESCRIPTION,
    ):
        assert "insertTableOfContents builds" not in description
        assert "insertTableOfContents is allowlisted" not in description
    assert "Apps Script" in INSERT_TOC_DESCRIPTION


def test_plugin_readme_documents_ui_toc_not_an_api_insert() -> None:
    readme = (
        Path(__file__).resolve().parents[3] / "plugins" / "ruvos-google-docs" / "README.md"
    )
    text = readme.read_text(encoding="utf-8")
    assert "Google Docs API cannot insert a native TOC" in text
    assert "Insert → Table of contents" in text
    assert "insertTableOfContents` builds" not in text
    assert "is allowlisted" not in text


def test_outline_reads_a_toc_the_doc_ui_already_inserted() -> None:
    document = _toc_document(start=2, entries=(H1, H2))
    summary = summarize_document(document)
    toc = next(block for block in summary["outline"] if block["type"] == "toc")
    assert toc["entries"] == [H1, H2]
    assert H1 in summary["text"]
    assert H2 in summary["text"]


def test_heading_compile_does_not_emit_a_toc_request() -> None:
    blocks = validate_blocks(
        [
            {"type": "heading", "level": 1, "text": H1},
            {"type": "heading", "level": 2, "text": H2},
            {"type": "paragraph", "text": NOTE},
        ]
    )
    requests, _inserted, _plan = compile_text_run(blocks, insert_at=1)
    assert all("insertTableOfContents" not in request for request in requests)
    assert requests[0]["insertText"]["text"].startswith(H1)


@pytest.mark.asyncio
async def test_toc_block_does_not_call_the_docs_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_get(*_args, **_kwargs):
        raise AssertionError("toc must fail before documents.get")

    async def fail_batch(*_args, **_kwargs):
        raise AssertionError("toc must fail before documents.batchUpdate")

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fail_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fail_batch,
    )

    with pytest.raises(BlockError, match="cannot insert a native TOC") as caught:
        await apply_structured_body(
            "user-token",
            "abcd1234ef",
            [
                {"type": "heading", "level": 1, "text": H1},
                {"type": "toc"},
                {"type": "heading", "level": 2, "text": H2},
            ],
            mode="replace",
        )
    assert str(caught.value) == NATIVE_TOC_ERROR


@pytest.mark.asyncio
async def test_insert_toc_fails_closed_without_calling_the_docs_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_get(*_args, **_kwargs):
        raise AssertionError("insert_toc must not call documents.get")

    async def fail_batch(*_args, **_kwargs):
        raise AssertionError("insert_toc must not call documents.batchUpdate")

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fail_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fail_batch,
    )
    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client._request", fail_get)

    for index in (None, 1, 50):
        with pytest.raises(BlockError, match="cannot insert a native TOC") as caught:
            await insert_table_of_contents("user-token", "abcd1234ef", index)
        assert str(caught.value) == NATIVE_TOC_ERROR
        assert "Insert → Table of contents" in str(caught.value)


@pytest.mark.asyncio
async def test_heading_write_never_sends_insert_table_of_contents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        return _empty(12)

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
            {"type": "heading", "level": 1, "text": H1},
            {"type": "heading", "level": 2, "text": H2},
        ],
        mode="replace",
    )

    assert batches
    assert all(
        "insertTableOfContents" not in request
        for batch in batches
        for request in batch
    )
    text = batches[0][1]["insertText"]["text"]
    assert text == H1 + "\n" + H2 + "\n"
    assert utf16_len(text) == len(text)


def _empty(end_index: int) -> dict:
    return {
        "documentId": "abcd1234ef",
        "title": "Docs MCP TOC sample (non-PHI)",
        "revisionId": "1",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                _paragraph(1, end_index, "old\n", "NORMAL_TEXT"),
            ]
        },
    }


def _toc_document(*, start: int, entries: tuple[str, ...]) -> dict:
    content = []
    cursor = start + 1
    for entry in entries:
        end = cursor + utf16_len(entry + "\n")
        content.append(_paragraph(cursor, end, entry + "\n", "NORMAL_TEXT"))
        cursor = end
    return {
        "documentId": "abcd1234ef",
        "title": "Docs MCP TOC sample (non-PHI)",
        "revisionId": "3",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                {
                    "startIndex": start,
                    "endIndex": max(cursor, start + 2),
                    "tableOfContents": {"content": content},
                },
            ]
        },
    }


def _paragraph(start: int, end: int, content: str, named_style: str) -> dict:
    return {
        "startIndex": start,
        "endIndex": end,
        "paragraph": {
            "elements": [
                {"startIndex": start, "endIndex": end, "textRun": {"content": content}}
            ],
            "paragraphStyle": {"namedStyleType": named_style},
        },
    }
