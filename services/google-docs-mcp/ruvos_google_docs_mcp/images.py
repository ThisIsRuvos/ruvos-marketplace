"""Validate local image bytes and build an insertInlineImage request.

The caller supplies bytes (base64) or a file on this MCP host. A hosted image
URL is rejected. Drive upload and the Docs batchUpdate live in docs_client.
"""

from __future__ import annotations

import base64
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ruvos_google_docs_mcp.blocks import BlockError
from ruvos_google_docs_mcp.config import (
    IMAGE_MIME_GIF,
    IMAGE_MIME_JPEG,
    IMAGE_MIME_PNG,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_DIMENSION_PT,
    MAX_IMAGE_PIXELS,
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_IMAGE_SUFFIXES = {
    ".png": IMAGE_MIME_PNG,
    ".jpg": IMAGE_MIME_JPEG,
    ".jpeg": IMAGE_MIME_JPEG,
    ".gif": IMAGE_MIME_GIF,
}
_MIME_EXTENSION = {
    IMAGE_MIME_PNG: ".png",
    IMAGE_MIME_JPEG: ".jpg",
    IMAGE_MIME_GIF: ".gif",
}
# Standard base64 expands 3 bytes to 4 chars. Leave room for a data-URL prefix.
_MAX_BASE64_CHARS = ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 256

_JPEG_SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """Bytes ready to upload with drive.file."""

    content: bytes
    mime_type: str
    filename: str
    width_px: int
    height_px: int


def prepare_image(
    *,
    image_base64: str | None = None,
    image_path: str | None = None,
) -> PreparedImage:
    """Load exactly one of base64 bytes or a server-local image path."""
    has_base64 = image_base64 is not None
    has_path = image_path is not None
    if has_base64 and has_path:
        raise BlockError("Pass image_base64 or image_path, not both.")
    if not has_base64 and not has_path:
        raise BlockError(
            "Pass image_base64 or image_path. A hosted image URL is not accepted."
        )
    if has_path:
        content = _read_image_path(image_path or "")
    else:
        content = _decode_image_base64(image_base64 or "")
    return _prepare_content(content)


def drive_inline_image_uri(file_id: str) -> str:
    """Fetch URI for a Drive file this app just uploaded.

    insertInlineImage only accepts a URI. The Docs API fetches that URI
    without the user token, so the staging file is briefly shared as
    anyone-with-the-link and then deleted. Callers never supply this URI.
    """
    if not isinstance(file_id, str) or not file_id:
        raise BlockError("Drive upload did not return a file id.")
    if file_id.startswith(("http://", "https://")) or "/" in file_id or " " in file_id:
        raise BlockError("Refusing to insert a hosted image URL.")
    if not all(char.isalnum() or char in "-_" for char in file_id):
        raise BlockError("Drive upload returned an unusable file id.")
    if not 10 <= len(file_id) <= 128:
        raise BlockError("Drive upload returned an unusable file id.")
    return f"https://lh3.googleusercontent.com/d/{file_id}"


def resolve_image_index(document: dict[str, Any], index: int | None) -> int:
    """Pick a body index. The default is just before the final newline."""
    from ruvos_google_docs_mcp.blocks import body_end_index

    end = body_end_index(document)
    last = max(end - 1, 1)
    if index is None:
        return last
    if isinstance(index, bool) or not isinstance(index, int):
        raise BlockError("index must be an integer Docs body location.")
    if index < 1 or index > last:
        raise BlockError(
            f"index must be from 1 through {last} "
            "(the final body newline cannot hold an image)."
        )
    return index


def normalize_image_points(name: str, value: float | None) -> float | None:
    """Return a point size, or None when the caller omitted it."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BlockError(f"{name} must be a number of points (PT).")
    number = float(value)
    if (
        not math.isfinite(number)
        or number <= 0
        or number > MAX_IMAGE_DIMENSION_PT
    ):
        raise BlockError(
            f"{name} must be greater than 0 and at most {MAX_IMAGE_DIMENSION_PT:g} points."
        )
    return number


def build_insert_inline_image_request(
    *,
    uri: str,
    index: int,
    width_pt: float | None = None,
    height_pt: float | None = None,
) -> dict[str, Any]:
    """One allowlisted insertInlineImage request. Size is optional."""
    if not isinstance(uri, str) or not uri.startswith("https://lh3.googleusercontent.com/d/"):
        raise BlockError("Refusing to insert a hosted image URL.")
    image: dict[str, Any] = {
        "location": {"index": index},
        "uri": uri,
    }
    size: dict[str, Any] = {}
    if width_pt is not None:
        size["width"] = {"magnitude": width_pt, "unit": "PT"}
    if height_pt is not None:
        size["height"] = {"magnitude": height_pt, "unit": "PT"}
    if size:
        image["objectSize"] = size
    return {"insertInlineImage": image}


def _prepare_content(content: bytes) -> PreparedImage:
    if not isinstance(content, (bytes, bytearray)):
        raise BlockError("Image content must be bytes.")
    payload = bytes(content)
    if not payload:
        raise BlockError("Image is empty.")
    if len(payload) > MAX_IMAGE_BYTES:
        raise BlockError(
            f"Image is {len(payload)} bytes. The limit is {MAX_IMAGE_BYTES} bytes (5 MiB)."
        )
    mime_type, width_px, height_px = _sniff_image(payload)
    if width_px < 1 or height_px < 1:
        raise BlockError("Image dimensions must be at least 1 pixel.")
    if width_px * height_px > MAX_IMAGE_PIXELS:
        raise BlockError(
            f"Image is {width_px}x{height_px} pixels. "
            f"The Docs limit is {MAX_IMAGE_PIXELS} pixels."
        )
    extension = _MIME_EXTENSION[mime_type]
    return PreparedImage(
        content=payload,
        mime_type=mime_type,
        filename=f"ruvos-inline-image{extension}",
        width_px=width_px,
        height_px=height_px,
    )


def _decode_image_base64(value: str) -> bytes:
    if not isinstance(value, str):
        raise BlockError("image_base64 must be a string.")
    raw = value.strip()
    if raw.lower().startswith(("http://", "https://")):
        raise BlockError(
            "A hosted image URL is not accepted. Pass image bytes as image_base64 "
            "or a local image_path."
        )
    if raw.lower().startswith("data:"):
        comma = raw.find(",")
        header = raw[:comma].lower() if comma >= 0 else ""
        if comma < 0 or ";base64" not in header:
            raise BlockError("data URL images must be base64 (data:image/...;base64,...).")
        raw = raw[comma + 1 :]
    compact = "".join(raw.split())
    if not compact:
        raise BlockError("image_base64 is empty.")
    if len(compact) > _MAX_BASE64_CHARS:
        raise BlockError(
            f"image_base64 is too large. The decoded image must be at most "
            f"{MAX_IMAGE_BYTES} bytes (5 MiB)."
        )
    padded = compact + ("=" * (-len(compact) % 4))
    try:
        decoded = base64.b64decode(padded, validate=True)
    except Exception:
        try:
            decoded = base64.urlsafe_b64decode(padded)
        except Exception as exc:
            raise BlockError("image_base64 is not valid base64.") from exc
    return decoded


def _read_image_path(path: str) -> bytes:
    if not isinstance(path, str):
        raise BlockError("image_path must be a string.")
    raw = path.strip()
    if not raw or "\x00" in raw:
        raise BlockError("image_path must be a non-empty file path.")
    if raw.lower().startswith(("http://", "https://")):
        raise BlockError(
            "A hosted image URL is not accepted. Pass image bytes as image_base64 "
            "or a local image_path."
        )
    candidate = Path(raw).expanduser()
    suffix = candidate.suffix.lower()
    if suffix not in _IMAGE_SUFFIXES:
        raise BlockError("image_path must be a .png, .jpg, .jpeg, or .gif file.")
    if not candidate.is_file():
        raise BlockError(
            "image_path is not a file on the MCP server. "
            "Remote Connect should pass image_base64 of the local PNG instead."
        )
    size = candidate.stat().st_size
    if size > MAX_IMAGE_BYTES:
        raise BlockError(
            f"Image is {size} bytes. The limit is {MAX_IMAGE_BYTES} bytes (5 MiB)."
        )
    return candidate.read_bytes()


def _sniff_image(payload: bytes) -> tuple[str, int, int]:
    if payload.startswith(_PNG_SIGNATURE):
        return IMAGE_MIME_PNG, *_png_size(payload)
    if payload.startswith(b"\xff\xd8\xff"):
        return IMAGE_MIME_JPEG, *_jpeg_size(payload)
    if payload.startswith((b"GIF87a", b"GIF89a")):
        return IMAGE_MIME_GIF, *_gif_size(payload)
    raise BlockError(
        "Image must be PNG, JPEG, or GIF. WebP, SVG, BMP, and other formats are rejected."
    )


def _png_size(payload: bytes) -> tuple[int, int]:
    if len(payload) < 24 or payload[12:16] != b"IHDR":
        raise BlockError("PNG is missing an IHDR header.")
    width, height = struct.unpack(">II", payload[16:24])
    return width, height


def _gif_size(payload: bytes) -> tuple[int, int]:
    if len(payload) < 10:
        raise BlockError("GIF header is truncated.")
    width, height = struct.unpack("<HH", payload[6:10])
    return width, height


def _jpeg_size(payload: bytes) -> tuple[int, int]:
    offset = 2
    limit = len(payload)
    while offset + 3 < limit:
        if payload[offset] != 0xFF:
            raise BlockError("JPEG is missing a start-of-frame marker.")
        while offset < limit and payload[offset] == 0xFF:
            offset += 1
        if offset >= limit:
            break
        marker = payload[offset]
        offset += 1
        if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            continue
        if offset + 1 >= limit:
            break
        segment_length = struct.unpack(">H", payload[offset : offset + 2])[0]
        if segment_length < 2 or offset + segment_length > limit:
            break
        if marker in _JPEG_SOF_MARKERS:
            if segment_length < 7:
                break
            height, width = struct.unpack(">HH", payload[offset + 3 : offset + 7])
            return width, height
        offset += segment_length
    raise BlockError("JPEG is missing a start-of-frame marker.")
