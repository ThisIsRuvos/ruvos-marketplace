"""drive.file upload then insertInlineImage. No caller-supplied hosted URL."""

from __future__ import annotations

import base64
import json
import struct

import httpx
import pytest

from ruvos_google_docs_mcp.blocks import BlockError
from ruvos_google_docs_mcp.config import (
    DRIVE_FILE_SCOPE,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_PIXELS,
)
from ruvos_google_docs_mcp.docs_client import (
    DocsApiError,
    _parse_response,
    insert_inline_image,
    validate_batch_requests,
)
from ruvos_google_docs_mcp.images import (
    build_insert_inline_image_request,
    drive_inline_image_uri,
    prepare_image,
    resolve_image_index,
)

FILE_ID = "1a2b3c4d5e6f7g8h9i"
DOC_ID = "abcd1234ef"


def _png(width: int = 1, height: int = 1) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    )


def _jpeg(width: int = 20, height: int = 10) -> bytes:
    # SOF length includes itself. 8 bytes covers precision, height, and width.
    return bytes(
        [
            0xFF,
            0xD8,
            0xFF,
            0xC0,
            0x00,
            0x08,
            0x08,
            (height >> 8) & 0xFF,
            height & 0xFF,
            (width >> 8) & 0xFF,
            width & 0xFF,
            0x00,
        ]
    )


def _gif(width: int = 4, height: int = 6) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height)


def test_prepare_accepts_png_jpeg_gif_and_data_url() -> None:
    png = prepare_image(image_base64=base64.b64encode(_png(2, 3)).decode())
    assert png.mime_type == "image/png"
    assert (png.width_px, png.height_px) == (2, 3)
    assert png.filename.endswith(".png")

    jpeg = prepare_image(image_base64=base64.b64encode(_jpeg()).decode())
    assert jpeg.mime_type == "image/jpeg"
    assert (jpeg.width_px, jpeg.height_px) == (20, 10)

    gif = prepare_image(image_base64=base64.b64encode(_gif()).decode())
    assert gif.mime_type == "image/gif"

    data_url = "data:image/png;base64," + base64.b64encode(_png()).decode()
    assert prepare_image(image_base64=data_url).mime_type == "image/png"


def test_prepare_rejects_hosted_url_and_other_formats() -> None:
    with pytest.raises(BlockError, match="hosted image URL"):
        prepare_image(image_base64="https://example.com/diagram.png")
    with pytest.raises(BlockError, match="hosted image URL"):
        prepare_image(image_path="https://cdn.example.com/a.png")
    with pytest.raises(BlockError, match="hosted image URL"):
        prepare_image()
    with pytest.raises(BlockError, match="not both"):
        prepare_image(image_base64="aaaa", image_path="a.png")
    with pytest.raises(BlockError, match="PNG, JPEG, or GIF"):
        prepare_image(image_base64=base64.b64encode(b"RIFF\x00\x00\x00\x00WEBP").decode())
    with pytest.raises(BlockError, match="PNG, JPEG, or GIF"):
        prepare_image(image_base64=base64.b64encode(b"<svg></svg>").decode())


def test_prepare_rejects_oversize_and_too_many_pixels() -> None:
    huge = _png() + b"\x00" * MAX_IMAGE_BYTES
    with pytest.raises(BlockError, match="5 MiB"):
        prepare_image(image_base64=base64.b64encode(huge).decode())

    over_pixels = 5_000 * 5_001
    assert over_pixels > MAX_IMAGE_PIXELS
    with pytest.raises(BlockError, match="25"):
        prepare_image(image_base64=base64.b64encode(_png(5000, 5001)).decode())

    at_limit = prepare_image(image_base64=base64.b64encode(_png(5000, 5000)).decode())
    assert at_limit.width_px * at_limit.height_px == MAX_IMAGE_PIXELS


def test_image_path_reads_local_png(tmp_path) -> None:
    path = tmp_path / "diagram.png"
    path.write_bytes(_png(8, 9))
    image = prepare_image(image_path=str(path))
    assert image.mime_type == "image/png"
    assert (image.width_px, image.height_px) == (8, 9)

    text = tmp_path / "note.txt"
    text.write_bytes(b"hello")
    with pytest.raises(BlockError, match="png"):
        prepare_image(image_path=str(text))


