"""Text color and highlight compile to updateTextStyle RGB. Non-PHI samples only."""

from __future__ import annotations

import pytest

from ruvos_google_docs_mcp.blocks import (
    BlockError,
    build_cell_fill_requests,
    compile_text_run,
    utf16_len,
    validate_blocks,
)
from ruvos_google_docs_mcp.docs_client import (
    ALLOWED_BATCH_REQUESTS,
    apply_structured_body,
    validate_batch_requests,
)
from ruvos_google_docs_mcp.text_style import parse_rgb, update_text_style_request

NAVY = "#122949"
BLACK = "#000000"
HIGHLIGHT = "#FFF3B0"
PHRASE = "This phrase is highlighted"
BODY = f"Synthetic note. {PHRASE}. No patient data."

COLOR_SAMPLE = [
    {"type": "heading", "level": 1, "text": "Docs MCP color sample", "color": NAVY},
    {
        "type": "paragraph",
        "text": BODY,
        "color": BLACK,
        "spans": [{"text": PHRASE, "backgroundColor": HIGHLIGHT}],
    },
]


def test_update_text_style_already_allowlisted() -> None:
    assert "updateTextStyle" in ALLOWED_BATCH_REQUESTS
    cleaned = validate_batch_requests(
        [
            {
                "updateTextStyle": {
                    "range": {"startIndex": 1, "endIndex": 20},
                    "textStyle": {
                        "foregroundColor": {
                            "color": {
                                "rgbColor": {"red": 0.05, "green": 0.2, "blue": 0.45}
                            }
                        }
                    },
                    "fields": "foregroundColor",
                }
            }
        ]
    )
    rgb = cleaned[0]["updateTextStyle"]["textStyle"]["foregroundColor"]["color"]["rgbColor"]
    assert rgb == {"red": 0.05, "green": 0.2, "blue": 0.45}


def test_soft_prove_navy_heading_black_body_one_highlighted_phrase() -> None:
    blocks = validate_blocks(COLOR_SAMPLE)
    requests, _inserted, _plan = compile_text_run(blocks, insert_at=1)
    styles = [request["updateTextStyle"] for request in requests if "updateTextStyle" in request]
    assert len(styles) == 3

    heading = "Docs MCP color sample"
    heading_end = 1 + utf16_len(heading)
    assert styles[0] == update_text_style_request(
        1, heading_end, color=NAVY
    )["updateTextStyle"]
    assert styles[0]["fields"] == "foregroundColor"
    assert styles[0]["textStyle"]["foregroundColor"]["color"]["rgbColor"] == parse_rgb(
        NAVY, label="navy"
    )
    assert styles[0]["range"]["endIndex"] - styles[0]["range"]["startIndex"] == utf16_len(heading)

    body_start = 1 + utf16_len(heading + "\n")
    body_end = body_start + utf16_len(BODY)
    assert styles[1] == update_text_style_request(
        body_start, body_end, color=BLACK
    )["updateTextStyle"]
    assert styles[1]["textStyle"]["foregroundColor"]["color"]["rgbColor"] == {
        "red": 0.0,
        "green": 0.0,
        "blue": 0.0,
    }
    assert styles[1]["range"]["endIndex"] == body_end
    assert body_end < body_start + utf16_len(BODY + "\n")

    phrase_start = body_start + utf16_len(BODY[: BODY.find(PHRASE)])
    phrase_end = phrase_start + utf16_len(PHRASE)
    assert styles[2] == update_text_style_request(
        phrase_start, phrase_end, background_color=HIGHLIGHT
    )["updateTextStyle"]
    assert styles[2]["fields"] == "backgroundColor"
    assert "foregroundColor" not in styles[2]["textStyle"]
    assert body_start <= phrase_start < phrase_end <= body_end
    assert "Synthetic note" not in PHRASE


def test_phrase_index_uses_utf16_when_emoji_precedes_it() -> None:
    text = "A😀 Highlighted"
    blocks = validate_blocks(
        [
            {
                "type": "paragraph",
                "text": text,
                "spans": [{"text": "Highlighted", "backgroundColor": HIGHLIGHT}],
            }
        ]
    )
    requests, _inserted, _plan = compile_text_run(blocks, insert_at=1)
    highlight = next(
        request["updateTextStyle"] for request in requests if "updateTextStyle" in request
    )
    prefix = "A😀 "
    assert utf16_len(prefix) == 4
    assert len(prefix) == 3
    assert highlight["range"] == {
        "startIndex": 1 + utf16_len(prefix),
        "endIndex": 1 + utf16_len(prefix) + utf16_len("Highlighted"),
    }


