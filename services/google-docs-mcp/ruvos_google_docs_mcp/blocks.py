"""Structured Google Doc blocks compiled to Docs API batchUpdate requests.

The deliverable is always a Google Doc edited in place. Callers pass headings,
paragraphs, lists, tables, and page breaks — not HTML, Word, or a markdown
file upload.

Optional ``color`` (foreground) and ``backgroundColor`` / ``highlight`` compile
to ``updateTextStyle`` RGB. Phrase ``spans`` are matched in the block text;
the compiler computes UTF-16 indexes.

A ``page_break`` block compiles to ``insertPageBreak``. The Docs API inserts
a page break and a following newline (two UTF-16 units). Later blocks start
after that newline.

A ``toc`` block fails closed. The Docs API has no ``batchUpdate`` field that
inserts a native table of contents. Headings are written here; the TOC is
Insert → Table of contents in the Doc UI.

A ``horizontal_rule`` block fails closed. The Docs API Request schema has no
``insertHorizontalRule`` field. ``HorizontalRule`` is only a paragraph element
that ``documents.get`` can return. The line is Insert → Horizontal line in
the Doc UI. There is no underscore run and no table-border substitute.

A bookmark block fails closed. Discovery has no ``createBookmark`` request.
``ParagraphStyle.headingId`` is read-only, and ``createNamedRange`` is not a
jump target. A heading ``anchor`` plus ``links[].heading`` is an in-Doc link:
after the write, ``documents.get`` supplies the heading id and a follow-up
``updateTextStyle`` sets ``link.heading``.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from ruvos_google_docs_mcp.config import (
    MAX_BLOCKS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    MAX_TEXT_CHARS,
)
from ruvos_google_docs_mcp.text_style import (
    TextStyleError,
    update_text_style_heading_link_request,
    update_text_style_request,
)

HEADING_STYLES = {
    1: "HEADING_1",
    2: "HEADING_2",
    3: "HEADING_3",
}

_TEXT_TYPES = {
    "heading": "heading",
    "paragraph": "paragraph",
    "bullets": "bullets",
    "bullet_list": "bullets",
    "numbered": "numbered",
    "numbered_list": "numbered",
}

_REJECTED_TYPES = {
    "html",
    "docx",
    "doc",
    "word",
    "markdown",
    "md",
    "file",
    "upload",
}

_BULLET_PRESETS = {
    "bullets": "BULLET_DISC_CIRCLE_SQUARE",
    "numbered": "NUMBERED_DECIMAL_ALPHA_ROMAN",
}

# insertPageBreak inserts a page-break element and the newline that follows it.
PAGE_BREAK_UTF16 = 2

_PAGE_BREAK_TYPES = {
    "page_break": "page_break",
    "pagebreak": "page_break",
    "page-break": "page_break",
    "page break": "page_break",
    "insert_page_break": "page_break",
    "insertpagebreak": "page_break",
}


class BlockError(ValueError):
    """Raised when structured blocks cannot be compiled to a Docs edit."""


# documents.batchUpdate rejects insertTableOfContents (HTTP 400, unknown name).
# Do not build that request. Do not invent a heading list that looks like a TOC.
NATIVE_TOC_ERROR = (
    "Google Docs API cannot insert a native TOC; use Doc UI "
    "Insert → Table of contents after headings are written via MCP."
)

_TOC_BLOCK_TYPES = frozenset(
    {
        "toc",
        "table_of_contents",
        "tableofcontents",
        "insert_toc",
    }
)

# documents.batchUpdate Request has insertPageBreak and no insertHorizontalRule.
# Discovery (docs.googleapis.com/$discovery/rest?version=v1) lists HorizontalRule
# only as a ParagraphElement. An unknown request name is HTTP 400, the same
# class of failure as insertTableOfContents. Do not build that request. Do not
# draw a fake rule with underscores or a table border. Apps Script
# Body.insertHorizontalRule is a different API and is not used.
NATIVE_HORIZONTAL_RULE_ERROR = (
    "Google Docs API cannot insert a horizontal rule. "
    "documents.batchUpdate has no insertHorizontalRule field "
    "(HTTP 400 unknown name, same class as insertTableOfContents). "
    "Use Doc UI Insert → Horizontal line. "
    "Do not substitute a line of underscores or a table border."
)

_HORIZONTAL_RULE_BLOCK_TYPES = frozenset(
    {
        "horizontal_rule",
        "hr",
        "horizontal-rule",
        "horizontal rule",
        "horizontalrule",
        "insert_horizontal_rule",
        "insert-horizontal-rule",
        "inserthorizontalrule",
    }
)

# documents.batchUpdate Request (discovery v1) has createNamedRange and no
# createBookmark / insertBookmark. Named ranges track indexes for later edits.
# They are not bookmarks and the Doc UI cannot jump to them. headingId is
# assigned by Docs when the paragraph style is a heading, and it is read-only.
NATIVE_BOOKMARK_ERROR = (
    "Google Docs API cannot insert a bookmark. "
    "documents.batchUpdate has no createBookmark or insertBookmark field "
    "(discovery docs.googleapis.com/$discovery/rest?version=v1). "
    "createNamedRange is not a bookmark and is not a jump target. "
    "ParagraphStyle.headingId is read-only. "
    "Use Doc UI Insert → Bookmark for a bookmark. "
    "To jump to a heading, set anchor on the heading and links[].heading "
    "on the text. That writes updateTextStyle link.heading after Docs assigns "
    "the heading id."
)

_BOOKMARK_BLOCK_TYPES = frozenset(
    {
        "bookmark",
        "bookmarks",
        "insert_bookmark",
        "insert-bookmark",
        "insert bookmark",
        "create_bookmark",
        "create-bookmark",
        "heading_bookmark",
        "heading-bookmark",
        "named_range",
        "named-range",
        "named range",
        "create_named_range",
        "create-named-range",
    }
)

BOOKMARK_REQUEST_KEYS = frozenset(
    {
        "createBookmark",
        "insertBookmark",
        "addBookmark",
        "createNamedRange",
        "deleteNamedRange",
        "replaceNamedRangeContent",
    }
)

# Caller name on a heading in this blocks list. Not a Docs bookmark id.
_ANCHOR_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
# paragraphStyle.headingId from documents.get. Passed through, never minted here.
_HEADING_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,256}$")

_HEADING_STYLE_NAMES = frozenset(HEADING_STYLES.values())


class HeadingAnchor(NamedTuple):
    """A heading written in this call, located by its paragraph start index."""

    name: str
    start_index: int


class HeadingLinkSpan(NamedTuple):
    """A text range that should jump to ``anchor`` once Docs assigns the id."""

    start_index: int
    end_index: int
    anchor: str


class TextRunPlan(NamedTuple):
    """Heading anchors and in-Doc links for one compiled text run."""

    anchors: tuple[HeadingAnchor, ...]
    links: tuple[HeadingLinkSpan, ...]


_NO_HEADING_LINKS = TextRunPlan(anchors=(), links=())


def utf16_len(text: str) -> int:
    """Docs API indexes count UTF-16 code units, not Python code points."""
    return len(text.encode("utf-16-le")) // 2


def validate_blocks(blocks: Any) -> list[dict[str, Any]]:
    """Normalize agent blocks into the compiler's canonical shape."""
    if not isinstance(blocks, list) or not blocks:
        raise BlockError("blocks must be a non-empty list.")
    if len(blocks) > MAX_BLOCKS:
        raise BlockError(f"blocks exceeds the limit of {MAX_BLOCKS}.")

    normalized: list[dict[str, Any]] = []
    total_chars = 0
    for index, raw in enumerate(blocks):
        if not isinstance(raw, dict):
            raise BlockError(f"blocks[{index}] must be an object.")
        block_type = raw.get("type")
        if not isinstance(block_type, str):
            raise BlockError(f"blocks[{index}].type is required.")
        key = block_type.strip().lower()
        if key in _REJECTED_TYPES:
            raise BlockError(
                "HTML, Word/.docx, and raw markdown are not a deliverable. "
                "Pass structured blocks (heading, paragraph, bullets, numbered, table, "
                "page_break) so documents.batchUpdate edits the Google Doc in place."
            )
        if key in _TOC_BLOCK_TYPES:
            raise BlockError(NATIVE_TOC_ERROR)
        if key in _HORIZONTAL_RULE_BLOCK_TYPES:
            raise BlockError(NATIVE_HORIZONTAL_RULE_ERROR)
        if key in _BOOKMARK_BLOCK_TYPES:
            raise BlockError(NATIVE_BOOKMARK_ERROR)
        _reject_fake_bookmark_fields(raw, index)
        if key in _PAGE_BREAK_TYPES:
            _reject_page_break_payload(raw, index)
            normalized.append({"type": "page_break"})
            continue
        canonical = _TEXT_TYPES.get(key)
        if canonical is None and key != "table":
            raise BlockError(
                f"blocks[{index}].type '{block_type}' is not supported. "
                "Use heading, paragraph, bullets, numbered, table, or page_break."
            )
        if key == "table":
            table = _normalize_table(raw, index)
            total_chars += sum(
                utf16_len(_plain_text(cell)) for row in table["rows"] for cell in row
            )
            normalized.append(table)
            continue

        if canonical == "heading":
            level = _heading_level(raw.get("level", raw.get("headingLevel")), index)
            anchor = _normalize_anchor(raw.get("anchor"), index)
            styled = _normalize_styled(
                raw,
                label=f"blocks[{index}]",
                allow_empty=False,
                allow_spans=True,
                allow_links=True,
            )
            total_chars += utf16_len(styled["text"])
            normalized.append(
                {"type": "heading", "level": level, "anchor": anchor, **styled}
            )
        elif canonical == "paragraph":
            if raw.get("anchor") not in (None, ""):
                raise BlockError(
                    f"blocks[{index}].anchor is only valid on a heading. "
                    "Docs assigns headingId only for a heading paragraph."
                )
            styled = _normalize_styled(
                raw,
                label=f"blocks[{index}]",
                allow_empty=True,
                allow_spans=True,
                allow_links=True,
            )
            total_chars += utf16_len(styled["text"])
            normalized.append({"type": "paragraph", **styled})
        else:
            items = raw.get("items")
            if not isinstance(items, list) or not items:
                raise BlockError(f"blocks[{index}].items must be a non-empty list.")
            cleaned: list[str | dict[str, Any]] = []
            for item_index, item in enumerate(items):
                label = f"blocks[{index}].items[{item_index}]"
                if isinstance(item, dict):
                    if item.get("anchor") not in (None, ""):
                        raise BlockError(
                            f"{label}.anchor is only valid on a heading. "
                            "Docs assigns headingId only for a heading paragraph."
                        )
                    styled = _normalize_styled(
                        item,
                        label=label,
                        allow_empty=False,
                        allow_spans=True,
                        allow_links=True,
                    )
                    text = styled["text"]
                    stored: str | dict[str, Any] = styled
                else:
                    text = _require_text(item, index, allow_empty=False, label=label)
                    stored = text
                if text.startswith("\t"):
                    raise BlockError(
                        f"{label} must not start with a tab "
                        "(Docs removes leading tabs when creating bullets and shifts indexes)."
                    )
                total_chars += utf16_len(text)
                cleaned.append(stored)
            normalized.append({"type": canonical, "items": cleaned})

        if total_chars > MAX_TEXT_CHARS:
            raise BlockError(f"Document text exceeds {MAX_TEXT_CHARS} characters.")

    if total_chars > MAX_TEXT_CHARS:
        raise BlockError(f"Document text exceeds {MAX_TEXT_CHARS} characters.")
    _check_heading_anchors(normalized)
    return normalized


