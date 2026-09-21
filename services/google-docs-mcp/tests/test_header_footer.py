"""Header/footer allowlist, first-page vs default text, and body-only outline."""

from __future__ import annotations

import pytest

from ruvos_google_docs_mcp.blocks import BlockError, summarize_document
from ruvos_google_docs_mcp.config import DRIVE_FILE_SCOPE, OAUTH_SCOPES
from ruvos_google_docs_mcp.docs_client import (
    DocsApiError,
    _GET_FIELDS,
    apply_header_footer,
    validate_batch_requests,
)
from ruvos_google_docs_mcp.headers import compile_segment_requests

DOC_ID = "abcd1234ef"
HEADER_TEXT = "Ruvos — Confidential"


def _empty_segment() -> dict:
    return {
        "content": [
            {
                "startIndex": 0,
                "endIndex": 1,
                "paragraph": {
                    "elements": [
                        {
                            "startIndex": 0,
                            "endIndex": 1,
                            "textRun": {"content": "\n"},
                        }
                    ]
                },
            }
        ]
    }


def _text_segment(text: str) -> dict:
    content = text if text.endswith("\n") else text + "\n"
    return {
        "content": [
            {
                "startIndex": 0,
                "endIndex": len(content),
                "paragraph": {
                    "elements": [
                        {
                            "startIndex": 0,
                            "endIndex": len(content),
                            "textRun": {"content": content},
                        }
                    ]
                },
            }
        ]
    }


class _DocState:
    def __init__(self) -> None:
        self.document_style: dict = {}
        self.headers: dict = {}
        self.footers: dict = {}
        self.batches: list[list[dict]] = []
        self.reveal_first_page = True

    def snapshot(self) -> dict:
        body = {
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
                                "textRun": {"content": "Body line\n"},
                            }
                        ]
                    },
                },
                {
                    "startIndex": 12,
                    "endIndex": 20,
                    "table": {
                        "rows": 1,
                        "columns": 1,
                        "tableRows": [
                            {
                                "tableCells": [
                                    {
                                        "content": [
                                            {
                                                "startIndex": 14,
                                                "endIndex": 19,
                                                "paragraph": {
                                                    "elements": [
                                                        {
                                                            "startIndex": 14,
                                                            "endIndex": 19,
                                                            "textRun": {"content": "Cell\n"},
                                                        }
                                                    ]
                                                },
                                            }
                                        ]
                                    }
                                ]
                            }
                        ],
                    },
                },
            ]
        }
        return {
            "documentId": DOC_ID,
            "title": "Docs MCP sample (non-PHI)",
            "documentStyle": dict(self.document_style),
            "headers": self.headers,
            "footers": self.footers,
            "body": body,
        }

    async def get(self, token: str, document_id: str, timeout: float = 30.0, fields: str | None = None) -> dict:
        assert token == "user-token"
        assert document_id == DOC_ID
        assert fields is None or "body" in fields
        return self.snapshot()

    async def batch(self, token: str, document_id: str, requests: list[dict], timeout: float = 30.0) -> dict:
        assert token == "user-token"
        self.batches.append(requests)
        replies: list[dict] = []
        for request in requests:
            key = next(iter(request))
            if key == "createHeader":
                assert request["createHeader"]["type"] == "DEFAULT"
                self.document_style["defaultHeaderId"] = "kix.header"
                self.headers["kix.header"] = _empty_segment()
                replies.append({"createHeader": {"headerId": "kix.header"}})
            elif key == "createFooter":
                assert request["createFooter"]["type"] == "DEFAULT"
                self.document_style["defaultFooterId"] = "kix.footer"
                self.footers["kix.footer"] = _empty_segment()
                replies.append({"createFooter": {"footerId": "kix.footer"}})
            elif key == "updateDocumentStyle":
                enabled = request["updateDocumentStyle"]["documentStyle"]["useFirstPageHeaderFooter"]
                self.document_style["useFirstPageHeaderFooter"] = enabled
                if enabled and self.reveal_first_page:
                    if "defaultHeaderId" in self.document_style:
                        self.document_style["firstPageHeaderId"] = "kix.headerFirst"
                        self.headers.setdefault("kix.headerFirst", _empty_segment())
                    if "defaultFooterId" in self.document_style:
                        self.document_style["firstPageFooterId"] = "kix.footerFirst"
                        self.footers.setdefault("kix.footerFirst", _empty_segment())
                elif not enabled:
                    self.document_style.pop("firstPageHeaderId", None)
                    self.document_style.pop("firstPageFooterId", None)
                replies.append({})
            else:
                replies.append({})
        return {"replies": replies}


