from __future__ import annotations

import logging

import httpx

from .base import BookMetadata, MetadataProvider, ProviderError

logger = logging.getLogger(__name__)


class ProviderChain:
    def __init__(self, providers: list[MetadataProvider]) -> None:
        self._providers = list(providers)

    @property
    def provider_names(self) -> list[str]:
        return [p.name for p in self._providers]

    def _ordered_for_isbn(self, isbn: str) -> list[MetadataProvider]:
        by_name = {p.name: p for p in self._providers}
        ordered: list[MetadataProvider] = []
        used: set[str] = set()

        def add_if_present(name: str) -> None:
            if name in by_name and name not in used:
                ordered.append(by_name[name])
                used.add(name)

        # Optional commercial source always goes first when configured.
        add_if_present("isbn_work")

        if isbn.startswith(("9787", "9797")):
            add_if_present("douban")
            add_if_present("openlibrary")
        else:
            add_if_present("openlibrary")
            add_if_present("douban")

        for provider in self._providers:
            if provider.name not in used:
                ordered.append(provider)
                used.add(provider.name)

        return ordered

    async def lookup(self, isbn: str) -> tuple[BookMetadata | None, list[str]]:
        errors: list[str] = []
        for provider in self._ordered_for_isbn(isbn):
            try:
                result = await provider.fetch_by_isbn(isbn)
                if result is not None:
                    return result, errors
            except ProviderError as exc:
                logger.warning("数据源 %s 失败 (%s): %s", provider.name, isbn, exc)
                errors.append(f"{provider.name}: {exc}")
            except httpx.HTTPError as exc:
                logger.warning("数据源 %s 网络异常 (%s): %s", provider.name, isbn, exc)
                errors.append(f"{provider.name}: 网络异常 ({exc.__class__.__name__})")
        return None, errors