def segment_blocks(
    blocks: list[dict[str, Any]],
) -> list[tuple[str, Any]]:
    """Split blocks into text runs separated by tables.

    A table cannot share a batchUpdate with later insertText that targets
    indexes inside that table (Docs shifts those indexes past the table).
    """
    segments: list[tuple[str, Any]] = []
    text_run: list[dict[str, Any]] = []
    for block in blocks:
        if block["type"] in _TOC_BLOCK_TYPES:
            raise BlockError(NATIVE_TOC_ERROR)
        if block["type"] in _HORIZONTAL_RULE_BLOCK_TYPES:
            raise BlockError(NATIVE_HORIZONTAL_RULE_ERROR)
        if block["type"] == "table":
            if text_run:
                segments.append(("text", text_run))
                text_run = []
            segments.append(("table", block))
        else:
            text_run.append(block)
    if text_run:
        segments.append(("text", text_run))
    return segments


def insert_page_break_request(*, index: int) -> dict[str, Any]:
    """Build an ``insertPageBreak`` at a body index.

    The Docs API inserts a page break followed by a newline, so the next body
    index is ``index + PAGE_BREAK_UTF16``. The index must sit inside an
    existing paragraph (the compiler places it at a block boundary).
    """
    if isinstance(index, bool) or not isinstance(index, int) or index < 1:
        raise BlockError("insertPageBreak index must be an integer >= 1.")
    return {"insertPageBreak": {"location": {"index": index}}}