def _patch(monkeypatch: pytest.MonkeyPatch, state: _DocState) -> None:
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.get_document",
        state.get,
    )
    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.batch_update_document",
        state.batch,
    )


def test_batch_requests_allow_header_footer_segment_edits() -> None:
    cleaned = validate_batch_requests(
        [
            {"createHeader": {"type": "DEFAULT"}},
            {"createFooter": {"type": "DEFAULT"}},
            {
                "insertText": {
                    "location": {"segmentId": "kix.header", "index": 0},
                    "text": HEADER_TEXT,
                }
            },
            {
                "updateParagraphStyle": {
                    "range": {
                        "segmentId": "kix.footer",
                        "startIndex": 0,
                        "endIndex": 1,
                    },
                    "paragraphStyle": {"alignment": "END"},
                    "fields": "alignment",
                }
            },
        ]
    )
    assert [next(iter(request)) for request in cleaned] == [
        "createHeader",
        "createFooter",
        "insertText",
        "updateParagraphStyle",
    ]
    with pytest.raises(BlockError, match="Word"):
        validate_batch_requests([{"uploadFile": {"mimeType": "application/vnd.openxmlformats"}}])


def test_get_doc_field_mask_skips_headers_and_footers() -> None:
    assert "headers" not in _GET_FIELDS
    assert "footers" not in _GET_FIELDS
    assert "body" in _GET_FIELDS
    assert DRIVE_FILE_SCOPE in OAUTH_SCOPES
    assert "https://www.googleapis.com/auth/drive" not in OAUTH_SCOPES


def test_outline_skips_header_and_keeps_body_table() -> None:
    document = {
        "documentId": DOC_ID,
        "title": "Docs MCP sample (non-PHI)",
        "revisionId": "1",
        "headers": {"kix.header": _text_segment(HEADER_TEXT)},
        "footers": {"kix.footer": _text_segment("1")},
        "body": {
            "content": [
                {"endIndex": 1, "sectionBreak": {}},
                {
                    "startIndex": 1,
                    "endIndex": 10,
                    "paragraph": {
                        "elements": [
                            {
                                "startIndex": 1,
                                "endIndex": 10,
                                "textRun": {"content": "Visible\n"},
                            }
                        ]
                    },
                },
                {
                    "startIndex": 10,
                    "endIndex": 16,
                    "table": {
                        "rows": 1,
                        "columns": 1,
                        "tableRows": [
                            {
                                "tableCells": [
                                    {
                                        "content": [
                                            {
                                                "startIndex": 12,
                                                "endIndex": 15,
                                                "paragraph": {
                                                    "elements": [
                                                        {
                                                            "startIndex": 12,
                                                            "endIndex": 15,
                                                            "textRun": {"content": "Ok\n"},
                                                        }
                                                    ]
                                                },
                                            }
                                        ]
                                    }
                                ]
                            }
                        ],
                    },
                },
            ]
        },
    }
    summary = summarize_document(document)
    assert summary["outlineScope"] == "body"
    assert "header" in summary["outlineNote"].lower()
    assert HEADER_TEXT not in summary["text"]
    assert summary["outline"][0]["text"] == "Visible"
    assert summary["outline"][1]["type"] == "table"
    assert summary["outline"][1]["rows"] == [["Ok"]]


def test_compile_keeps_existing_page_number_field() -> None:
    segment = {
        "content": [
            {
                "endIndex": 7,
                "paragraph": {
                    "elements": [
                        {
                            "startIndex": 0,
                            "endIndex": 5,
                            "textRun": {"content": "Page "},
                        },
                        {
                            "startIndex": 5,
                            "endIndex": 6,
                            "autoText": {"type": "PAGE_NUMBER"},
                        },
                        {
                            "startIndex": 6,
                            "endIndex": 7,
                            "textRun": {"content": "\n"},
                        },
                    ]
                },
            }
        ]
    }
    requests, live = compile_segment_requests(
        "kix.footer",
        segment,
        "Ref ",
        page_number=True,
    )
    assert live is True
    deletes = [request["deleteContentRange"]["range"] for request in requests if "deleteContentRange" in request]
    assert deletes == [{"segmentId": "kix.footer", "startIndex": 0, "endIndex": 5}]
    insert = next(request["insertText"] for request in requests if "insertText" in request)
    assert insert["location"] == {"segmentId": "kix.footer", "index": 0}
    assert insert["text"] == "Ref "
    style = next(request["updateParagraphStyle"] for request in requests if "updateParagraphStyle" in request)
    assert style["range"]["segmentId"] == "kix.footer"
    assert style["paragraphStyle"]["alignment"] == "END"


