from __future__ import annotations

import json

import httpx

from .base import BookMetadata, ProviderError


def _extract_first_picture(pictures: object) -> str | None:
    if isinstance(pictures, str):
        stripped = pictures.strip()
        if not stripped:
            return None
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                return None
            return _extract_first_picture(parsed)
        return stripped if stripped.startswith(("http://", "https://")) else None
    if isinstance(pictures, list):
        for item in pictures:
            if isinstance(item, str) and item.strip().startswith(("http://", "https://")):
                return item.strip()
    return None


def _format_price(raw_price: object) -> str | None:
    if raw_price is None or raw_price == "":
        return None
    if isinstance(raw_price, int):
        return f"{raw_price / 100:.2f}元"
    if isinstance(raw_price, float):
        return f"{raw_price:.2f}元"
    text = str(raw_price).strip()
    return text or None


def parse_isbn_work_json(payload: dict, isbn: str) -> BookMetadata | None:
    if payload.get("code") != 0:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None

    title = str(data.get("bookName") or "").strip()
    if not title:
        return None

    return BookMetadata(
        isbn=isbn,
        title=title,
        author=str(data.get("author") or "").strip() or None,
        publisher=str(data.get("press") or "").strip() or None,
        pub_date=str(data.get("pressDate") or "").strip() or None,
        price=_format_price(data.get("price")),
        description=str(data.get("bookDesc") or "").strip() or None,
        cover_url=_extract_first_picture(data.get("pictures")),
        source="isbn_work",
    )


class IsbnWorkProvider:
    name = "isbn_work"

    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    async def fetch_by_isbn(self, isbn: str) -> BookMetadata | None:
        resp = await self._client.get(
            "https://data.isbn.work/openApi/getInfoByIsbn",
            params={"isbn": isbn, "appKey": self._api_key},
            follow_redirects=True,
        )
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ProviderError(f"isbn.work 返回 HTTP {resp.status_code}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderError("isbn.work 响应 JSON 解析失败") from exc
        if not isinstance(payload, dict):
            raise ProviderError("isbn.work 响应格式异常")

        return parse_isbn_work_json(payload, isbn)