def compile_text_run(
    blocks: list[dict[str, Any]],
    *,
    insert_at: int,
) -> tuple[list[dict[str, Any]], int, TextRunPlan]:
    """Build insertText, insertPageBreak, paragraph style, bullet, and updateTextStyle requests.

    Text blocks are inserted as one string at ``insert_at``. A ``page_break``
    is not a character in that string (a form feed would be stripped). After
    the insertText, ``insertPageBreak`` requests run in document order. Each
    one consumes ``PAGE_BREAK_UTF16`` units, and later breaks and style ranges
    account for breaks already inserted. Text-style ranges skip the trailing
    newline and use UTF-16 code units. Phrase spans are applied after the
    block color so the highlight wins on that phrase.

    A link that already names a Docs ``headingId`` is an ``updateTextStyle``
    in this batch (``link.heading``). A link that names a heading ``anchor``
    from this call is returned on the plan. The heading id does not exist
    until after this batch, so the caller reads it and sends a follow-up.
    Returns ``(requests, utf16_units_inserted, plan)``.
    """
    if insert_at < 1:
        raise BlockError("insert_at must be >= 1.")

    pieces: list[str] = []
    styles: list[tuple[int, int, str]] = []
    bullet_ranges: list[tuple[int, int, str]] = []
    # Relative UTF-16 ranges inside the inserted string, excluding the newline.
    # Block color is queued before phrase spans so the span overlay wins.
    text_styles: list[tuple[int, int, Any, Any]] = []
    # Known headingId links can ship in this batch. Anchor links wait for get.
    known_links: list[tuple[int, int, str]] = []
    anchor_offsets: list[tuple[str, int]] = []
    anchor_link_offsets: list[tuple[int, int, str]] = []
    # Offsets in that string where a page break is inserted. Consecutive
    # breaks share an offset; document order is the list order.
    page_breaks: list[int] = []
    cursor = 0

    def emit_line(
        text: str,
        color: Any,
        background: Any,
        spans: list[dict[str, Any]],
        links: list[dict[str, Any]],
        *,
        named_style: str | None,
        anchor: str | None,
    ) -> None:
        nonlocal cursor
        start = cursor
        pieces.append(text + "\n")
        if named_style is not None:
            styles.append((start, start + utf16_len(text + "\n"), named_style))
        if anchor:
            anchor_offsets.append((anchor, start))
        if text and (color is not None or background is not None):
            text_styles.append((start, start + utf16_len(text), color, background))
        for span in spans:
            rel_start = utf16_len(text[: span["start"]])
            rel_end = utf16_len(text[: span["end"]])
            text_styles.append(
                (
                    start + rel_start,
                    start + rel_end,
                    span["color"],
                    span["backgroundColor"],
                )
            )
        for link in links:
            rel_start = utf16_len(text[: link["start"]])
            rel_end = utf16_len(text[: link["end"]])
            if link.get("headingId"):
                known_links.append(
                    (start + rel_start, start + rel_end, link["headingId"])
                )
            else:
                anchor_link_offsets.append(
                    (start + rel_start, start + rel_end, link["heading"])
                )
        cursor += utf16_len(text + "\n")

    for block in blocks:
        block_type = block["type"]
        if block_type in _TOC_BLOCK_TYPES:
            raise BlockError(NATIVE_TOC_ERROR)
        if block_type in _HORIZONTAL_RULE_BLOCK_TYPES:
            raise BlockError(NATIVE_HORIZONTAL_RULE_ERROR)
        if block_type in _BOOKMARK_BLOCK_TYPES:
            raise BlockError(NATIVE_BOOKMARK_ERROR)
        if block_type == "page_break":
            page_breaks.append(cursor)
            continue
        if block_type in _BULLET_PRESETS:
            start = cursor
            for item in block["items"]:
                styled = _as_styled(item)
                emit_line(
                    styled["text"],
                    styled["color"],
                    styled["backgroundColor"],
                    styled["spans"],
                    styled["links"],
                    named_style=None,
                    anchor=None,
                )
            styles.append((start, cursor, "NORMAL_TEXT"))
            bullet_ranges.append((start, cursor, _BULLET_PRESETS[block_type]))
            continue

        styled = _as_styled(block)
        named = HEADING_STYLES[block["level"]] if block_type == "heading" else "NORMAL_TEXT"
        emit_line(
            styled["text"],
            styled["color"],
            styled["backgroundColor"],
            styled["spans"],
            styled["links"],
            named_style=named,
            anchor=block.get("anchor") if block_type == "heading" else None,
        )

    text = "".join(pieces)
    if not text and not page_breaks:
        return [], 0, _NO_HEADING_LINKS

    requests: list[dict[str, Any]] = []
    if text:
        requests.append(
            {
                "insertText": {
                    "location": {"index": insert_at},
                    "text": text,
                }
            }
        )
    for prior, offset in enumerate(page_breaks):
        requests.append(
            insert_page_break_request(
                index=insert_at + offset + PAGE_BREAK_UTF16 * prior
            )
        )
    for start, end, style in styles:
        requests.append(
            _paragraph_style_request(
                insert_at + _shift_start(start, page_breaks),
                insert_at + _shift_end(end, page_breaks),
                style,
            )
        )
    for start, end, preset in bullet_ranges:
        requests.append(
            {
                "createParagraphBullets": {
                    "range": {
                        "startIndex": insert_at + _shift_start(start, page_breaks),
                        "endIndex": insert_at + _shift_end(end, page_breaks),
                    },
                    "bulletPreset": preset,
                }
            }
        )
    for start, end, color, background in text_styles:
        requests.append(
            _text_style_request(
                insert_at + _shift_start(start, page_breaks),
                insert_at + _shift_end(end, page_breaks),
                color=color,
                background_color=background,
            )
        )
    for start, end, heading_id in known_links:
        requests.append(
            _heading_link_request(
                insert_at + _shift_start(start, page_breaks),
                insert_at + _shift_end(end, page_breaks),
                heading_id,
            )
        )
    plan = TextRunPlan(
        anchors=tuple(
            HeadingAnchor(name, insert_at + _shift_start(offset, page_breaks))
            for name, offset in anchor_offsets
        ),
        links=tuple(
            HeadingLinkSpan(
                insert_at + _shift_start(start, page_breaks),
                insert_at + _shift_end(end, page_breaks),
                anchor,
            )
            for start, end, anchor in anchor_link_offsets
        ),
    )
    return requests, cursor + PAGE_BREAK_UTF16 * len(page_breaks), plan


