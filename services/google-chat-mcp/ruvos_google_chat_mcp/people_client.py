"""User-scoped People API client (Directory search only — no contacts fallback)."""

from __future__ import annotations

from typing import Any

import httpx

from ruvos_google_chat_mcp.config import DIRECTORY_READONLY_SCOPE, PEOPLE_API_URL


class PeopleApiError(Exception):
    """Raised when the People API returns an error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


async def search_directory_people(
    access_token: str,
    query: str,
    *,
    page_size: int = 25,
    page_token: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Search Workspace directory for people matching a free-text query.

    Uses directory.readonly only (Arch lock: no contacts.readonly fallback).
    """
    params: list[tuple[str, str | int]] = [
        ("query", query),
        ("readMask", "names,emailAddresses"),
        ("sources", "DIRECTORY_SOURCE_TYPE_DOMAIN_PROFILE"),
        ("pageSize", min(max(page_size, 1), 500)),
    ]
    if page_token:
        params.append(("pageToken", page_token))

    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            f"{PEOPLE_API_URL}/people:searchDirectoryPeople",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
        )

    if response.status_code == 401:
        raise PeopleApiError(
            "Google authentication failed or token expired. Reconnect in Cursor.",
            status_code=401,
        )

    if response.status_code == 403:
        raise PeopleApiError(
            f"Directory search requires OAuth scope {DIRECTORY_READONLY_SCOPE}. "
            "Disconnect and reconnect Google Chat in Cursor to re-consent.",
            status_code=403,
        )

    if response.status_code >= 400:
        detail = _extract_error_message(response)
        raise PeopleApiError(
            f"People API error (HTTP {response.status_code}): {detail}",
            status_code=response.status_code,
        )

    body = response.json()
    people = body.get("people") or []
    results: list[dict[str, Any]] = []

    for person in people:
        normalized = _normalize_person(person)
        if normalized.get("email"):
            results.append(normalized)

    return {
        "people": results,
        "nextPageToken": body.get("nextPageToken"),
    }


def _normalize_person(person: dict[str, Any]) -> dict[str, Any]:
    display_name = None
    for name_entry in person.get("names") or []:
        display_name = name_entry.get("displayName") or name_entry.get(
            "unstructuredName"
        )
        if display_name:
            break

    email = None
    for email_entry in person.get("emailAddresses") or []:
        value = email_entry.get("value")
        if value:
            email = value
            break

    result: dict[str, Any] = {
        "displayName": display_name or email or "Unknown",
        "email": email,
    }
    if person.get("resourceName"):
        result["resourceName"] = person["resourceName"]
    return result


def _extract_error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error", {})
        if isinstance(error, dict):
            return error.get("message", response.text)
    except Exception:
        pass
    return response.text or "unknown error"
