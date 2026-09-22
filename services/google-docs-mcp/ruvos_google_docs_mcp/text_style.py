"""Build Docs API updateTextStyle requests for foreground and highlight.

Structured ``create_doc`` / ``replace_body`` blocks call this helper so callers
do not hand-write UTF-16 indexes. ``batch_update_doc`` can send the same
request shape when a range is already known.

``rgbColor`` channels are floats from 0 to 1. ``#RGB`` / ``#RRGGBB`` on a
block is converted here. Named colors are not a palette. Range indexes are
UTF-16 code units, and ``endIndex`` is exclusive.
"""

from __future__ import annotations

import math
from typing import Any

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


class TextStyleError(ValueError):
    """Raised when a color or updateTextStyle range cannot be compiled."""


def parse_rgb(value: Any, *, label: str) -> dict[str, float]:
    """Return a Docs ``rgbColor`` object: red, green, and blue in 0–1."""
    if isinstance(value, str):
        return _parse_hex(value, label)
    if isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise TextStyleError(_rgb_help(label))
        red, green, blue = value
        return {
            "red": _channel(red, label, "red"),
            "green": _channel(green, label, "green"),
            "blue": _channel(blue, label, "blue"),
        }
    if isinstance(value, dict):
        keys = set(value)
        if keys != {"red", "green", "blue"}:
            raise TextStyleError(_rgb_help(label))
        return {
            "red": _channel(value["red"], label, "red"),
            "green": _channel(value["green"], label, "green"),
            "blue": _channel(value["blue"], label, "blue"),
        }
    raise TextStyleError(_rgb_help(label))


def update_text_style_request(
    start_index: int,
    end_index: int,
    *,
    color: Any = None,
    background_color: Any = None,
    bold: bool | None = None,
    label: str = "updateTextStyle",
) -> dict[str, Any]:
    """One ``updateTextStyle`` request.

    ``start_index`` and ``end_index`` are UTF-16 code units (Docs API indexes).
    The range is half-open. Pass ``color`` / ``background_color`` as ``#RRGGBB``
    or RGB floats from 0 to 1. ``background_color`` is a character highlight,
    not paragraph shading. Only the fields you set are written.
    """
    if isinstance(start_index, bool) or isinstance(end_index, bool):
        raise TextStyleError(f"{label} indexes must be integers.")
    if not isinstance(start_index, int) or not isinstance(end_index, int):
        raise TextStyleError(f"{label} indexes must be integers.")
    if start_index < 0 or end_index <= start_index:
        raise TextStyleError(
            f"{label} range must be non-empty (endIndex is exclusive, UTF-16)."
        )

    text_style: dict[str, Any] = {}
    fields: list[str] = []
    if bold is not None:
        if not isinstance(bold, bool):
            raise TextStyleError(f"{label} bold must be a boolean.")
        text_style["bold"] = bold
        fields.append("bold")
    if color is not None:
        text_style["foregroundColor"] = {
            "color": {"rgbColor": parse_rgb(color, label=f"{label} color")}
        }
        fields.append("foregroundColor")
    if background_color is not None:
        text_style["backgroundColor"] = {
            "color": {
                "rgbColor": parse_rgb(
                    background_color, label=f"{label} backgroundColor"
                )
            }
        }
        fields.append("backgroundColor")
    if not fields:
        raise TextStyleError(f"{label} needs color, backgroundColor, or bold.")

    return {
        "updateTextStyle": {
            "range": {"startIndex": start_index, "endIndex": end_index},
            "textStyle": text_style,
            "fields": ",".join(fields),
        }
    }


def update_text_style_heading_link_request(
    start_index: int,
    end_index: int,
    heading_id: str,
    *,
    label: str = "updateTextStyle",
) -> dict[str, Any]:
    """Link a text range to a heading Docs already assigned.

    ``heading_id`` is ``paragraphStyle.headingId`` from ``documents.get``.
    That property is read-only. This request does not create a bookmark and
    does not create a named range. ``fields`` is ``link`` only, so a color
    written earlier on a different range stays put. Docs underlines the
    linked range and sends the click to that heading.
    """
    if isinstance(start_index, bool) or isinstance(end_index, bool):
        raise TextStyleError(f"{label} indexes must be integers.")
    if not isinstance(start_index, int) or not isinstance(end_index, int):
        raise TextStyleError(f"{label} indexes must be integers.")
    if start_index < 0 or end_index <= start_index:
        raise TextStyleError(
            f"{label} range must be non-empty (endIndex is exclusive, UTF-16)."
        )
    if not isinstance(heading_id, str) or not heading_id.strip():
        raise TextStyleError(
            f"{label} heading id is missing. "
            "Refusing to invent a bookmark or heading id."
        )
    return {
        "updateTextStyle": {
            "range": {"startIndex": start_index, "endIndex": end_index},
            "textStyle": {"link": {"heading": {"id": heading_id}}},
            "fields": "link",
        }
    }


def _parse_hex(value: str, label: str) -> dict[str, float]:
    raw = value.strip()
    if raw.startswith("#"):
        raw = raw[1:]
    if len(raw) == 3 and all(ch in _HEX_DIGITS for ch in raw):
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6 or any(ch not in _HEX_DIGITS for ch in raw):
        raise TextStyleError(_rgb_help(label))
    channels = [int(raw[index : index + 2], 16) / 255.0 for index in (0, 2, 4)]
    return {"red": channels[0], "green": channels[1], "blue": channels[2]}


def _channel(value: Any, label: str, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TextStyleError(
            f"{label} {name} must be a float from 0 to 1. " + _rgb_help(label)
        )
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise TextStyleError(
            f"{label} {name} must be from 0 to 1. Docs rgbColor uses that range. "
            "Use #RRGGBB for 8-bit channels, not a 0–255 number."
        )
    return number


def _rgb_help(label: str) -> str:
    return (
        f"{label} must be #RGB, #RRGGBB, or RGB floats from 0 to 1 "
        "({red, green, blue} or [red, green, blue]). "
        "Named colors are not a palette."
    )