def heading_link_requests(
    document: dict[str, Any],
    anchors: list[HeadingAnchor] | tuple[HeadingAnchor, ...],
    links: list[HeadingLinkSpan] | tuple[HeadingLinkSpan, ...],
) -> list[dict[str, Any]]:
    """Build ``updateTextStyle`` link.heading requests from a documents.get body.

    ``anchors`` are paragraph start indexes from the write that styled those
    headings. The id is read from ``paragraphStyle.headingId``. If Docs did
    not assign one, this raises. It does not mint an id, a bookmark, or a
    named range.
    """
    if not links:
        raise BlockError("Refusing to call batchUpdate with an empty heading-link list.")
    needed = {link.anchor for link in links}
    ids: dict[str, str] = {}
    for anchor in anchors:
        if anchor.name not in needed or anchor.name in ids:
            continue
        ids[anchor.name] = _heading_id_at(document, anchor.start_index, anchor.name)
    requests: list[dict[str, Any]] = []
    for link in links:
        heading_id = ids.get(link.anchor)
        if not heading_id:
            raise BlockError(
                f"links heading '{link.anchor}' has no headingId. "
                "Refusing to invent a bookmark or heading id."
            )
        requests.append(
            _heading_link_request(link.start_index, link.end_index, heading_id)
        )
    return requests


def delete_body_request(end_index: int) -> dict[str, Any] | None:
    """Delete existing body content, keeping the required trailing newline."""
    if end_index <= 2:
        return None
    return {
        "deleteContentRange": {
            "range": {
                "startIndex": 1,
                "endIndex": end_index - 1,
            }
        }
    }


def insert_table_request(*, index: int, rows: int, columns: int) -> dict[str, Any]:
    return {
        "insertTable": {
            "rows": rows,
            "columns": columns,
            "location": {"index": index},
        }
    }


def body_end_index(document: dict[str, Any]) -> int:
    """Return the body segment end index (empty docs are 2)."""
    content = (document.get("body") or {}).get("content") or []
    if not content:
        return 2
    end = content[-1].get("endIndex")
    if not isinstance(end, int) or end < 2:
        return 2
    return end


def table_start_indexes(document: dict[str, Any]) -> list[int]:
    """Return start indexes of top-level body tables, in document order."""
    return [element["startIndex"] for element in _body_table_elements(document)]


def find_table_element(
    document: dict[str, Any],
    start_index: int,
    *,
    prior_table_starts: list[int],
) -> dict[str, Any]:
    """Return the body table inserted at or near ``start_index``.

    ``insertTable`` writes a newline before the table, so the structural
    element's ``startIndex`` is often ``location.index + 1`` (or another
    shifted index) rather than the requested location. ``prior_table_starts``
    are the body table indexes from before this insert. The inserted table is
    the unique new table: an exact index match, the sole table at or after
    ``start_index``, or the sole new table when the index moved backward.

    If the document gained a different number of tables, or more than one
    table could be the new one, this raises instead of writing into the
    wrong table.
    """
    tables = _body_table_elements(document)
    prior = [start for start in prior_table_starts if isinstance(start, int)]
    if len(tables) != len(prior) + 1:
        raise _missing_inserted_table(start_index)

    prior_set = set(prior)
    exact = [table for table in tables if table["startIndex"] == start_index]
    if len(exact) > 1:
        raise _missing_inserted_table(start_index)
    if len(exact) == 1 and start_index not in prior_set:
        return exact[0]

    forward = [table for table in tables if table["startIndex"] >= start_index]
    if len(forward) == 1:
        return forward[0]
    if len(forward) > 1:
        raise _missing_inserted_table(start_index)

    novel = [table for table in tables if table["startIndex"] not in prior_set]
    if len(novel) == 1:
        return novel[0]
    raise _missing_inserted_table(start_index)


def _missing_inserted_table(start_index: int) -> BlockError:
    return BlockError(
        f"Inserted table was not found at index {start_index}. "
        "Refused to write cell text into a different table."
    )


def _body_table_elements(document: dict[str, Any]) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    for element in (document.get("body") or {}).get("content") or []:
        if "table" not in element:
            continue
        if not isinstance(element.get("startIndex"), int):
            continue
        tables.append(element)
    return tables