def test_highlight_alias_and_list_item_and_table_cell() -> None:
    blocks = validate_blocks(
        [
            {"type": "paragraph", "text": "See this", "highlight": HIGHLIGHT},
            {
                "type": "bullets",
                "items": [{"text": "Navy item", "color": NAVY}, "Plain"],
            },
            {
                "type": "table",
                "header": True,
                "rows": [
                    [{"text": "Check", "backgroundColor": HIGHLIGHT}, "Result"],
                    ["Follow-up", "Pending"],
                ],
            },
        ]
    )
    assert blocks[0]["backgroundColor"] == parse_rgb(HIGHLIGHT, label="highlight")
    assert blocks[0]["color"] is None
    requests, _inserted, _plan = compile_text_run(blocks[:2], insert_at=1)
    paints = [request["updateTextStyle"] for request in requests if "updateTextStyle" in request]
    assert paints[0]["fields"] == "backgroundColor"
    assert paints[0]["range"]["endIndex"] - paints[0]["range"]["startIndex"] == utf16_len("See this")
    navy_item = paints[1]
    assert navy_item["fields"] == "foregroundColor"
    assert navy_item["range"]["endIndex"] - navy_item["range"]["startIndex"] == utf16_len(
        "Navy item"
    )
    plain_start = navy_item["range"]["endIndex"] + 1
    assert all(style["range"]["startIndex"] != plain_start for style in paints)

    table = {
        "startIndex": 5,
        "table": {
            "tableRows": [
                {"tableCells": [_cell(10), _cell(12)]},
                {"tableCells": [_cell(16), _cell(18)]},
            ]
        },
    }
    fill = build_cell_fill_requests(table, blocks[2]["rows"], header=True)
    header_styles = [
        request["updateTextStyle"]
        for request in fill
        if "updateTextStyle" in request and request["updateTextStyle"]["range"]["startIndex"] == 10
    ]
    assert [style["fields"] for style in header_styles] == ["bold", "backgroundColor"]
    assert header_styles[0]["textStyle"]["bold"] is True
    assert header_styles[1]["textStyle"]["backgroundColor"]["color"]["rgbColor"] == parse_rgb(
        HIGHLIGHT, label="cell"
    )


def test_color_rejects_named_palette_byte_channels_and_bad_spans() -> None:
    with pytest.raises(BlockError, match="0 to 1"):
        validate_blocks([{"type": "heading", "level": 1, "text": "Title", "color": "navy"}])
    with pytest.raises(BlockError, match="0 to 1"):
        validate_blocks(
            [
                {
                    "type": "paragraph",
                    "text": "Body",
                    "color": {"red": 18, "green": 41, "blue": 73},
                }
            ]
        )
    with pytest.raises(BlockError, match="not both"):
        validate_blocks(
            [
                {
                    "type": "paragraph",
                    "text": "Body",
                    "backgroundColor": HIGHLIGHT,
                    "highlight": HIGHLIGHT,
                }
            ]
        )
    with pytest.raises(BlockError, match="not found"):
        validate_blocks(
            [
                {
                    "type": "paragraph",
                    "text": "Body stays plain",
                    "spans": [{"text": "missing", "backgroundColor": HIGHLIGHT}],
                }
            ]
        )
    with pytest.raises(BlockError, match="overlaps"):
        validate_blocks(
            [
                {
                    "type": "paragraph",
                    "text": "ababa",
                    "spans": [
                        {"text": "aba", "color": BLACK},
                        {"text": "bab", "backgroundColor": HIGHLIGHT},
                    ],
                }
            ]
        )
    with pytest.raises(BlockError, match="does not take spans"):
        validate_blocks(
            [
                {
                    "type": "table",
                    "rows": [[{"text": "A", "spans": [{"text": "A", "color": BLACK}]}]],
                }
            ]
        )
    with pytest.raises(BlockError, match="no text to style"):
        validate_blocks(
            [{"type": "table", "rows": [[{"text": "", "backgroundColor": HIGHLIGHT}]]}]
        )


@pytest.mark.asyncio
async def test_replace_body_batch_includes_compiled_colors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batches: list[list[dict]] = []

    async def fake_get(token: str, document_id: str, timeout: float = 30.0) -> dict:
        assert token == "user-token"
        assert document_id == "abcd1234ef"
        return {
            "documentId": document_id,
            "title": "Docs MCP color sample (non-PHI)",
            "revisionId": "1",
            "body": {"content": [{"endIndex": 1, "sectionBreak": {}}]},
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
        COLOR_SAMPLE,
        mode="replace",
    )

    compiled, _inserted, _plan = compile_text_run(validate_blocks(COLOR_SAMPLE), insert_at=1)
    assert batches[0] == compiled
    paints = [request for request in batches[0] if "updateTextStyle" in request]
    assert len(paints) == 3
    assert paints[0]["updateTextStyle"]["textStyle"]["foregroundColor"]["color"]["rgbColor"][
        "blue"
    ] == parse_rgb(NAVY, label="navy")["blue"]


def _cell(start: int) -> dict:
    return {
        "content": [
            {
                "startIndex": start,
                "endIndex": start + 1,
                "paragraph": {
                    "elements": [
                        {
                            "startIndex": start,
                            "endIndex": start + 1,
                            "textRun": {"content": "\n"},
                        }
                    ]
                },
            }
        ]
    }
