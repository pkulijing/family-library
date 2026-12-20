from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

ALLOWED_COVER_HOSTS = (
    ".doubanio.com",
    "covers.openlibrary.org",
    "archive.org",
    ".archive.org",
    ".isbn.work",
)
MAX_COVER_BYTES = 5 * 1024 * 1024
_SAFE_ISBN_RE = re.compile(r"^[0-9X]{10,13}$")

ClientProvider = Callable[[], AbstractAsyncContextManager[httpx.AsyncClient]]

_CONTENT_TYPE_TO_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def is_allowed_cover_url(url: str) -> bool:
    """Validate that a cover URL uses http(s) and points to an allowlisted host."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    for pattern in ALLOWED_COVER_HOSTS:
        if pattern.startswith("."):
            if host.endswith(pattern):
                return True
        elif host == pattern:
            return True
    return False


def is_openlibrary_cover_url(url: str) -> bool:
    """Return True if the URL points to Open Library or Internet Archive hosts."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return host in {
        "covers.openlibrary.org",
        "openlibrary.org",
        "archive.org",
    } or host.endswith((".openlibrary.org", ".archive.org"))


class DisallowedCoverHostError(ValueError):
    """Raised when a cover URL is outside the strict host allowlist."""


class CoverStore:
    def __init__(
        self,
        covers_dir: Path,
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
        openlibrary_client_provider: ClientProvider | None = None,
    ) -> None:
        self._covers_dir = Path(covers_dir)
        self._covers_dir.mkdir(parents=True, exist_ok=True)
        self._timeout = timeout
        self._client = client
        self._openlibrary_client_provider = openlibrary_client_provider

    def _build_headers(self, url: str) -> dict[str, str]:
        headers = {"User-Agent": _BROWSER_UA}
        host = (urlparse(url).hostname or "").lower()
        if host.endswith(".doubanio.com"):
            headers["Referer"] = "https://book.douban.com/"
        return headers

    async def fetch_bytes(self, url: str) -> tuple[bytes, str] | None:
        if not is_allowed_cover_url(url):
            raise DisallowedCoverHostError(f"不允许的封面来源域名: {url}")

        fallback_client: httpx.AsyncClient | None = None
        try:
            current_url = url
            resp: httpx.Response | None = None
            for _ in range(5):
                headers = self._build_headers(current_url)
                if (
                    self._openlibrary_client_provider is not None
                    and is_openlibrary_cover_url(current_url)
                ):
                    async with self._openlibrary_client_provider() as ol_client:
                        resp = await ol_client.get(
                            current_url,
                            headers=headers,
                            follow_redirects=False,
                        )
                else:
                    if self._client is not None:
                        hop_client = self._client
                    else:
                        if fallback_client is None:
                            fallback_client = httpx.AsyncClient(timeout=self._timeout)
                        hop_client = fallback_client
                    resp = await hop_client.get(
                        current_url,
                        headers=headers,
                        follow_redirects=False,
                    )
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        return None
                    next_url = urljoin(current_url, location)
                    if not is_allowed_cover_url(next_url):
                        raise DisallowedCoverHostError(f"封面重定向到不允许的域名: {next_url}")
                    current_url = next_url
                    continue
                break

            if resp is None or resp.status_code != 200:
                return None

            content_type = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if not content_type.startswith("image/"):
                return None

            data = resp.content
            if not data or len(data) > MAX_COVER_BYTES:
                return None
            return data, content_type
        except DisallowedCoverHostError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("封面下载失败 (%s): %s", url, exc)
            return None
        finally:
            if fallback_client is not None:
                await fallback_client.aclose()

    async def download_and_save(self, isbn: str, url: str) -> str | None:
        if not _SAFE_ISBN_RE.match(isbn):
            return None
        try:
            result = await self.fetch_bytes(url)
        except DisallowedCoverHostError as exc:
            logger.warning("跳过不允许的封面 URL: %s", exc)
            return None
        if result is None:
            return None

        data, content_type = result
        ext = _CONTENT_TYPE_TO_EXT.get(content_type)
        if not ext:
            return None

        filename = f"{isbn}-{secrets.token_hex(4)}.{ext}"
        target = (self._covers_dir / filename).resolve()
        if target.parent != self._covers_dir.resolve():
            return None

        target.write_bytes(data)
        return filename

    def remove(self, cover_file: str | None) -> None:
        if not cover_file:
            return
        if Path(cover_file).name != cover_file:
            return
        covers_root = self._covers_dir.resolve()
        target = (covers_root / cover_file).resolve()
        if target.parent != covers_root:
            return
        if target.is_file():
            target.unlink(missing_ok=True)
