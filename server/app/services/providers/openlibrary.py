from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import httpx

from ...isbn import isbn13_to_isbn10
from .base import BookMetadata, ProviderError

_USER_AGENT = "family-library/0.2"

ClientProvider = Callable[[], AbstractAsyncContextManager[httpx.AsyncClient]]


def parse_openlibrary_json(payload: dict, isbn: str) -> BookMetadata | None:
    matched_isbn = isbn
    entry = payload.get(f"ISBN:{isbn}")
    if not isinstance(entry, dict):
        isbn10 = isbn13_to_isbn10(isbn)
        if isbn10:
            candidate = payload.get(f"ISBN:{isbn10}")
            if isinstance(candidate, dict):
                entry = candidate
                matched_isbn = isbn10
    if not isinstance(entry, dict):
        return None
    title = (entry.get("title") or "").strip()
    if not title:
        return None

    authors_raw = entry.get("authors") or []
    author_names = [
        a.get("name", "").strip()
        for a in authors_raw
        if isinstance(a, dict) and a.get("name", "").strip()
    ]

    publishers_raw = entry.get("publishers") or []
    publisher = None
    for pub in publishers_raw:
        if isinstance(pub, dict) and (pub.get("name") or "").strip():
            publisher = pub["name"].strip()
            break

    cover_obj = entry.get("cover") if isinstance(entry.get("cover"), dict) else {}
    cover_url = (
        cover_obj.get("large")
        or cover_obj.get("medium")
        or f"https://covers.openlibrary.org/b/isbn/{matched_isbn}-L.jpg?default=false"
    )

    pages = entry.get("number_of_pages")
    subtitle = (entry.get("subtitle") or "").strip() or None
    pub_date = (entry.get("publish_date") or "").strip() or None

    tags: list[str] = []
    seen: set[str] = set()
    for subject in entry.get("subjects") or []:
        if isinstance(subject, dict):
            name = (subject.get("name") or "").strip()
            if name and name not in seen:
                seen.add(name)
                tags.append(name)
                if len(tags) >= 10:
                    break

    return BookMetadata(
        isbn=isbn,
        title=title,
        subtitle=subtitle,
        author=" / ".join(author_names) if author_names else None,
        publisher=publisher,
        pub_date=pub_date,
        pages=str(pages) if pages is not None else None,
        cover_url=cover_url,
        tags=tags,
        source="openlibrary",
    )


class OpenLibraryProvider:
    name = "openlibrary"

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        client_provider: ClientProvider | None = None,
    ) -> None:
        if (client is None) == (client_provider is None):
            raise ValueError("必须且只能提供 client 或 client_provider 之一")
        self._client = client
        self._client_provider = client_provider

    async def fetch_by_isbn(self, isbn: str) -> BookMetadata | None:
        isbn10 = isbn13_to_isbn10(isbn)
        bibkeys = f"ISBN:{isbn},ISBN:{isbn10}" if isbn10 else f"ISBN:{isbn}"
        url = (
            f"https://openlibrary.org/api/books"
            f"?bibkeys={bibkeys}&format=json&jscmd=data"
        )
        if self._client_provider is not None:
            async with self._client_provider() as client:
                resp = await client.get(
                    url,
                    headers={"User-Agent": _USER_AGENT},
                    follow_redirects=True,
                )
        else:
            assert self._client is not None
            resp = await self._client.get(
                url,
                headers={"User-Agent": _USER_AGENT},
                follow_redirects=True,
            )
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ProviderError(f"Open Library 返回 HTTP {resp.status_code}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderError("Open Library 响应 JSON 解析失败") from exc
        if not isinstance(payload, dict):
            raise ProviderError("Open Library 响应格式异常")

        return parse_openlibrary_json(payload, isbn)
