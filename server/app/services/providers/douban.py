from __future__ import annotations

import asyncio
import html
import json
import re
import time

import httpx
from bs4 import BeautifulSoup

from .base import BookMetadata, ProviderError

_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_INFO_LABELS = {
    "作者": "author",
    "译者": "translator",
    "出版社": "publisher",
    "出版年": "pub_date",
    "出版时间": "pub_date",
    "页数": "pages",
    "定价": "price",
    "副标题": "subtitle",
    "原作名": "original_title",
    "ISBN": "isbn",
}


def _clean_text(value: str | None) -> str | None:
    if not value:
        return None
    text = html.unescape(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _clean_people(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    parts = [p.strip() for p in re.split(r"\s*/\s*", cleaned) if p.strip()]
    return " / ".join(parts) if parts else None


def _parse_info_block(soup: BeautifulSoup) -> dict[str, str]:
    info_el = soup.find("div", id="info")
    if info_el is None:
        return {}

    fields: dict[str, str] = {}
    current_label: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        nonlocal current_label, buffer
        if current_label is None:
            buffer = []
            return
        raw = " ".join(buffer)
        raw = raw.lstrip(":：").strip()
        cleaned = _clean_text(raw)
        if cleaned and current_label in _INFO_LABELS:
            key = _INFO_LABELS[current_label]
            if key not in fields:
                fields[key] = cleaned
        current_label = None
        buffer = []

    # Flatten direct span.pl labels and following siblings until <br> or next label
    for child in list(info_el.children):
        name = getattr(child, "name", None)
        if name == "br":
            flush()
            continue

        if name == "span" and "pl" in (child.get("class") or []):
            flush()
            label_text = child.get_text(" ", strip=True).rstrip(":：").strip()
            if label_text in _INFO_LABELS:
                current_label = label_text
            continue

        if name == "span":
            inner_label = child.find("span", class_="pl")
            if inner_label is not None:
                flush()
                label_text = inner_label.get_text(" ", strip=True).rstrip(":：").strip()
                inner_label.extract()
                if label_text in _INFO_LABELS:
                    current_label = label_text
                    rest = child.get_text(" ", strip=True)
                    if rest:
                        buffer.append(rest)
                continue

        text = child.get_text(" ", strip=True) if name else str(child).strip()
        if text and current_label is not None:
            buffer.append(text)

    flush()
    return fields


def _parse_ld_json(soup: BeautifulSoup) -> dict:
    script = soup.find("script", attrs={"type": "application/ld+json"})
    if script is None or not script.string:
        return {}
    try:
        parsed = json.loads(script.string, strict=False)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_intro(soup: BeautifulSoup) -> str | None:
    report = soup.find("div", id="link-report")
    if report is None:
        return None
    intro = report.select_one(".all.hidden .intro") or report.select_one(".intro")
    if intro is None:
        return None
    paragraphs = [_clean_text(p.get_text(" ", strip=True)) for p in intro.find_all("p")]
    paragraphs = [p for p in paragraphs if p]
    if paragraphs:
        return "\n".join(paragraphs)
    return _clean_text(intro.get_text(" ", strip=True))


def _parse_cover_url(soup: BeautifulSoup) -> str | None:
    meta = soup.find("meta", attrs={"property": "og:image"})
    if meta is None:
        return None
    url = (meta.get("content") or "").strip()
    if not url or "book-default" in url or "update_image" in url:
        return None
    return url


_CRITERIA_RE = re.compile(r"""criteria\s*=\s*['"]([^'"]+)['"]""")


def _parse_tags(html_text: str, soup: BeautifulSoup) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()

    def add_tag(raw: str | None) -> None:
        cleaned = _clean_text(raw)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tags.append(cleaned)

    match = _CRITERIA_RE.search(html_text)
    if match:
        for segment in match.group(1).split("|"):
            if segment.startswith("7:"):
                add_tag(segment[2:])

    if not tags:
        for el in soup.select("#db-tags-section a.tag"):
            add_tag(el.get_text(" ", strip=True))

    return tags


def _parse_rating(soup: BeautifulSoup) -> float | None:
    el = soup.select_one("strong.rating_num")
    if el is None:
        return None
    raw = el.get_text(strip=True)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def parse_douban_html(
    html_text: str,
    isbn: str,
    page_url: str | None = None,
) -> BookMetadata | None:
    """Parse a Douban book detail page into BookMetadata."""
    soup = BeautifulSoup(html_text, "html.parser")
    ld = _parse_ld_json(soup)
    info = _parse_info_block(soup)

    title = _clean_text(ld.get("name")) if isinstance(ld.get("name"), str) else None
    if not title:
        h1_span = soup.select_one("h1 span")
        title = _clean_text(h1_span.get_text(" ", strip=True)) if h1_span else None
    if not title:
        return None

    author: str | None = None
    ld_authors = ld.get("author")
    if isinstance(ld_authors, list):
        names = [
            _clean_text(a.get("name"))
            for a in ld_authors
            if isinstance(a, dict) and isinstance(a.get("name"), str)
        ]
        names = [n for n in names if n]
        if names:
            author = " / ".join(names)
    if not author:
        author = _clean_people(info.get("author"))

    douban_url = _clean_text(ld.get("url")) if isinstance(ld.get("url"), str) else None
    if not douban_url and page_url and "book.douban.com/subject/" in page_url:
        douban_url = page_url

    return BookMetadata(
        isbn=isbn,
        title=title,
        subtitle=info.get("subtitle"),
        author=author,
        translator=_clean_people(info.get("translator")),
        publisher=info.get("publisher"),
        pub_date=info.get("pub_date"),
        pages=info.get("pages"),
        price=info.get("price"),
        description=_parse_intro(soup),
        douban_rating=_parse_rating(soup),
        douban_url=douban_url,
        cover_url=_parse_cover_url(soup),
        tags=_parse_tags(html_text, soup),
        source="douban",
    )


class DoubanProvider:
    name = "douban"

    def __init__(self, client: httpx.AsyncClient, min_interval: float = 0.8) -> None:
        self._client = client
        self._min_interval = min_interval
        self._lock = asyncio.Lock()
        self._last_request_at = 0.0

    async def _throttle(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait_for = self._min_interval - (now - self._last_request_at)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_request_at = time.monotonic()

    async def fetch_by_isbn(self, isbn: str) -> BookMetadata | None:
        await self._throttle()
        url = f"https://book.douban.com/isbn/{isbn}/"
        resp = await self._client.get(
            url,
            headers={
                "User-Agent": _BROWSER_UA,
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
            follow_redirects=True,
        )
        if resp.status_code == 404:
            return None
        final_url = str(resp.url)
        if (
            resp.status_code in {403, 418, 429}
            or "sec.douban.com" in final_url
            or "检测到有异常请求" in resp.text
        ):
            raise ProviderError("豆瓣触发访问限制")
        if resp.status_code >= 400:
            raise ProviderError(f"豆瓣返回 HTTP {resp.status_code}")

        return parse_douban_html(resp.text, isbn, page_url=final_url)