def test_slot_rejects_file_handoff() -> None:
    with pytest.raises(BlockError, match="not a deliverable"):
        normalize_for_test({"type": "html", "default": "<p>hi</p>"})


def normalize_for_test(header: dict) -> None:
    from ruvos_google_docs_mcp.headers import normalize_header_footer

    normalize_header_footer(header, None)


@pytest.mark.asyncio
async def test_default_header_text_and_footer_page_number_leave_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _DocState()
    _patch(monkeypatch, state)

    result = await apply_header_footer(
        "user-token",
        DOC_ID,
        header={"default": HEADER_TEXT},
        footer={"page_number": True},
    )

    assert result["documentId"] == DOC_ID
    assert result["header"]["defaultText"] == HEADER_TEXT
    assert result["header"]["defaultSegmentId"] == "kix.header"
    assert result["footer"]["pageNumber"]["requested"] is True
    assert result["footer"]["pageNumber"]["liveField"] is False
    assert result["footer"]["pageNumber"]["segmentId"] == "kix.footer"
    assert "body only" in result["message"]

    keys = [next(iter(request)) for batch in state.batches for request in batch]
    assert keys == ["createHeader", "createFooter", "insertText", "updateParagraphStyle"]
    insert = next(request for batch in state.batches for request in batch if "insertText" in request)
    assert insert["insertText"]["text"] == HEADER_TEXT
    assert insert["insertText"]["location"]["index"] == 0
    assert insert["insertText"]["location"]["segmentId"] == "kix.header"
    style = next(
        request for batch in state.batches for request in batch if "updateParagraphStyle" in request
    )
    assert style["updateParagraphStyle"]["range"]["segmentId"] == "kix.footer"
    assert _body_untouched(state.batches)


@pytest.mark.asyncio
async def test_replaces_existing_default_header(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _DocState()
    state.document_style["defaultHeaderId"] = "kix.header"
    state.headers["kix.header"] = _text_segment("Old")
    _patch(monkeypatch, state)

    await apply_header_footer(
        "user-token",
        DOC_ID,
        header={"default": HEADER_TEXT},
        footer=None,
    )

    keys = [next(iter(request)) for batch in state.batches for request in batch]
    assert "createHeader" not in keys
    delete = next(
        request for batch in state.batches for request in batch if "deleteContentRange" in request
    )
    assert delete["deleteContentRange"]["range"] == {
        "segmentId": "kix.header",
        "startIndex": 0,
        "endIndex": 3,
    }


@pytest.mark.asyncio
async def test_first_page_header_uses_first_page_segment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _DocState()
    _patch(monkeypatch, state)

    result = await apply_header_footer(
        "user-token",
        DOC_ID,
        header={"default": HEADER_TEXT, "first_page": "Cover"},
        footer=None,
    )

    assert result["header"]["defaultSegmentId"] == "kix.header"
    assert result["header"]["defaultText"] == HEADER_TEXT
    assert result["header"]["firstPageSegmentId"] == "kix.headerFirst"
    assert result["header"]["firstPageText"] == "Cover"
    inserts = [
        request["insertText"]
        for batch in state.batches
        for request in batch
        if "insertText" in request
    ]
    by_segment = {item["location"]["segmentId"]: item["text"] for item in inserts}
    assert by_segment == {"kix.header": HEADER_TEXT, "kix.headerFirst": "Cover"}
    assert any("updateDocumentStyle" in request for batch in state.batches for request in batch)


@pytest.mark.asyncio
async def test_missing_first_page_id_reports_api_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _DocState()
    state.reveal_first_page = False
    _patch(monkeypatch, state)

    with pytest.raises(DocsApiError, match="first-page header id"):
        await apply_header_footer(
            "user-token",
            DOC_ID,
            header={"first_page": "Cover"},
            footer=None,
        )

    inserts = [
        request["insertText"]["location"]["segmentId"]
        for batch in state.batches
        for request in batch
        if "insertText" in request
    ]
    assert inserts == []
    style_updates = [
        request["updateDocumentStyle"]["documentStyle"]["useFirstPageHeaderFooter"]
        for batch in state.batches
        for request in batch
        if "updateDocumentStyle" in request
    ]
    assert style_updates == [True, False, True]


def _body_untouched(batches: list[list[dict]]) -> bool:
    for batch in batches:
        for request in batch:
            key = next(iter(request))
            if key in {"insertTable", "deleteContentRange", "insertText", "updateParagraphStyle"}:
                if key == "insertTable":
                    return False
                payload = request[key]
                location = payload.get("location") or payload.get("range") or {}
                if not location.get("segmentId"):
                    return False
    return True
