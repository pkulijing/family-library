from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class BookMetadata:
    isbn: str
    title: str
    source: str
    subtitle: str | None = None
    author: str | None = None
    translator: str | None = None
    publisher: str | None = None
    pub_date: str | None = None
    pages: str | None = None
    price: str | None = None
    description: str | None = None
    douban_rating: float | None = None
    douban_url: str | None = None
    cover_url: str | None = None
    tags: list[str] = field(default_factory=list)


class ProviderError(Exception):
    """Raised on transient network, parsing, or anti-bot failures."""


class MetadataProvider(Protocol):
    name: str

    async def fetch_by_isbn(self, isbn: str) -> BookMetadata | None: ...