def test_drive_uri_comes_from_file_id_not_a_caller_url() -> None:
    uri = drive_inline_image_uri(FILE_ID)
    assert uri == f"https://lh3.googleusercontent.com/d/{FILE_ID}"
    with pytest.raises(BlockError, match="hosted image URL"):
        drive_inline_image_uri("https://example.com/diagram.png")
    request = build_insert_inline_image_request(
        uri=uri,
        index=1,
        width_pt=120,
        height_pt=80,
    )
    assert validate_batch_requests([request]) == [request]
    assert request["insertInlineImage"]["objectSize"]["width"]["unit"] == "PT"
    native = build_insert_inline_image_request(uri=uri, index=1)
    assert "objectSize" not in native["insertInlineImage"]
    with pytest.raises(BlockError, match="hosted image URL"):
        build_insert_inline_image_request(
            uri="https://example.com/diagram.png",
            index=1,
        )


def test_index_defaults_to_end_of_body() -> None:
    document = {"body": {"content": [{"endIndex": 12}]}}
    assert resolve_image_index(document, None) == 11
    assert resolve_image_index(document, 4) == 4
    with pytest.raises(BlockError, match="1 through 11"):
        resolve_image_index(document, 12)


class _Response:
    def __init__(self, status_code: int, payload: dict | None = None) -> None:
        self.status_code = status_code
        if payload is None:
            self.content = b""
            self.text = ""
            self._payload = None
        else:
            raw = json.dumps(payload).encode()
            self.content = raw
            self.text = raw.decode()
            self._payload = payload

    def json(self) -> dict:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _install_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_batch: bool = False,
    fail_delete: bool = False,
    fail_share: bool = False,
) -> list[dict]:
    calls: list[dict] = []

    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, method, url, headers=None, json=None, params=None, content=None):
            calls.append(
                {
                    "method": method,
                    "url": url,
                    "json": json,
                    "params": params,
                    "content": content,
                }
            )
            if "upload/drive" in url:
                return _Response(200, {"id": FILE_ID})
            if str(url).endswith("/permissions"):
                if fail_share:
                    return _Response(
                        403,
                        {
                            "error": {
                                "message": (
                                    "Bad Request. User message: You cannot share "
                                    "this item because it has been prevented by a "
                                    "domain policy. "
                                    f"https://lh3.googleusercontent.com/d/{FILE_ID}"
                                )
                            }
                        },
                    )
                return _Response(200, {"id": "perm1"})
            if method == "DELETE":
                if fail_delete:
                    return _Response(
                        500,
                        {"error": {"message": "delete failed"}},
                    )
                return _Response(204)
            if method == "GET" and "docs.googleapis.com" in url:
                return _Response(
                    200,
                    {
                        "documentId": DOC_ID,
                        "title": "Docs MCP sample",
                        "body": {"content": [{"endIndex": 2, "sectionBreak": {}}]},
                    },
                )
            if ":batchUpdate" in url:
                if fail_batch:
                    return _Response(
                        400,
                        {
                            "error": {
                                "message": (
                                    "bad image "
                                    f"https://lh3.googleusercontent.com/d/{FILE_ID}"
                                )
                            }
                        },
                    )
                return _Response(
                    200,
                    {"replies": [{"insertInlineImage": {"objectId": "obj.1"}}]},
                )
            raise AssertionError(f"unexpected {method} {url}")

    monkeypatch.setattr(
        "ruvos_google_docs_mcp.docs_client.httpx.AsyncClient",
        _Client,
    )
    return calls


