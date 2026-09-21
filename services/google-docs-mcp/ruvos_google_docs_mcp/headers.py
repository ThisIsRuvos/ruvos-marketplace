"""Compile header and footer edits into Docs API batchUpdate requests.

createHeader / createFooter allocate a segment. Text is insertText at index 0
on that segmentId. Alignment is updateParagraphStyle on the same segment.
The public documents.batchUpdate schema has no request that inserts an
AutoText PAGE_NUMBER field (the field is readable on documents.get only).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ruvos_google_docs_mcp.blocks import BlockError, utf16_len
from ruvos_google_docs_mcp.config import MAX_HEADER_FOOTER_CHARS

_SLOT_KEYS = frozenset({"default", "first_page", "page_number"})
_REJECTED_KEYS = frozenset(
    {"html", "docx", "doc", "word", "markdown", "md", "file", "upload", "type"}
)
_PAGE_NUMBER_TYPES = frozenset({"PAGE_NUMBER", "PAGE_COUNT"})

PAGE_NUMBER_DETAIL = (
    "The header or footer segment is in place and right-aligned. "
    "documents.batchUpdate cannot insert an AutoText PAGE_NUMBER field "
    "(the field is only returned by documents.get). "
    "Add the page number in the Doc UI with Insert > Page numbers on that segment. "
    "This call does not upload a file and does not use a Drive scope."
)

PAGE_NUMBER_KEPT_DETAIL = (
    "Kept the AutoText PAGE_NUMBER field already in this segment and "
    "right-aligned the paragraph."
)


@dataclass(frozen=True)
class HeaderFooterSlot:
    """One header or footer. None text means leave that variant unchanged."""

    default_text: str | None
    first_page_text: str | None
    page_number: bool

    def writes_default(self) -> bool:
        return self.default_text is not None or self.page_number

    def writes_first_page(self) -> bool:
        return self.first_page_text is not None


def normalize_header_footer(
    header: Any,
    footer: Any,
) -> dict[str, HeaderFooterSlot]:
    """Validate the set_header_footer payload. At least one side is required."""
    if header is None and footer is None:
        raise BlockError("Pass header, footer, or both.")
    slots: dict[str, HeaderFooterSlot] = {}
    for name, raw in (("header", header), ("footer", footer)):
        if raw is None:
            continue
        slots[name] = _normalize_slot(name, raw)
    if not slots:
        raise BlockError("Pass header, footer, or both.")
    return slots


def _normalize_slot(name: str, raw: Any) -> HeaderFooterSlot:
    if not isinstance(raw, dict):
        raise BlockError(f"{name} must be an object.")
    rejected = _REJECTED_KEYS.intersection(raw)
    if rejected:
        raise BlockError(
            f"{name} does not accept {sorted(rejected)}. "
            "Pass default, first_page, and page_number. "
            "HTML, Word/.docx, and markdown are not a deliverable."
        )
    unknown = set(raw) - _SLOT_KEYS
    if unknown:
        raise BlockError(
            f"{name} contains unsupported keys {sorted(unknown)}. "
            "Use default, first_page, and page_number."
        )
    if not raw:
        raise BlockError(f"{name} must set default, first_page, or page_number.")

    default_text = _optional_text(raw, name, "default")
    first_page_text = _optional_text(raw, name, "first_page")
    page_number = raw.get("page_number", False)
    if not isinstance(page_number, bool):
        raise BlockError(f"{name}.page_number must be a boolean.")
    if default_text is None and first_page_text is None and not page_number:
        raise BlockError(f"{name} must set default, first_page, or page_number.")
    return HeaderFooterSlot(
        default_text=default_text,
        first_page_text=first_page_text,
        page_number=page_number,
    )


def _optional_text(raw: dict[str, Any], name: str, key: str) -> str | None:
    if key not in raw:
        return None
    value = raw[key]
    if not isinstance(value, str):
        raise BlockError(f"{name}.{key} must be a string.")
    if "\x00" in value or "\r" in value:
        raise BlockError(f"{name}.{key} must not contain NUL or carriage-return characters.")
    text = value.replace("\u2028", "\n").replace("\u2029", "\n")
    if utf16_len(text) > MAX_HEADER_FOOTER_CHARS:
        raise BlockError(
            f"{name}.{key} exceeds {MAX_HEADER_FOOTER_CHARS} characters."
        )
    return text


def style_id(document: dict[str, Any], key: str) -> str | None:
    """Read a header/footer id from document style, then the first section."""
    style = document.get("documentStyle") if isinstance(document.get("documentStyle"), dict) else {}
    value = style.get(key)
    if isinstance(value, str) and value:
        return value
    content = (document.get("body") or {}).get("content") or []
    if content and isinstance(content[0], dict) and "sectionBreak" in content[0]:
        section = content[0]["sectionBreak"].get("sectionStyle") or {}
        section_value = section.get(key)
        if isinstance(section_value, str) and section_value:
            return section_value
    return None


def segment_for(document: dict[str, Any], side: str, segment_id: str) -> dict[str, Any]:
    """Return the header/footer segment, or an empty paragraph if it is new."""
    bucket_name = "headers" if side == "header" else "footers"
    bucket = document.get(bucket_name) or {}
    segment = bucket.get(segment_id) if isinstance(bucket, dict) else None
    if isinstance(segment, dict):
        return segment
    return {
        "content": [
            {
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


def compile_segment_requests(
    segment_id: str,
    segment: dict[str, Any],
    text: str | None,
    *,
    page_number: bool,
) -> tuple[list[dict[str, Any]], bool]:
    """Build insert/delete/style requests for one header or footer segment.

    Returns the requests and whether a live PAGE_NUMBER field remains.
    text None leaves existing characters in place. text "" clears them.
    """
    if not isinstance(segment_id, str) or not segment_id:
        raise BlockError("header/footer segment id is missing.")

    keep_page_number = page_number
    requests: list[dict[str, Any]] = []
    if text is not None:
        for start, end in _ranges_to_clear(segment, keep_page_number=keep_page_number):
            requests.append(
                {
                    "deleteContentRange": {
                        "range": {
                            "segmentId": segment_id,
                            "startIndex": start,
                            "endIndex": end,
                        }
                    }
                }
            )
        if text:
            requests.append(
                {
                    "insertText": {
                        "location": {"segmentId": segment_id, "index": 0},
                        "text": text,
                    }
                }
            )

    live_field = _has_page_number(segment) and (
        keep_page_number or text is None
    )
    if page_number:
        requests.append(_end_align_request(segment_id))
    return requests, live_field


def page_number_status(*, requested: bool, live_field: bool, segment_id: str) -> dict[str, Any]:
    return {
        "requested": requested,
        "liveField": live_field,
        "segmentId": segment_id,
        "detail": PAGE_NUMBER_KEPT_DETAIL if live_field else PAGE_NUMBER_DETAIL,
    }


def create_segment_request(side: str) -> dict[str, Any]:
    key = "createHeader" if side == "header" else "createFooter"
    return {key: {"type": "DEFAULT"}}


def created_segment_id(result: dict[str, Any], side: str) -> str:
    request_key = "createHeader" if side == "header" else "createFooter"
    id_field = "headerId" if side == "header" else "footerId"
    for reply in result.get("replies") or []:
        if not isinstance(reply, dict) or request_key not in reply:
            continue
        payload = reply.get(request_key) or {}
        value = payload.get(id_field) if isinstance(payload, dict) else None
        if isinstance(value, str) and value:
            return value
    raise BlockError(
        f"Docs API {request_key} reply did not include {id_field}."
    )


def use_first_page_request(enabled: bool) -> dict[str, Any]:
    return {
        "updateDocumentStyle": {
            "documentStyle": {"useFirstPageHeaderFooter": enabled},
            "fields": "useFirstPageHeaderFooter",
        }
    }


def _end_align_request(segment_id: str) -> dict[str, Any]:
    return {
        "updateParagraphStyle": {
            "range": {
                "segmentId": segment_id,
                "startIndex": 0,
                "endIndex": 1,
            },
            "paragraphStyle": {"alignment": "END"},
            "fields": "alignment",
        }
    }


def _segment_end(segment: dict[str, Any]) -> int:
    content = segment.get("content") or []
    if not content or not isinstance(content[-1], dict):
        return 1
    end = content[-1].get("endIndex")
    if isinstance(end, int) and end >= 1:
        return end
    return 1


def _has_page_number(segment: dict[str, Any]) -> bool:
    for element in _paragraph_elements(segment):
        auto = element.get("autoText") or {}
        if isinstance(auto, dict) and auto.get("type") in _PAGE_NUMBER_TYPES:
            return True
    return False


def _ranges_to_clear(
    segment: dict[str, Any],
    *,
    keep_page_number: bool,
) -> list[tuple[int, int]]:
    """Ranges to delete, highest index first. The final newline stays."""
    end_limit = _segment_end(segment) - 1
    if end_limit <= 0:
        return []
    ranges: list[tuple[int, int]] = []
    for element in _paragraph_elements(segment):
        start = element.get("startIndex")
        end = element.get("endIndex")
        if not isinstance(start, int) or not isinstance(end, int) or end <= start:
            continue
        auto = element.get("autoText") or {}
        if (
            keep_page_number
            and isinstance(auto, dict)
            and auto.get("type") in _PAGE_NUMBER_TYPES
        ):
            continue
        if end > end_limit:
            end = end_limit
        if end <= start:
            continue
        ranges.append((start, end))
    ranges.sort(reverse=True)
    return ranges


def _paragraph_elements(segment: dict[str, Any]) -> list[dict[str, Any]]:
    elements: list[dict[str, Any]] = []
    for structural in segment.get("content") or []:
        if not isinstance(structural, dict) or "paragraph" not in structural:
            continue
        paragraph = structural.get("paragraph") or {}
        for element in paragraph.get("elements") or []:
            if isinstance(element, dict):
                elements.append(element)
    return elements
