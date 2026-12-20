from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from ...config import Settings, redact_proxy_url, validate_proxy_url
from ...db import _UNSET, BookRepository
from .base import MetadataProvider, ProviderError
from .chain import ProviderChain
from .douban import DoubanProvider
from .isbn_work import IsbnWorkProvider
from .openlibrary import OpenLibraryProvider

logger = logging.getLogger(__name__)

_PROBE_ISBN = "9780131103627"


@dataclass(eq=False)
class _ClientLease:
    client: httpx.AsyncClient
    in_use: int = 0
    retired: bool = False


def _build_openlibrary_timeout(settings: Settings) -> httpx.Timeout:
    return httpx.Timeout(
        timeout=settings.request_timeout,
        connect=min(settings.request_timeout, settings.openlibrary_connect_timeout),
    )


def _build_openlibrary_client(proxy: str | None, timeout: httpx.Timeout) -> httpx.AsyncClient:
    if proxy:
        return httpx.AsyncClient(proxy=proxy, trust_env=False, timeout=timeout)
    return httpx.AsyncClient(timeout=timeout)


class ProviderRuntime:
    def __init__(
        self,
        *,
        settings: Settings,
        repo: BookRepository,
        default_client: httpx.AsyncClient | None = None,
        custom_provider_chain: ProviderChain | None = None,
        on_chain_updated: Callable[[ProviderChain], None] | None = None,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._default_client = default_client
        self._custom_provider_chain = custom_provider_chain
        self._on_chain_updated = on_chain_updated

        loaded = repo.get_openlibrary_settings(
            default_enabled=settings.openlibrary_enabled,
            default_proxy=settings.openlibrary_proxy,
        )
        self._openlibrary_enabled = bool(loaded["enabled"])
        raw_proxy = loaded["proxy"]
        try:
            self._openlibrary_proxy = validate_proxy_url(raw_proxy)
        except ValueError as exc:
            logger.warning(
                "忽略数据库中无效的 Open Library 代理地址 (%r): %s",
                redact_proxy_url(raw_proxy),
                exc,
            )
            self._openlibrary_proxy = None

        self._isbn_work_provider: IsbnWorkProvider | None = None
        self._douban_provider: DoubanProvider | None = None
        if self._default_client is not None:
            if self._settings.isbn_work_api_key:
                self._isbn_work_provider = IsbnWorkProvider(
                    self._default_client, self._settings.isbn_work_api_key
                )
            if self._settings.douban_enabled:
                self._douban_provider = DoubanProvider(
                    self._default_client,
                    min_interval=self._settings.douban_min_interval,
                )

        self._config_lock = asyncio.Lock()
        self._ol_lease: _ClientLease | None = None
        self._retired_leases: set[_ClientLease] = set()
        self._provider_chain = (
            custom_provider_chain
            if custom_provider_chain is not None
            else self._build_chain()
        )

    def _build_chain(self) -> ProviderChain:
        providers: list[MetadataProvider] = []
        if self._isbn_work_provider is not None:
            providers.append(self._isbn_work_provider)
        if self._douban_provider is not None:
            providers.append(self._douban_provider)
        if self._openlibrary_enabled:
            providers.append(
                OpenLibraryProvider(client_provider=self.acquire_openlibrary_client)
            )
        return ProviderChain(providers)

    @property
    def openlibrary_enabled(self) -> bool:
        return self._openlibrary_enabled

    @property
    def openlibrary_proxy(self) -> str | None:
        return self._openlibrary_proxy

    @property
    def provider_chain(self) -> ProviderChain:
        return self._provider_chain

    @property
    def active_providers(self) -> list[str]:
        return self._provider_chain.provider_names

    @asynccontextmanager
    async def acquire_openlibrary_client(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._ol_lease is None:
            timeout = _build_openlibrary_timeout(self._settings)
            self._ol_lease = _ClientLease(
                _build_openlibrary_client(self._openlibrary_proxy, timeout)
            )
        lease = self._ol_lease
        lease.in_use += 1
        try:
            yield lease.client
        finally:
            lease.in_use -= 1
            if lease.retired and lease.in_use == 0:
                self._retired_leases.discard(lease)
                await lease.client.aclose()

    async def update_openlibrary_settings(
        self,
        *,
        enabled: Any = _UNSET,
        proxy: Any = _UNSET,
    ) -> dict[str, Any]:
        async with self._config_lock:
            target_enabled = (
                self._openlibrary_enabled if enabled is _UNSET else bool(enabled)
            )
            target_proxy = self._openlibrary_proxy if proxy is _UNSET else proxy
            saved = self._repo.save_openlibrary_settings(
                enabled=target_enabled,
                proxy=target_proxy,
            )
            new_enabled = bool(saved["enabled"])
            new_proxy = saved["proxy"]
            proxy_changed = new_proxy != self._openlibrary_proxy

            lease_to_close: _ClientLease | None = None
            if proxy_changed:
                old_lease = self._ol_lease
                self._ol_lease = None
                if old_lease is not None:
                    old_lease.retired = True
                    if old_lease.in_use == 0:
                        lease_to_close = old_lease
                    else:
                        self._retired_leases.add(old_lease)

            # Commit all in-memory state synchronously before any await so
            # concurrent acquire_openlibrary_client() and partial PATCH calls
            # never observe a stale proxy or diverge from SQLite on cancellation.
            self._openlibrary_enabled = new_enabled
            self._openlibrary_proxy = new_proxy

            if self._custom_provider_chain is None:
                self._provider_chain = self._build_chain()
                if self._on_chain_updated is not None:
                    self._on_chain_updated(self._provider_chain)

            result = {
                "enabled": self._openlibrary_enabled,
                "proxy": self._openlibrary_proxy,
            }

            if lease_to_close is not None:
                await lease_to_close.client.aclose()

            return result

    async def aclose(self) -> None:
        leases: list[_ClientLease] = []
        if self._ol_lease is not None:
            leases.append(self._ol_lease)
            self._ol_lease = None
        if self._retired_leases:
            leases.extend(self._retired_leases)
            self._retired_leases.clear()
        for lease in leases:
            lease.retired = True
            await lease.client.aclose()
        if self._default_client is not None:
            await self._default_client.aclose()


async def probe_openlibrary_connection(
    *,
    proxy: str | None,
    request_timeout: float,
    connect_timeout: float,
) -> dict[str, Any]:
    timeout = httpx.Timeout(
        timeout=min(request_timeout, 8.0),
        connect=min(request_timeout, connect_timeout),
    )
    via_proxy = bool(proxy)
    started = time.monotonic()

    try:
        async with _build_openlibrary_client(proxy, timeout) as client:
            provider = OpenLibraryProvider(client)
            meta = await provider.fetch_by_isbn(_PROBE_ISBN)
    except httpx.ProxyError:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": "无法连接到代理服务器，请检查电脑是否开机、代理是否开启「允许局域网连接」以及 IP/端口是否正确",
            "sample_title": None,
        }
    except httpx.ConnectTimeout:
        latency_ms = int((time.monotonic() - started) * 1000)
        message = (
            "连接代理超时，请检查电脑是否在线、防火墙是否放行端口以及 IP/端口是否正确"
            if via_proxy
            else "直连 Open Library 超时（国内网络通常需要配置专用 HTTP 代理）"
        )
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": message,
            "sample_title": None,
        }
    except httpx.ConnectError:
        latency_ms = int((time.monotonic() - started) * 1000)
        message = (
            "连接代理失败，请检查代理地址是否可达、端口是否正确以及是否开启「允许局域网连接」"
            if via_proxy
            else "直连 Open Library 失败（国内网络通常需要配置专用 HTTP 代理）"
        )
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": message,
            "sample_title": None,
        }
    except httpx.ReadTimeout:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": "Open Library 响应超时，请稍后重试或检查代理节点",
            "sample_title": None,
        }
    except httpx.HTTPError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": f"网络异常（{exc.__class__.__name__}）",
            "sample_title": None,
        }
    except ProviderError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": str(exc),
            "sample_title": None,
        }

    latency_ms = int((time.monotonic() - started) * 1000)
    if meta is None:
        return {
            "ok": False,
            "via_proxy": via_proxy,
            "proxy": proxy,
            "latency_ms": latency_ms,
            "message": "Open Library 返回空数据，请检查代理或网络环境",
            "sample_title": None,
        }
    return {
        "ok": True,
        "via_proxy": via_proxy,
        "proxy": proxy,
        "latency_ms": latency_ms,
        "message": f"连通正常（命中测试书目《{meta.title}》，耗时 {latency_ms} ms）",
        "sample_title": meta.title,
    }