def build_cell_fill_requests(
    table_element: dict[str, Any],
    rows: list[list[Any]],
    *,
    header: bool,
) -> list[dict[str, Any]]:
    """Insert cell text using paragraph indexes from a documents.get response.

    Requests are ordered from the highest index so earlier cells stay put.
    Header-row text is bolded in the same batch, immediately after its insert.
    Optional cell ``color`` / ``backgroundColor`` become a second updateTextStyle
    on that same range (UTF-16, exclusive end, newline excluded).
    """
    indexes = _cell_paragraph_indexes(table_element)
    if len(indexes) != len(rows):
        raise BlockError(
            "Google Doc table row count does not match the requested table."
        )

    coords: list[tuple[int, str, int, Any, Any]] = []
    for row_index, row in enumerate(rows):
        if len(row) != len(indexes[row_index]):
            raise BlockError(
                "Google Doc table column count does not match the requested table."
            )
        for col_index, cell in enumerate(row):
            text, color, background = _cell_parts(cell)
            if text:
                coords.append(
                    (row_index, text, indexes[row_index][col_index], color, background)
                )

    requests: list[dict[str, Any]] = []
    for row_index, text, index, color, background in reversed(coords):
        end = index + utf16_len(text)
        requests.append(
            {
                "insertText": {
                    "location": {"index": index},
                    "text": text,
                }
            }
        )
        if header and row_index == 0:
            requests.append(
                _text_style_request(index, end, bold=True, label="table header")
            )
        if color is not None or background is not None:
            requests.append(
                _text_style_request(
                    index,
                    end,
                    color=color,
                    background_color=background,
                    label="table cell",
                )
            )
    return requests


OUTLINE_BODY_NOTE = (
    "Outline and plain text cover the document body only. "
    "Headers and footers are omitted."
)


def summarize_document(document: dict[str, Any]) -> dict[str, Any]:
    """Return a compact body outline (headings, paragraphs, lists, tables, page breaks, TOC) plus plain text.

    Header and footer segments are not walked. get_doc callers that need them
    should read the Doc in the browser, or call set_header_footer.
    A table of contents already in the body (inserted in the Doc UI) is read
    back as ``type: toc``. This function does not create one.
    """
    document_id = document.get("documentId")
    outline = _outline_from_body(document)
    lines: list[str] = []
    for block in outline:
        block_type = block["type"]
        if block_type == "heading":
            lines.append(block["text"])
        elif block_type == "paragraph":
            lines.append(block["text"])
        elif block_type in ("bullets", "numbered"):
            lines.extend(block["items"])
        elif block_type == "table":
            for row in block["rows"]:
                lines.append(" | ".join(row))
        elif block_type == "toc":
            lines.extend(block["entries"])
    url = document_url(str(document_id)) if isinstance(document_id, str) else None
    return {
        "documentId": document_id,
        "title": document.get("title"),
        "url": url,
        "revisionId": document.get("revisionId"),
        "bodyEndIndex": body_end_index(document),
        "text": "\n".join(line for line in lines if line).strip(),
        "outline": outline,
        "outlineScope": "body",
        "outlineNote": OUTLINE_BODY_NOTE,
    }


def document_url(document_id: str) -> str:
    return f"https://docs.google.com/document/d/{document_id}/edit"


def _shift_start(offset: int, page_breaks: list[int]) -> int:
    """Text offset after page breaks, including a break that starts at ``offset``."""
    return offset + PAGE_BREAK_UTF16 * sum(1 for point in page_breaks if point <= offset)


def _shift_end(offset: int, page_breaks: list[int]) -> int:
    """Exclusive end after page breaks. A break at ``offset`` does not extend it."""
    return offset + PAGE_BREAK_UTF16 * sum(1 for point in page_breaks if point < offset)


def _reject_page_break_payload(raw: dict[str, Any], index: int) -> None:
    """A page break is a location, not a text block. Dropping text would hide a write."""
    text = raw.get("text")
    if text not in (None, "") and (not isinstance(text, str) or text.strip()):
        raise BlockError(
            f"blocks[{index}] page_break does not take text. "
            "Put that content in the blocks before and after the page break."
        )
    if raw.get("items") or raw.get("rows"):
        raise BlockError(
            f"blocks[{index}] page_break does not take items or rows. "
            "Put that content in the blocks before and after the page break."
        )
    for field in (
        "color",
        "backgroundColor",
        "highlight",
        "spans",
        "anchor",
        "links",
        "bookmark",
        "bookmarkId",
        "headingId",
    ):
        if raw.get(field) not in (None, "", [], {}):
            raise BlockError(
                f"blocks[{index}] page_break does not take {field}. "
                "Style the blocks before and after the page break."
            )


def _paragraph_style_request(start: int, end: int, named_style: str) -> dict[str, Any]:
    return {
        "updateParagraphStyle": {
            "range": {"startIndex": start, "endIndex": end},
            "paragraphStyle": {"namedStyleType": named_style},
            "fields": "namedStyleType",
        }
    }


def _normalize_table(raw: dict[str, Any], index: int) -> dict[str, Any]:
    rows = raw.get("rows")
    if not isinstance(rows, list) or not rows:
        raise BlockError(f"blocks[{index}].rows must be a non-empty list of rows.")
    if len(rows) > MAX_TABLE_ROWS:
        raise BlockError(f"blocks[{index}] exceeds {MAX_TABLE_ROWS} rows.")

    normalized_rows: list[list[str]] = []
    width: int | None = None
    for row_index, row in enumerate(rows):
        if not isinstance(row, list) or not row:
            raise BlockError(
                f"blocks[{index}].rows[{row_index}] must be a non-empty list of cells."
            )
        if len(row) > MAX_TABLE_COLS:
            raise BlockError(f"blocks[{index}] exceeds {MAX_TABLE_COLS} columns.")
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise BlockError(
                f"blocks[{index}].rows[{row_index}] has {len(row)} cells; "
                f"expected {width}."
            )
        cleaned_row: list[str | dict[str, Any]] = []
        for col_index, cell in enumerate(row):
            label = f"blocks[{index}].rows[{row_index}][{col_index}]"
            if isinstance(cell, dict):
                styled = _normalize_styled(
                    cell,
                    label=label,
                    allow_empty=True,
                    allow_spans=False,
                    allow_links=False,
                )
                cleaned_row.append(styled if _has_style(styled) else styled["text"])
            else:
                cleaned_row.append(
                    _require_text(cell, index, allow_empty=True, label=label)
                )
        normalized_rows.append(cleaned_row)

    header = raw.get("header", True)
    if not isinstance(header, bool):
        raise BlockError(f"blocks[{index}].header must be a boolean.")
    return {"type": "table", "rows": normalized_rows, "header": header}