@pytest.mark.asyncio
async def test_insert_uploads_with_drive_file_then_inserts_inline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_client(monkeypatch)
    png = _png(3, 4)
    result = await insert_inline_image(
        "user-token",
        DOC_ID,
        image_base64=base64.b64encode(png).decode(),
        width_pt=360,
    )

    methods = [(call["method"], call["url"]) for call in calls]
    assert methods[0][0] == "GET"
    assert "documents/" in methods[0][1]
    assert methods[1] == (
        "POST",
        "https://www.googleapis.com/upload/drive/v3/files",
    )
    upload = calls[1]
    assert upload["params"]["uploadType"] == "multipart"
    assert b"image/png" in upload["content"]
    assert b'"mimeType": "image/png"' in upload["content"]
    assert png in upload["content"]
    assert b"https://" not in upload["content"]

    permission = calls[2]
    assert permission["method"] == "POST"
    assert permission["url"] == (
        f"https://www.googleapis.com/drive/v3/files/{FILE_ID}/permissions"
    )
    assert permission["json"] == {
        "type": "anyone",
        "role": "reader",
        "allowFileDiscovery": False,
    }

    batch = calls[3]
    assert batch["url"].endswith(f"/documents/{DOC_ID}:batchUpdate")
    image_request = batch["json"]["requests"][0]["insertInlineImage"]
    assert image_request["uri"] == f"https://lh3.googleusercontent.com/d/{FILE_ID}"
    assert image_request["location"] == {"index": 1}
    assert image_request["objectSize"]["width"] == {"magnitude": 360.0, "unit": "PT"}
    assert "height" not in image_request["objectSize"]

    assert calls[4]["method"] == "DELETE"
    assert calls[4]["url"] == f"https://www.googleapis.com/drive/v3/files/{FILE_ID}"

    assert result["documentId"] == DOC_ID
    assert result["objectId"] == "obj.1"
    assert result["mimeType"] == "image/png"
    assert result["stagingFileDeleted"] is True
    assert result["widthPt"] == 360
    assert "hosted image URL was not used" in result["message"]
    assert "stagingFileId" not in result


@pytest.mark.asyncio
async def test_insert_deletes_staging_file_when_docs_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_client(monkeypatch, fail_batch=True)
    with pytest.raises(DocsApiError, match="bad image") as caught:
        await insert_inline_image(
            "user-token",
            DOC_ID,
            image_base64=base64.b64encode(_png()).decode(),
        )
    assert calls[-1]["method"] == "DELETE"
    assert FILE_ID in calls[-1]["url"]
    assert "googleusercontent" not in str(caught.value)
    assert "https://" not in str(caught.value)
    assert not any(":batchUpdate" in call["url"] and call is calls[-1] for call in calls)


@pytest.mark.asyncio
async def test_link_share_policy_fails_closed_and_deletes_staging_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_client(monkeypatch, fail_share=True)
    with pytest.raises(DocsApiError, match="Refusing to insert") as caught:
        await insert_inline_image(
            "user-token",
            DOC_ID,
            image_base64=base64.b64encode(_png()).decode(),
        )
    assert "Workspace policy blocked" in str(caught.value)
    assert "googleusercontent" not in str(caught.value)
    assert "https://" not in str(caught.value)
    assert not any(":batchUpdate" in call["url"] for call in calls)
    assert calls[-1]["method"] == "DELETE"
    assert FILE_ID in calls[-1]["url"]


def test_log_filter_redacts_share_url_and_keeps_file_id() -> None:
    import logging

    from ruvos_google_docs_mcp.auth import _RedactSensitiveFilter

    uri = f"https://lh3.googleusercontent.com/d/{FILE_ID}"
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="uploaded %s file %s",
        args=(uri, FILE_ID),
        exc_info=None,
    )
    assert _RedactSensitiveFilter().filter(record)
    rendered = record.getMessage()
    assert "googleusercontent" not in rendered
    assert "https://" not in rendered
    assert FILE_ID in rendered
    assert "[REDACTED]" in rendered


@pytest.mark.asyncio
async def test_insert_warns_when_staging_file_remains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_client(monkeypatch, fail_delete=True)
    result = await insert_inline_image(
        "user-token",
        DOC_ID,
        image_base64=base64.b64encode(_gif()).decode(),
    )
    assert result["stagingFileDeleted"] is False
    assert result["stagingFileId"] == FILE_ID
    assert "Delete that file" in result["warning"]
    assert result["mimeType"] == "image/gif"


def test_drive_403_tells_user_to_reconnect_for_drive_file() -> None:
    response = httpx.Response(
        403,
        json={"error": {"message": "Request had insufficient authentication scopes."}},
    )
    with pytest.raises(DocsApiError, match=DRIVE_FILE_SCOPE) as caught:
        _parse_response(response, api="drive")
    assert caught.value.status_code == 403
    assert "Full drive scope is not used" in str(caught.value)
