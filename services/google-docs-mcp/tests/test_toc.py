"""Table of contents via insertTableOfContents. Non-PHI samples only.

Headings are written first. The TOC request carries a location, not a list of
entries. No OAuth scope is added and no Drive call is made.
"""

from __future__ import annotations

import pytest

from ruvos_google_docs_mcp.blocks import (
    BlockError,
    find_toc_element,
    insert_toc_request,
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

H1 = "Docs MCP sample"
H2 = "Scope"
NOTE = "Synthetic note. No patient data."


def test_insert_table_of_contents_is_allowlisted_without_new_scopes() -> None:
    assert "insertTableOfContents" in ALLOWED_BATCH_REQUESTS
    assert "insertPageBreak" in ALLOWED_BATCH_REQUESTS
    assert OAUTH_SCOPES == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        DOCUMENTS_SCOPE,
        DRIVE_FILE_SCOPE,
    )
    cleaned = validate_batch_requests(
        [{"insertTableOfContents": {"location": {"index": 1}}}]
    )
    assert cleaned == [{"insertTableOfContents": {"location": {"index": 1}}}]
    request = insert_toc_request(1)
    assert "segmentId" not in request["insertTableOfContents"]["location"]
    assert "drive" not in str(request).lower()


def test_toc_block_has_no_caller_entries() -> None:
    blocks = validate_blocks(
        [
            {"type": "heading", "level": 1, "text": H1},
            {"type": "TOC"},
            {"type": "heading", "level": 2, "text": H2},
        ]
    )
    assert [block["type"] for block in blocks] == ["heading", "toc", "heading"]
    assert blocks[1] == {"type": "toc"}

    with pytest.raises(BlockError, match="does not take text"):
        validate_blocks([{"type": "toc", "text": H1}])
    with pytest.raises(BlockError, match="only one table of contents"):
        validate_blocks([{"type": "toc"}, {"type": "table_of_contents"}])
    for block_type in ("page_break", "horizontal_rule", "bookmark"):
        with pytest.raises(BlockError, match="not supported"):
            validate_blocks([{"type": block_type}])


def test_outline_reads_toc_entries() -> None:
    document = _toc_document(start=2, entries=(H1, H2))
    document["body"]["content"].insert(1, _paragraph(1, 2, "\n", "NORMAL_TEXT"))
    summary = summarize_document(document)
    toc = next(block for block in summary["outline"] if block["type"] == "toc")
    assert toc["entries"] == [H1, H2]
    assert H1 in summary["text"]
    assert H2 in summary["text"]


def test_find_toc_accepts_newline_shift() -> None:
    requested = 18
    found = find_toc_element(
        _toc_document(start=requested + 1, entries=(H1, H2)),
        requested,
        prior_toc_starts=[],
    )
    assert found["startIndex"] == requested + 1