def _normalize_styled(
    raw: dict[str, Any],
    *,
    label: str,
    allow_empty: bool,
    allow_spans: bool,
    allow_links: bool,
) -> dict[str, Any]:
    """Read text plus optional foreground, highlight, phrase spans, and heading links."""
    text = _require_text(raw.get("text"), 0, allow_empty=allow_empty, label=f"{label}.text")
    try:
        color = _optional_rgb(raw, "color", label)
        background = _background_color(raw, label)
        spans = (
            _normalize_spans(raw.get("spans"), text, label)
            if allow_spans
            else _reject_spans(raw, label)
        )
        links = (
            _normalize_links(raw.get("links"), text, label)
            if allow_links
            else _reject_links(raw, label)
        )
    except TextStyleError as exc:
        raise BlockError(str(exc)) from exc
    if not text and (color is not None or background is not None or spans or links):
        raise BlockError(f"{label} has color, highlight, or a link but no text to style.")
    return {
        "text": text,
        "color": color,
        "backgroundColor": background,
        "spans": spans,
        "links": links,
    }


def _optional_rgb(raw: dict[str, Any], key: str, label: str) -> dict[str, float] | None:
    if key not in raw or raw[key] is None:
        return None
    from ruvos_google_docs_mcp.text_style import parse_rgb

    return parse_rgb(raw[key], label=f"{label} {key}")


def _background_color(raw: dict[str, Any], label: str) -> dict[str, float] | None:
    has_background = "backgroundColor" in raw and raw["backgroundColor"] is not None
    has_highlight = "highlight" in raw and raw["highlight"] is not None
    if has_background and has_highlight:
        raise BlockError(
            f"{label} accepts backgroundColor or highlight, not both. "
            "Both set the same character highlight."
        )
    if has_background:
        return _optional_rgb(raw, "backgroundColor", label)
    if has_highlight:
        return _optional_rgb(raw, "highlight", label)
    return None


def _reject_spans(raw: dict[str, Any], label: str) -> list[dict[str, Any]]:
    spans = raw.get("spans")
    if spans:
        raise BlockError(
            f"{label} does not take spans. Set backgroundColor on the cell, "
            "or highlight a phrase on a paragraph."
        )
    return []


def _reject_links(raw: dict[str, Any], label: str) -> list[dict[str, Any]]:
    links = raw.get("links")
    if links:
        raise BlockError(
            f"{label} does not take links. "
            "Put the internal heading link on a heading, paragraph, or list item."
        )
    return []


def _reject_fake_bookmark_fields(raw: dict[str, Any], index: int) -> None:
    """A bookmark id or named range on a block is not a heading jump."""
    for field in ("bookmark", "bookmarkId", "namedRange", "namedRangeId"):
        if raw.get(field) not in (None, "", [], {}):
            raise BlockError(NATIVE_BOOKMARK_ERROR)


