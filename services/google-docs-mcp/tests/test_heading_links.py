"""In-Doc heading links, and fail-closed bookmarks.

documents.batchUpdate can set updateTextStyle link.heading to a headingId
Docs already assigned. It cannot create a bookmark. createNamedRange is not
a jump target. paragraphStyle.headingId is read-only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ruvos_google_docs_mcp.blocks import (
    NATIVE_BOOKMARK_ERROR,
    BlockError,
    compile_text_run,
    heading_link_requests,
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
    GET_DOC_DESCRIPTION,
    REPLACE_BODY_DESCRIPTION,
)

H1 = "Docs MCP heading link sample"
H2 = "Scope"
NOTE = "Synthetic note. Jump to Scope. No patient data."
HEADING_ID_H1 = "h.overview1"
HEADING_ID_H2 = "h.scope2"
_PACKAGE = Path(__file__).resolve().parents[1] / "ruvos_google_docs_mcp"
_PLUGIN_README = (
    Path(__file__).resolve().parents[3] / "plugins" / "ruvos-google-docs" / "README.md"
)
_SERVICE_README = Path(__file__).resolve().parents[1] / "README.md"

SAMPLE_BLOCKS = [
    {"type": "heading", "level": 1, "text": H1, "anchor": "overview"},
    {"type": "heading", "level": 2, "text": H2, "anchor": "scope"},
    {
        "type": "paragraph",
        "text": NOTE,
        "links": [{"text": "Scope", "heading": "scope"}],
    },
]


def _paragraph(
    start: int,
    end: int,
    content: str,
    named_style: str,
    *,
    heading_id: str | None = None,
    link_text: str | None = None,
    link_heading_id: str | None = None,
) -> dict:
    style: dict = {"namedStyleType": named_style}
    if heading_id:
        style["headingId"] = heading_id
    if link_text and link_heading_id:
        prefix = content[: content.find(link_text)]
        linked_end = start + utf16_len(prefix) + utf16_len(link_text)
        elements = []
        if prefix:
            elements.append(
                {
                    "startIndex": start,
                    "endIndex": start + utf16_len(prefix),
                    "textRun": {"content": prefix},
                }
            )
        elements.append(
            {
                "startIndex": linked_end - utf16_len(link_text),
                "endIndex": linked_end,
                "textRun": {
                    "content": link_text,
                    "textStyle": {"link": {"heading": {"id": link_heading_id}}},
                },
            }
        )
        rest_start = linked_end
        rest = content[len(prefix) + len(link_text) :]
        elements.append(
            {
                "startIndex": rest_start,
                "endIndex": end,
                "textRun": {"content": rest},
            }
        )
    else:
        elements = [
            {"startIndex": start, "endIndex": end, "textRun": {"content": content}}
        ]
    return {
        "startIndex": start,
        "endIndex": end,
        "paragraph": {"elements": elements, "paragraphStyle": style},
    }


def _sample_indexes() -> dict[str, int]:
    h1_start = 1
    h2_start = h1_start + utf16_len(H1 + "\n")
    note_start = h2_start + utf16_len(H2 + "\n")
    prefix = NOTE[: NOTE.find("Scope")]
    link_start = note_start + utf16_len(prefix)
    link_end = link_start + utf16_len("Scope")
    note_end = note_start + utf16_len(NOTE + "\n")
    return {
        "h1_start": h1_start,
        "h2_start": h2_start,
        "note_start": note_start,
        "link_start": link_start,
        "link_end": link_end,
        "note_end": note_end,
    }


def _written_document(*, with_link: bool) -> dict:
    indexes = _sample_indexes()
    return {
        "documentId": "abcd1234ef",
        "title": "Docs MCP heading link sample (non-PHI)",
        "revisionId": "2" if with_link else "1",
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                _paragraph(
                    indexes["h1_start"],
                    indexes["h2_start"],
                    H1 + "\n",
                    "HEADING_1",
                    heading_id=HEADING_ID_H1,
                ),
                _paragraph(
                    indexes["h2_start"],
                    indexes["note_start"],
                    H2 + "\n",
                    "HEADING_2",
                    heading_id=HEADING_ID_H2,
                ),
                _paragraph(
                    indexes["note_start"],
                    indexes["note_end"],
                    NOTE + "\n",
                    "NORMAL_TEXT",
                    link_text="Scope" if with_link else None,
                    link_heading_id=HEADING_ID_H2 if with_link else None,
                ),
            ]
        },
    }


def test_bookmark_requests_are_not_allowlisted() -> None:
    assert "createBookmark" not in ALLOWED_BATCH_REQUESTS
    assert "insertBookmark" not in ALLOWED_BATCH_REQUESTS
    assert "createNamedRange" not in ALLOWED_BATCH_REQUESTS
    assert "updateTextStyle" in ALLOWED_BATCH_REQUESTS
    assert "insertPageBreak" in ALLOWED_BATCH_REQUESTS
    assert "insertTableOfContents" not in ALLOWED_BATCH_REQUESTS
    assert "insertHorizontalRule" not in ALLOWED_BATCH_REQUESTS
    assert OAUTH_SCOPES == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        DOCUMENTS_SCOPE,
        DRIVE_FILE_SCOPE,
    )
    assert "https://www.googleapis.com/auth/drive" not in OAUTH_SCOPES
    for key in ("createBookmark", "insertBookmark", "createNamedRange"):
        with pytest.raises(BlockError, match="cannot insert a bookmark") as caught:
            validate_batch_requests([{key: {"location": {"index": 1}}}])
        assert str(caught.value) == NATIVE_BOOKMARK_ERROR
        assert "Insert → Bookmark" in str(caught.value)
        assert "createNamedRange is not a bookmark" in str(caught.value)


def test_bookmark_blocks_fail_closed_before_any_request() -> None:
    for block_type in (
        "bookmark",
        "insert_bookmark",
        "create_bookmark",
        "heading_bookmark",
        "named_range",
        "create_named_range",
    ):
        with pytest.raises(BlockError, match="cannot insert a bookmark") as caught:
            validate_blocks(
                [
                    {"type": "heading", "level": 1, "text": H1},
                    {"type": block_type, "text": H1},
                ]
            )
        assert str(caught.value) == NATIVE_BOOKMARK_ERROR


def test_bookmark_field_on_a_heading_fails_closed() -> None:
    with pytest.raises(BlockError, match="cannot insert a bookmark"):
        validate_blocks(
            [{"type": "heading", "level": 1, "text": H1, "bookmarkId": "kix.fake"}]
        )
    with pytest.raises(BlockError, match="cannot insert a bookmark"):
        validate_blocks(
            [
                {
                    "type": "paragraph",
                    "text": "Jump",
                    "links": [{"text": "Jump", "bookmarkId": "kix.fake"}],
                }
            ]
        )


def test_source_never_builds_a_bookmark_or_named_range_request() -> None:
    for path in _PACKAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert '{"createBookmark"' not in text
        assert "{'createBookmark'" not in text
        assert '{"insertBookmark"' not in text
        assert '{"createNamedRange"' not in text
        assert "{'createNamedRange'" not in text


def test_anchor_link_compiles_without_a_heading_id() -> None:
    blocks = validate_blocks(SAMPLE_BLOCKS)
    requests, _inserted, plan = compile_text_run(blocks, insert_at=1)
    indexes = _sample_indexes()
    assert all("link" not in request.get("updateTextStyle", {}).get("textStyle", {}) for request in requests)
    assert [anchor.name for anchor in plan.anchors] == ["overview", "scope"]
    assert plan.anchors[0].start_index == indexes["h1_start"]
    assert plan.anchors[1].start_index == indexes["h2_start"]
    assert plan.links == (
        type(plan.links[0])(indexes["link_start"], indexes["link_end"], "scope"),
    )
    styles = [req["updateParagraphStyle"] for req in requests if "updateParagraphStyle" in req]
    assert styles[0]["paragraphStyle"]["namedStyleType"] == "HEADING_1"
    assert styles[1]["paragraphStyle"]["namedStyleType"] == "HEADING_2"
    assert "insertPageBreak" not in {next(iter(req)) for req in requests}


def test_known_heading_id_is_in_the_text_batch() -> None:
    blocks = validate_blocks(
        [
            {
                "type": "paragraph",
                "text": "Jump to Scope now.",
                "links": [{"text": "Scope", "headingId": HEADING_ID_H2}],
            }
        ]
    )
    requests, _inserted, plan = compile_text_run(blocks, insert_at=1)
    assert plan.links == ()
    link = next(req["updateTextStyle"] for req in requests if "updateTextStyle" in req)
    assert link["fields"] == "link"
    assert link["textStyle"] == {"link": {"heading": {"id": HEADING_ID_H2}}}
    assert "bookmark" not in link["textStyle"]["link"]
    assert "url" not in link["textStyle"]["link"]
    prefix = utf16_len("Jump to ")
    assert link["range"] == {"startIndex": 1 + prefix, "endIndex": 1 + prefix + utf16_len("Scope")}


def test_page_break_shifts_the_heading_anchor_and_the_link() -> None:
    before = "Synthetic note on page 1. No patient data."
    blocks = validate_blocks(
        [
            {"type": "paragraph", "text": before},
            {"type": "page_break"},
            {"type": "heading", "level": 2, "text": H2, "anchor": "scope"},
            {
                "type": "paragraph",
                "text": "Jump to Scope.",
                "links": [{"text": "Scope", "heading": "scope"}],
            },
        ]
    )
    _requests, _inserted, plan = compile_text_run(blocks, insert_at=1)
    shifted = 1 + utf16_len(before + "\n") + 2
    assert plan.anchors == (type(plan.anchors[0])("scope", shifted),)
    link_start = shifted + utf16_len(H2 + "\n") + utf16_len("Jump to ")
    assert plan.links[0].start_index == link_start
    assert plan.links[0].end_index == link_start + utf16_len("Scope")


def test_heading_link_requests_use_the_id_docs_returned() -> None:
    blocks = validate_blocks(SAMPLE_BLOCKS)
    _requests, _inserted, plan = compile_text_run(blocks, insert_at=1)
    built = heading_link_requests(_written_document(with_link=False), plan.anchors, plan.links)
    assert built == [
        {
            "updateTextStyle": {
                "range": {
                    "startIndex": _sample_indexes()["link_start"],
                    "endIndex": _sample_indexes()["link_end"],
                },
                "textStyle": {"link": {"heading": {"id": HEADING_ID_H2}}},
                "fields": "link",
            }
        }
    ]


def test_missing_heading_id_does_not_invent_one() -> None:
    blocks = validate_blocks(SAMPLE_BLOCKS)
    _requests, _inserted, plan = compile_text_run(blocks, insert_at=1)
    document = _written_document(with_link=False)
    document["body"]["content"][2]["paragraph"]["paragraphStyle"].pop("headingId")
    with pytest.raises(BlockError, match="did not assign a headingId") as caught:
        heading_link_requests(document, plan.anchors, plan.links)
    assert "Refusing to invent" in str(caught.value)


def test_unknown_anchor_and_url_fail_before_a_request() -> None:
    with pytest.raises(BlockError, match="does not match an anchor"):
        validate_blocks(
            [
                {"type": "heading", "level": 1, "text": H1, "anchor": "overview"},
                {
                    "type": "paragraph",
                    "text": "Jump to Scope.",
                    "links": [{"text": "Scope", "heading": "missing"}],
                },
            ]
        )
    with pytest.raises(BlockError, match="does not take a URL"):
        validate_blocks(
            [
                {
                    "type": "paragraph",
                    "text": "Docs",
                    "links": [{"text": "Docs", "url": "https://example.com"}],
                }
            ]
        )
    with pytest.raises(BlockError, match="only valid on a heading"):
        validate_blocks([{"type": "paragraph", "text": H2, "anchor": "scope"}])


def test_outline_reads_heading_id_and_heading_link() -> None:
    summary = summarize_document(_written_document(with_link=True))
    assert summary["outline"][0]["headingId"] == HEADING_ID_H1
    assert summary["outline"][1] == {
        "type": "heading",
        "level": 2,
        "text": H2,
        "headingId": HEADING_ID_H2,
    }
    assert summary["outline"][2]["headingLinks"] == [
        {"text": "Scope", "headingId": HEADING_ID_H2}
    ]
    assert "bookmark" not in summary["outline"][2]


def test_tool_copy_points_at_heading_links_and_doc_ui_bookmarks() -> None:
    for description in (
        CREATE_DOC_DESCRIPTION,
        REPLACE_BODY_DESCRIPTION,
        BATCH_UPDATE_DOC_DESCRIPTION,
    ):
        assert "Insert → Bookmark" in description
        assert "createNamedRange is not" in description or "named range is not" in description
        assert "createBookmark builds" not in description
        assert "createNamedRange is allowlisted" not in description
    assert "link.heading" in REPLACE_BODY_DESCRIPTION
    assert "headingId" in GET_DOC_DESCRIPTION
    assert "insertPageBreak" in REPLACE_BODY_DESCRIPTION
    assert "Insert → Table of contents" in CREATE_DOC_DESCRIPTION
    assert "Insert → Horizontal line" in CREATE_DOC_DESCRIPTION


def test_readmes_document_heading_links_and_fail_closed_bookmarks() -> None:
    plugin = _PLUGIN_README.read_text(encoding="utf-8")
    service = _SERVICE_README.read_text(encoding="utf-8")
    for text in (plugin, service):
        assert "Google Docs API cannot insert a bookmark" in text
        assert "Insert → Bookmark" in text
        assert "createNamedRange" in text
        assert "link.heading" in text
        assert "headingId is read-only" in text or "headingId` is read-only" in text
        assert "No new OAuth scope" in text
        assert "is allowlisted" not in text
    assert "Docs MCP heading link sample (non-PHI)" in plugin
    assert '"anchor": "scope"' in plugin
    assert "Jump to Scope" in plugin
    assert "page_break" in plugin
    assert "Insert → Table of contents" in plugin
    assert "Insert → Horizontal line" in plugin


@pytest.mark.asyncio
async def test_bookmark_block_does_not_call_the_docs_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_get(*_args, **_kwargs):
        raise AssertionError("bookmark must fail before documents.get")

    async def fail_batch(*_args, **_kwargs):
        raise AssertionError("bookmark must fail before documents.batchUpdate")

    monkeypatch.setattr("ruvos_google_docs_mcp.docs_client.get_document", fail_get)
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        fail_batch,
    )

    with pytest.raises(BlockError, match="cannot insert a bookmark") as caught:
        await apply_structured_body(
            "user-token",
            "abcd1234ef",
            [{"type": "bookmark", "text": H1}, {"type": "heading", "level": 1, "text": H1}],
            mode="replace",
        )
    assert str(caught.value) == NATIVE_BOOKMARK_ERROR


@pytest.mark.asyncio
async def test_replace_body_links_the_phrase_after_docs_assigns_heading_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []
    gets = {"n": 0}

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        assert token == "user-token"
        assert document_id == "abcd1234ef"
        gets["n"] += 1
        if gets["n"] == 1:
            return {
                "documentId": document_id,
                "title": "Docs MCP heading link sample (non-PHI)",
                "revisionId": "0",
                "body": {
                    "content": [
                        {"endIndex": 1, "sectionBreak": {}},
                        _paragraph(1, 2, "\n", "NORMAL_TEXT"),
                    ]
                },
            }
        return _written_document(with_link=gets["n"] >= 3)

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
        SAMPLE_BLOCKS,
        mode="replace",
    )

    assert len(batches) == 2
    text_batch = batches[0]
    assert all("createNamedRange" not in request for request in text_batch)
    assert all("createBookmark" not in request for request in text_batch)
    assert all(
        "link" not in request.get("updateTextStyle", {}).get("textStyle", {})
        for request in text_batch
    )
    assert batches[1] == [
        {
            "updateTextStyle": {
                "range": {
                    "startIndex": _sample_indexes()["link_start"],
                    "endIndex": _sample_indexes()["link_end"],
                },
                "textStyle": {"link": {"heading": {"id": HEADING_ID_H2}}},
                "fields": "link",
            }
        }
    ]
    assert summary["outline"][1]["headingId"] == HEADING_ID_H2
    assert summary["outline"][2]["headingLinks"] == [
        {"text": "Scope", "headingId": HEADING_ID_H2}
    ]


@pytest.mark.asyncio
async def test_known_heading_id_does_not_need_a_second_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        return {
            "documentId": document_id,
            "title": "Docs MCP heading link sample (non-PHI)",
            "revisionId": "1",
            "body": {
                "content": [
                    {"endIndex": 1, "sectionBreak": {}},
                    _paragraph(1, 2, "\n", "NORMAL_TEXT"),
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
            {
                "type": "paragraph",
                "text": "Jump to Scope.",
                "links": [{"text": "Scope", "headingId": HEADING_ID_H2}],
            }
        ],
        mode="replace",
    )

    assert len(batches) == 1
    assert batches[0][-1]["updateTextStyle"]["textStyle"]["link"]["heading"]["id"] == HEADING_ID_H2


@pytest.mark.asyncio
async def test_missing_heading_id_stops_before_a_fake_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        document = _written_document(with_link=False)
        for element in document["body"]["content"]:
            style = (element.get("paragraph") or {}).get("paragraphStyle")
            if isinstance(style, dict):
                style.pop("headingId", None)
        return document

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

    with pytest.raises(BlockError, match="did not assign a headingId"):
        await apply_structured_body(
            "user-token",
            "abcd1234ef",
            SAMPLE_BLOCKS,
            mode="replace",
        )

    assert len(batches) == 1
    assert all(
        "link" not in request.get("updateTextStyle", {}).get("textStyle", {})
        for request in batches[0]
    )