@pytest.mark.asyncio
async def test_soft_prove_writes_h1_h2_then_inserts_toc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Headings land first. insertTableOfContents uses the gap before H2."""
    batches: list[list[dict]] = []
    stage = {"value": "initial"}
    title = H1 + "\n"
    toc_at = 1 + utf16_len(title)

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        assert token == "user-token"
        assert document_id == "abcd1234ef"
        if stage["value"] == "initial":
            return _empty(30)
        if stage["value"] == "toc":
            return _toc_document(start=toc_at + 1, entries=(H1, H2))
        return _headings_document()

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        assert token == "user-token"
        batches.append(requests)
        if any("insertTableOfContents" in request for request in requests):
            stage["value"] = "toc"
        else:
            stage["value"] = "written"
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
            {"type": "heading", "level": 1, "text": H1},
            {"type": "toc"},
            {"type": "heading", "level": 2, "text": H2},
            {"type": "paragraph", "text": NOTE},
        ],
        mode="replace",
    )

    assert summary["tableOfContents"]["entries"] == [H1, H2]
    assert summary["tableOfContents"]["startIndex"] == toc_at + 1
    assert "warning" not in summary["tableOfContents"]
    assert len(batches) == 3

    first = batches[0]
    assert first[0]["deleteContentRange"]["range"] == {"startIndex": 1, "endIndex": 29}
    assert first[1]["insertText"] == {"location": {"index": 1}, "text": title}
    assert first[2]["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"] == "HEADING_1"

    second_text = batches[1][0]["insertText"]["text"]
    assert second_text == H2 + "\n" + NOTE + "\n"
    assert batches[1][0]["insertText"]["location"]["index"] == toc_at
    styles = [
        request["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"]
        for request in batches[1]
        if "updateParagraphStyle" in request
    ]
    assert styles == ["HEADING_2", "NORMAL_TEXT"]

    assert batches[2] == [insert_toc_request(toc_at)]
    assert all("drive" not in str(batch).lower() for batch in batches)


@pytest.mark.asyncio
async def test_toc_before_headings_still_inserts_after_they_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []
    stage = {"value": "initial"}

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        if stage["value"] == "toc":
            return _toc_document(start=2, entries=(H1, H2))
        if stage["value"] == "initial":
            return _empty(10)
        return _headings_document()

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        batches.append(requests)
        if any("insertTableOfContents" in request for request in requests):
            stage["value"] = "toc"
        else:
            stage["value"] = "written"
        return {"replies": [{}]}

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    summary = await apply_structured_body(
        "user-token",
        "abcd1234ef",
        [
            {"type": "toc"},
            {"type": "heading", "level": 1, "text": H1},
            {"type": "heading", "level": 2, "text": H2},
        ],
        mode="replace",
    )

    assert len(batches) == 2
    assert "insertTableOfContents" not in batches[0][0]
    assert H1 in batches[0][1]["insertText"]["text"]
    assert H2 in batches[0][1]["insertText"]["text"]
    assert batches[1] == [insert_toc_request(1)]
    assert summary["tableOfContents"]["entries"] == [H1, H2]


@pytest.mark.asyncio
async def test_replace_without_headings_does_not_insert_an_empty_toc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        return _empty(20)

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        batches.append(requests)
        return {"replies": []}

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    with pytest.raises(BlockError, match="Include at least one heading"):
        await apply_structured_body(
            "user-token",
            "abcd1234ef",
            [{"type": "toc"}],
            mode="replace",
        )
    assert batches == []


@pytest.mark.asyncio
async def test_follow_up_replace_deletes_the_whole_body_including_toc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later replace_body removes the TOC with the rest of the body."""
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        document = _toc_document(start=2, entries=(H1, H2))
        document["body"]["content"].append(_paragraph(32, 40, "kept\n", "NORMAL_TEXT"))
        return document

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        batches.append(requests)
        return {"replies": []}

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    await apply_structured_body(
        "user-token",
        "abcd1234ef",
        [{"type": "paragraph", "text": "Rebuilt synthetic note."}],
        mode="replace",
    )

    delete = batches[0][0]["deleteContentRange"]["range"]
    assert delete == {"startIndex": 1, "endIndex": 39}
    assert all(
        "insertTableOfContents" not in request
        for batch in batches
        for request in batch
    )
    assert batches[0][1]["insertText"]["text"] == "Rebuilt synthetic note.\n"


@pytest.mark.asyncio
async def test_insert_toc_defaults_to_body_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []
    stage = {"value": "headings"}

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        if stage["value"] == "toc":
            return _toc_document(start=2, entries=(H1, H2))
        return _headings_document()

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        batches.append(requests)
        stage["value"] = "toc"
        return {"replies": [{}]}

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    summary = await insert_table_of_contents("user-token", "abcd1234ef")
    assert batches == [[{"insertTableOfContents": {"location": {"index": 1}}}]]
    assert summary["tableOfContents"]["entries"] == [H1, H2]
    assert "insertTableOfContents" in summary["message"]
    assert "Refresh" in summary["message"]


@pytest.mark.asyncio
async def test_insert_toc_refuses_a_second_toc_or_a_doc_without_headings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        calls["n"] += 1
        if calls["n"] == 1:
            return _toc_document(start=2, entries=(H1,))
        if calls["n"] == 2:
            return _empty(8)
        return _headings_document()

    async def fake_batch(
        token: str,
        document_id: str,
        requests: list[dict],
        timeout: float = 30.0,
    ) -> dict:
        raise AssertionError("refused TOC inserts must not call batchUpdate")

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fake_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fake_batch,
    )

    with pytest.raises(BlockError, match="already has a table of contents"):
        await insert_table_of_contents("user-token", "abcd1234ef")
    with pytest.raises(BlockError, match="H1–H3"):
        await insert_table_of_contents("user-token", "abcd1234ef")
    with pytest.raises(BlockError, match="outside the body"):
        await insert_table_of_contents("user-token", "abcd1234ef", index=50)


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


def _headings_document() -> dict:
    return {
        "documentId": "abcd1234ef",
        "title": "Docs MCP TOC sample (non-PHI)",
        "revisionId": "2",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                _paragraph(1, 17, H1 + "\n", "HEADING_1"),
                _paragraph(17, 23, H2 + "\n", "HEADING_2"),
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