def _normalize_anchor(value: Any, index: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _ANCHOR_RE.fullmatch(value) is None:
        raise BlockError(
            f"blocks[{index}].anchor must be 1–64 characters, start with a letter, "
            "and use only letters, digits, underscore, or hyphen. "
            "It names a heading in this blocks list. "
            "It is not a Docs bookmark and not a headingId."
        )
    return value


def _check_heading_anchors(blocks: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    for block in blocks:
        if block.get("type") != "heading":
            continue
        name = block.get("anchor")
        if not name:
            continue
        if name in seen:
            raise BlockError(
                f"anchor '{name}' is used on more than one heading. "
                "Each anchor in a blocks list must be unique."
            )
        seen.add(name)
    for block in blocks:
        for link in _links_in_block(block):
            target = link.get("heading")
            if target and target not in seen:
                raise BlockError(
                    f"links heading '{target}' does not match an anchor on a heading "
                    "in this blocks list. Set anchor on that heading, or pass headingId "
                    "from get_doc for a heading that is already in the Doc."
                )


def _links_in_block(block: dict[str, Any]) -> list[dict[str, Any]]:
    if block.get("type") in ("heading", "paragraph"):
        return list(block.get("links") or [])
    if block.get("type") in ("bullets", "numbered"):
        found: list[dict[str, Any]] = []
        for item in block.get("items") or []:
            if isinstance(item, dict):
                found.extend(item.get("links") or [])
        return found
    return []


def _normalize_links(
    raw_links: Any,
    text: str,
    label: str,
) -> list[dict[str, Any]]:
    if raw_links is None:
        return []
    if not isinstance(raw_links, list):
        raise BlockError(f"{label}.links must be a list.")
    links: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []
    for link_index, link in enumerate(raw_links):
        link_label = f"{label}.links[{link_index}]"
        if not isinstance(link, dict):
            raise BlockError(f"{link_label} must be an object.")
        for banned in ("url", "href", "bookmark", "bookmarkId", "namedRange"):
            if link.get(banned) not in (None, "", [], {}):
                if banned in ("bookmark", "bookmarkId", "namedRange"):
                    raise BlockError(NATIVE_BOOKMARK_ERROR)
                raise BlockError(
                    f"{link_label} does not take a URL. "
                    "External links are out of scope. "
                    "Pass heading (an anchor on a heading in this blocks list) "
                    "or headingId (the read-only id from get_doc)."
                )
        phrase = link.get("text")
        if not isinstance(phrase, str) or phrase == "":
            raise BlockError(f"{link_label}.text must be a non-empty string.")
        if "\n" in phrase or "\r" in phrase:
            raise BlockError(
                f"{link_label}.text must be a phrase inside the block, not a new line."
            )
        heading = link.get("heading")
        heading_id = link.get("headingId")
        has_heading = heading is not None
        has_id = heading_id is not None
        if has_heading == has_id:
            raise BlockError(
                f"{link_label} needs heading or headingId, and not both. "
                "heading is an anchor on a heading in this blocks list. "
                "headingId is paragraphStyle.headingId from get_doc."
            )
        if has_heading and (
            not isinstance(heading, str) or _ANCHOR_RE.fullmatch(heading) is None
        ):
            raise BlockError(
                f"{link_label}.heading must be the anchor name of a heading "
                "in this blocks list, not a bookmark id."
            )
        if has_id and (
            not isinstance(heading_id, str) or _HEADING_ID_RE.fullmatch(heading_id) is None
        ):
            raise BlockError(
                f"{link_label}.headingId must be the heading id Docs already assigned. "
                "This server does not mint heading ids."
            )
        start = text.find(phrase)
        if start < 0:
            raise BlockError(f"{link_label}.text was not found in the block text.")
        end = start + len(phrase)
        for prev_start, prev_end in occupied:
            if start < prev_end and end > prev_start:
                raise BlockError(f"{link_label} overlaps another link.")
        occupied.append((start, end))
        stored: dict[str, Any] = {
            "text": phrase,
            "start": start,
            "end": end,
            "heading": heading if has_heading else None,
            "headingId": heading_id if has_id else None,
        }
        links.append(stored)
    return links


def _heading_id_at(document: dict[str, Any], index: int, name: str) -> str:
    """Read the read-only headingId of the body paragraph that contains ``index``."""
    matches: list[dict[str, Any]] = []
    for element in (document.get("body") or {}).get("content") or []:
        if "paragraph" not in element:
            continue
        start = element.get("startIndex")
        end = element.get("endIndex")
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if start <= index < end:
            matches.append(element)
    if len(matches) != 1:
        raise BlockError(
            f"Heading anchor '{name}' was not found at index {index}. "
            "Refusing to invent a bookmark or heading id."
        )
    style = (matches[0].get("paragraph") or {}).get("paragraphStyle") or {}
    named = style.get("namedStyleType") or ""
    heading_id = style.get("headingId")
    if named not in _HEADING_STYLE_NAMES:
        raise BlockError(
            f"Heading anchor '{name}' is not a heading paragraph. "
            "Refusing to invent a bookmark or heading id."
        )
    if not isinstance(heading_id, str) or not heading_id.strip():
        raise BlockError(
            f"Google Docs did not assign a headingId for anchor '{name}'. "
            "headingId is read-only and is not something this server can set. "
            "Refusing to invent an anchor. Confirm the paragraph is a heading in the Doc UI."
        )
    return heading_id


def _normalize_spans(
    raw_spans: Any,
    text: str,
    label: str,
) -> list[dict[str, Any]]:
    if raw_spans is None:
        return []
    if not isinstance(raw_spans, list):
        raise BlockError(f"{label}.spans must be a list.")
    spans: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []
    for span_index, span in enumerate(raw_spans):
        span_label = f"{label}.spans[{span_index}]"
        if not isinstance(span, dict):
            raise BlockError(f"{span_label} must be an object.")
        phrase = span.get("text")
        if not isinstance(phrase, str) or phrase == "":
            raise BlockError(f"{span_label}.text must be a non-empty string.")
        if "\n" in phrase or "\r" in phrase:
            raise BlockError(
                f"{span_label}.text must be a phrase inside the block, not a new line."
            )
        start = text.find(phrase)
        if start < 0:
            raise BlockError(f"{span_label}.text was not found in the block text.")
        end = start + len(phrase)
        for prev_start, prev_end in occupied:
            if start < prev_end and end > prev_start:
                raise BlockError(f"{span_label} overlaps another span.")
        occupied.append((start, end))
        color = _optional_rgb(span, "color", span_label)
        background = _background_color(span, span_label)
        if color is None and background is None:
            raise BlockError(f"{span_label} needs color or backgroundColor.")
        spans.append(
            {
                "text": phrase,
                "start": start,
                "end": end,
                "color": color,
                "backgroundColor": background,
            }
        )
    return spans


def _as_styled(value: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, str):
        return {
            "text": value,
            "color": None,
            "backgroundColor": None,
            "spans": [],
            "links": [],
        }
    return {
        "text": value["text"],
        "color": value.get("color"),
        "backgroundColor": value.get("backgroundColor"),
        "spans": value.get("spans") or [],
        "links": value.get("links") or [],
    }


def _has_style(styled: dict[str, Any]) -> bool:
    return bool(
        styled.get("color") is not None
        or styled.get("backgroundColor") is not None
        or styled.get("spans")
    )


def _plain_text(cell: str | dict[str, Any]) -> str:
    if isinstance(cell, str):
        return cell
    return str(cell["text"])


def _cell_parts(cell: str | dict[str, Any]) -> tuple[str, Any, Any]:
    styled = _as_styled(cell)
    return styled["text"], styled["color"], styled["backgroundColor"]


def _text_style_request(
    start: int,
    end: int,
    *,
    color: Any = None,
    background_color: Any = None,
    bold: bool | None = None,
    label: str = "updateTextStyle",
) -> dict[str, Any]:
    try:
        return update_text_style_request(
            start,
            end,
            color=color,
            background_color=background_color,
            bold=bold,
            label=label,
        )
    except TextStyleError as exc:
        raise BlockError(str(exc)) from exc


def _heading_link_request(start: int, end: int, heading_id: str) -> dict[str, Any]:
    try:
        return update_text_style_heading_link_request(start, end, heading_id)
    except TextStyleError as exc:
        raise BlockError(str(exc)) from exc


def _heading_level(level: Any, index: int) -> int:
    if isinstance(level, str) and level.strip() in {"1", "2", "3"}:
        return int(level.strip())
    if isinstance(level, float) and level.is_integer():
        level = int(level)
    if isinstance(level, bool) or level not in (1, 2, 3):
        raise BlockError(f"blocks[{index}].level must be 1, 2, or 3 (H1–H3).")
    return level


def _require_text(
    value: Any,
    index: int,
    *,
    allow_empty: bool,
    label: str | None = None,
) -> str:
    where = label or f"blocks[{index}].text"
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise BlockError(f"{where} must be a string.")
    if isinstance(value, float) and not value.is_integer():
        text = str(value)
    elif isinstance(value, float):
        text = str(int(value))
    elif isinstance(value, int):
        text = str(value)
    else:
        text = value
    if "\x00" in text or "\r" in text:
        raise BlockError(f"{where} must not contain NUL or carriage-return characters.")
    text = text.replace("\u2028", "\n").replace("\u2029", "\n")
    if not allow_empty and not text.strip():
        raise BlockError(f"{where} must not be empty.")
    return text


def _cell_paragraph_indexes(table_element: dict[str, Any]) -> list[list[int]]:
    table = table_element.get("table") or {}
    indexes: list[list[int]] = []
    for row in table.get("tableRows") or []:
        row_indexes: list[int] = []
        for cell in row.get("tableCells") or []:
            start = _first_paragraph_start(cell)
            if start is None:
                raise BlockError("Table cell has no paragraph to write into.")
            row_indexes.append(start)
        indexes.append(row_indexes)
    if not indexes:
        raise BlockError("Inserted table has no rows.")
    return indexes


def _first_paragraph_start(cell: dict[str, Any]) -> int | None:
    for element in cell.get("content") or []:
        if "paragraph" in element and isinstance(element.get("startIndex"), int):
            return element["startIndex"]
    return None


def _outline_from_body(document: dict[str, Any]) -> list[dict[str, Any]]:
    outline: list[dict[str, Any]] = []
    list_buffer: dict[str, Any] | None = None

    def flush_list() -> None:
        nonlocal list_buffer
        if list_buffer is not None:
            outline.append(list_buffer)
            list_buffer = None

    for element in (document.get("body") or {}).get("content") or []:
        if "paragraph" in element:
            paragraph = element["paragraph"]
            if _paragraph_has_page_break(paragraph):
                flush_list()
                outline.append({"type": "page_break"})
            if _paragraph_has_horizontal_rule(paragraph):
                flush_list()
                outline.append({"type": "horizontal_rule"})
            text = _paragraph_plain_text(paragraph)
            bullet = paragraph.get("bullet")
            if isinstance(bullet, dict) and bullet.get("listId"):
                kind = _list_kind(
                    document,
                    str(bullet["listId"]),
                    int(bullet.get("nestingLevel") or 0),
                )
                if list_buffer is None or list_buffer["type"] != kind:
                    flush_list()
                    list_buffer = {"type": kind, "items": []}
                if text:
                    list_buffer["items"].append(text)
                for link in _paragraph_heading_links(paragraph):
                    list_buffer.setdefault("headingLinks", []).append(link)
                continue
            flush_list()
            if not text and not outline:
                # Leading empty paragraph in an otherwise empty doc.
                continue
            named = (paragraph.get("paragraphStyle") or {}).get("namedStyleType") or ""
            if named in HEADING_STYLES.values() and text:
                level = int(named.rsplit("_", 1)[1])
                outline.append(_outline_text_block("heading", text, paragraph, level=level))
            elif text or outline:
                if text:
                    outline.append(_outline_text_block("paragraph", text, paragraph))
            continue
        if "table" in element:
            flush_list()
            outline.append(
                {
                    "type": "table",
                    "rows": _table_rows_text(element["table"]),
                }
            )
            continue
        if "tableOfContents" in element:
            flush_list()
            outline.append(
                {
                    "type": "toc",
                    "entries": _toc_entries(element["tableOfContents"]),
                }
            )
            continue
    flush_list()
    return outline


def _toc_entries(toc: dict[str, Any]) -> list[str]:
    entries: list[str] = []
    for element in toc.get("content") or []:
        if "paragraph" not in element:
            continue
        text = _paragraph_plain_text(element["paragraph"]).strip()
        if text:
            entries.append(text)
    return entries


def _paragraph_has_page_break(paragraph: dict[str, Any]) -> bool:
    for element in paragraph.get("elements") or []:
        if isinstance(element, dict) and "pageBreak" in element:
            return True
    return False


def _paragraph_has_horizontal_rule(paragraph: dict[str, Any]) -> bool:
    for element in paragraph.get("elements") or []:
        if isinstance(element, dict) and "horizontalRule" in element:
            return True
    return False


def _outline_text_block(
    block_type: str,
    text: str,
    paragraph: dict[str, Any],
    *,
    level: int | None = None,
) -> dict[str, Any]:
    block: dict[str, Any] = {"type": block_type, "text": text}
    if level is not None:
        block["level"] = level
    if block_type == "heading":
        heading_id = (paragraph.get("paragraphStyle") or {}).get("headingId")
        if isinstance(heading_id, str) and heading_id:
            block["headingId"] = heading_id
    links = _paragraph_heading_links(paragraph)
    if links:
        block["headingLinks"] = links
    return block


def _paragraph_heading_links(paragraph: dict[str, Any]) -> list[dict[str, str]]:
    """Read heading targets already stored on text runs. Does not create them."""
    found: list[dict[str, str]] = []
    for element in paragraph.get("elements") or []:
        if not isinstance(element, dict):
            continue
        text_run = element.get("textRun") or {}
        content = text_run.get("content")
        if not isinstance(content, str):
            continue
        phrase = content.strip("\n")
        if not phrase:
            continue
        link = (text_run.get("textStyle") or {}).get("link") or {}
        heading = link.get("heading") if isinstance(link.get("heading"), dict) else {}
        heading_id = heading.get("id") or link.get("headingId")
        if isinstance(heading_id, str) and heading_id:
            found.append({"text": phrase, "headingId": heading_id})
    return found


def _paragraph_plain_text(paragraph: dict[str, Any]) -> str:
    parts: list[str] = []
    for element in paragraph.get("elements") or []:
        content = (element.get("textRun") or {}).get("content")
        if isinstance(content, str):
            parts.append(content)
    return "".join(parts).strip("\n")


def _table_rows_text(table: dict[str, Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in table.get("tableRows") or []:
        cells: list[str] = []
        for cell in row.get("tableCells") or []:
            parts: list[str] = []
            for element in cell.get("content") or []:
                if "paragraph" in element:
                    text = _paragraph_plain_text(element["paragraph"])
                    if text:
                        parts.append(text)
            cells.append("\n".join(parts))
        rows.append(cells)
    return rows


def _list_kind(document: dict[str, Any], list_id: str, nesting_level: int) -> str:
    lists = document.get("lists") or {}
    levels = (
        ((lists.get(list_id) or {}).get("listProperties") or {}).get("nestingLevels")
        or []
    )
    glyph = ""
    if 0 <= nesting_level < len(levels):
        glyph = str(levels[nesting_level].get("glyphType") or "")
    numbered = (
        "DECIMAL",
        "ZERO_DECIMAL",
        "ALPHA",
        "UPPER_ALPHA",
        "ROMAN",
        "UPPER_ROMAN",
    )
    if glyph.startswith(numbered):
        return "numbered"
    return "bullets"
