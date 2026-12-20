import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import respx

from app.config import (
    Settings,
    _parse_positive_float,
    load_settings,
    redact_proxy_url,
    validate_proxy_url,
)
from app.db import BookRepository
from app.services.cover_store import CoverStore, is_allowed_cover_url
from app.services.providers.base import BookMetadata, ProviderError
from app.services.providers.chain import ProviderChain
from app.services.providers.douban import DoubanProvider, parse_douban_html
from app.services.providers.isbn_work import IsbnWorkProvider, parse_isbn_work_json
from app.services.providers.openlibrary import OpenLibraryProvider, parse_openlibrary_json
from app.services.providers.runtime import ProviderRuntime

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_douban_html_full_fields():
    html_text = (FIXTURES / "douban_9787111544937.html").read_text(encoding="utf-8")
    meta = parse_douban_html(html_text, "9787111544937")
    assert meta is not None
    assert meta.title == "深入理解计算机系统 (第3版)"
    assert meta.author == "Randal E. Bryant / David O'Hallaron"
    assert meta.translator == "龚奕利 / 贺莲"
    assert meta.publisher == "机械工业出版社"
    assert meta.pub_date == "2016-12"
    assert meta.pages == "737"
    assert meta.price == "139.00元"
    assert meta.douban_rating == 9.7
    assert meta.douban_url == "https://book.douban.com/subject/26912767/"
    assert meta.cover_url == "https://img3.doubanio.com/view/subject/l/public/s29195878.jpg"
    assert "完全以x86-64为基础" in meta.description
    assert meta.tags == ["计算机", "计算机科学", "操作系统", "CSAPP"]
    assert meta.source == "douban"


def test_parse_douban_html_tags_fallback():
    html_text = """
    <html><body>
      <h1><span>标签回退测试</span></h1>
      <div id="db-tags-section">
        <a class="tag">历史</a>
        <a class="tag">中国史</a>
        <a class="tag">历史</a>
      </div>
    </body></html>
    """
    meta = parse_douban_html(html_text, "9787000000003")
    assert meta is not None
    assert meta.tags == ["历史", "中国史"]


def test_parse_douban_html_missing_optional_and_empty():
    minimal = "<html><body><h1><span>无封面测试书</span></h1></body></html>"
    meta = parse_douban_html(minimal, "9787000000001")
    assert meta is not None
    assert meta.title == "无封面测试书"
    assert meta.cover_url is None
    assert meta.douban_rating is None
    assert meta.description is None

    assert parse_douban_html("<html><body><p>empty</p></body></html>", "9787000000002") is None


@respx.mock
def test_douban_provider_404_and_antibot():
    respx.get("https://book.douban.com/isbn/9787000000404/").mock(
        return_value=httpx.Response(404)
    )
    respx.get("https://book.douban.com/isbn/9787000000403/").mock(
        return_value=httpx.Response(200, text="<html>检测到有异常请求</html>")
    )

    async def run():
        async with httpx.AsyncClient() as client:
            provider = DoubanProvider(client, min_interval=0.0)
            assert await provider.fetch_by_isbn("9787000000404") is None
            with pytest.raises(ProviderError):
                await provider.fetch_by_isbn("9787000000403")

    asyncio.run(run())


def test_parse_openlibrary_json():
    payload = json.loads((FIXTURES / "openlibrary_9780131103627.json").read_text(encoding="utf-8"))
    meta = parse_openlibrary_json(payload, "9780131103627")
    assert meta is not None
    assert meta.title == "The C Programming Language"
    assert meta.subtitle == "2nd Edition"
    assert meta.author == "Brian W. Kernighan / Dennis M. Ritchie"
    assert meta.publisher == "Prentice Hall"
    assert meta.pub_date == "1988"
    assert meta.pages == "272"
    assert meta.cover_url == "https://covers.openlibrary.org/b/id/8231990-L.jpg"
    assert meta.tags == ["C (Computer program language)", "Computer programming"]
    assert meta.source == "openlibrary"

    assert parse_openlibrary_json({}, "9780131103627") is None


@respx.mock
def test_openlibrary_and_isbn_work_providers():
    ol_payload = json.loads((FIXTURES / "openlibrary_9780131103627.json").read_text(encoding="utf-8"))
    respx.get("https://openlibrary.org/api/books").mock(
        return_value=httpx.Response(200, json=ol_payload)
    )
    respx.get("https://data.isbn.work/openApi/getInfoByIsbn").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "bookName": "活着",
                    "author": "余华",
                    "press": "作家出版社",
                    "pressDate": "2012-08",
                    "price": 2000,
                    "bookDesc": "经典小说",
                    "pictures": '["https://img.isbn.work/cover/1.jpg"]',
                },
            },
        )
    )

    async def run():
        async with httpx.AsyncClient() as client:
            ol = OpenLibraryProvider(client)
            meta_ol = await ol.fetch_by_isbn("9780131103627")
            assert meta_ol is not None and meta_ol.title == "The C Programming Language"

            iw = IsbnWorkProvider(client, "test-key")
            meta_iw = await iw.fetch_by_isbn("9787506365437")
            assert meta_iw is not None
            assert meta_iw.title == "活着"
            assert meta_iw.price == "20.00元"
            assert meta_iw.cover_url == "https://img.isbn.work/cover/1.jpg"

    asyncio.run(run())
    assert parse_isbn_work_json({"code": 1, "data": None}, "9787506365437") is None


@respx.mock
def test_openlibrary_matches_isbn10_key_and_returns_canonical_isbn13():
    route = respx.get("https://openlibrary.org/api/books").mock(
        return_value=httpx.Response(
            200,
            json={
                "ISBN:0131103628": {
                    "title": "The C Programming Language",
                    "authors": [{"name": "Brian W. Kernighan"}],
                }
            },
        )
    )

    async def run():
        async with httpx.AsyncClient() as client:
            ol = OpenLibraryProvider(client)
            meta = await ol.fetch_by_isbn("9780131103627")
            assert meta is not None
            assert meta.isbn == "9780131103627"
            assert meta.title == "The C Programming Language"
            assert meta.cover_url == "https://covers.openlibrary.org/b/isbn/0131103628-L.jpg?default=false"

    asyncio.run(run())
    assert route.called
    bibkeys = route.calls[0].request.url.params.get("bibkeys")
    assert bibkeys == "ISBN:9780131103627,ISBN:0131103628"


class _FakeProvider:
    def __init__(self, name: str, result=None, exc=None):
        self.name = name
        self._result = result
        self._exc = exc
        self.calls: list[str] = []

    async def fetch_by_isbn(self, isbn: str):
        self.calls.append(isbn)
        if self._exc is not None:
            raise self._exc
        return self._result


def test_provider_chain_routing_and_fallback():
    async def run():
        # Chinese ISBN routes douban -> openlibrary and falls back on error
        douban = _FakeProvider("douban", exc=ProviderError("豆瓣触发访问限制"))
        ol_meta = BookMetadata(isbn="9787111544937", title="CSAPP", source="openlibrary")
        ol = _FakeProvider("openlibrary", result=ol_meta)
        chain = ProviderChain([ol, douban])

        result, errors = await chain.lookup("9787111544937")
        assert result == ol_meta
        assert douban.calls == ["9787111544937"]
        assert ol.calls == ["9787111544937"]
        assert len(errors) == 1 and "douban" in errors[0]

        # Non-Chinese ISBN routes openlibrary -> douban
        ol_hit = _FakeProvider(
            "openlibrary",
            result=BookMetadata(isbn="9780131103627", title="K&R", source="openlibrary"),
        )
        douban_unused = _FakeProvider("douban")
        chain2 = ProviderChain([douban_unused, ol_hit])
        result2, errors2 = await chain2.lookup("9780131103627")
        assert result2 is not None and result2.source == "openlibrary"
        assert douban_unused.calls == []
        assert errors2 == []

        # isbn_work always runs first when configured
        iw_hit = _FakeProvider(
            "isbn_work",
            result=BookMetadata(isbn="9787111544937", title="IW", source="isbn_work"),
        )
        d2 = _FakeProvider("douban")
        chain3 = ProviderChain([d2, iw_hit])
        result3, _ = await chain3.lookup("9787111544937")
        assert result3 is not None and result3.source == "isbn_work"
        assert d2.calls == []

    asyncio.run(run())


def test_validate_proxy_url():
    assert validate_proxy_url(None) is None
    assert validate_proxy_url("") is None
    assert validate_proxy_url("   ") is None
    assert validate_proxy_url("http://192.168.1.10:7897") == "http://192.168.1.10:7897"
    assert validate_proxy_url("http://192.168.1.10:7897/") == "http://192.168.1.10:7897"
    assert validate_proxy_url("https://proxy.example.com:8443") == "https://proxy.example.com:8443"
    assert validate_proxy_url("http://[::1]:7897") == "http://[::1]:7897"
    assert validate_proxy_url("http://user:pass@192.168.1.10:7897") == "http://user:pass@192.168.1.10:7897"

    invalid_cases = [
        "socks5://192.168.1.10:7897",
        "socks5h://192.168.1.10:7897",
        "socks4://192.168.1.10:7897",
        "192.168.1.10:7897",
        "ftp://192.168.1.10:21",
        "http://",
        "http://192.168.1.10:99999",
        "http://192.168.1.10:0",
        "http://192.168.1.10:abc",
        "http://192.168.1.10:7897/path",
        "http://192.168.1.10:7897?a=1",
        "http://192.168.1.10:7897#frag",
        "http://192.168.1.10:7897 extra",
        "http://" + ("a" * 260),
    ]
    for bad in invalid_cases:
        with pytest.raises(ValueError):
            validate_proxy_url(bad)


@respx.mock
def test_openlibrary_provider_with_client_provider():
    ol_payload = json.loads((FIXTURES / "openlibrary_9780131103627.json").read_text(encoding="utf-8"))
    respx.get("https://openlibrary.org/api/books").mock(
        return_value=httpx.Response(200, json=ol_payload)
    )

    events: list[str] = []

    async def run():
        async with httpx.AsyncClient() as shared_client:
            @asynccontextmanager
            async def provider():
                events.append("enter")
                try:
                    yield shared_client
                finally:
                    events.append("exit")

            ol = OpenLibraryProvider(client_provider=provider)
            meta = await ol.fetch_by_isbn("9780131103627")
            assert meta is not None and meta.title == "The C Programming Language"

    asyncio.run(run())
    assert events == ["enter", "exit"]

    with pytest.raises(ValueError):
        OpenLibraryProvider()


def test_cover_store_archive_allowlist_redirects_and_client_routing(tmp_path):
    assert is_allowed_cover_url("https://archive.org/download/olcovers/1.jpg") is True
    assert is_allowed_cover_url("https://ia600804.us.archive.org/view_archive.php?file=1.jpg") is True
    assert is_allowed_cover_url("https://covers.openlibrary.org/b/id/1-L.jpg") is True
    assert is_allowed_cover_url("https://evil-archive.org/1.jpg") is False

    default_seen: list[str] = []
    ol_seen: list[str] = []

    def default_handler(request: httpx.Request) -> httpx.Response:
        default_seen.append(str(request.url))
        if request.url.host == "img3.doubanio.com":
            return httpx.Response(200, content=b"douban-img", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    def ol_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        ol_seen.append(url)
        if request.url.host == "covers.openlibrary.org":
            return httpx.Response(
                302,
                headers={"location": "https://archive.org/download/olcovers668/6684943-L.jpg"},
            )
        if request.url.host == "archive.org":
            return httpx.Response(
                302,
                headers={"location": "https://ia600804.us.archive.org/view_archive.php?file=6684943-L.jpg"},
            )
        if request.url.host == "ia600804.us.archive.org":
            return httpx.Response(200, content=b"ol-img", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    async def run():
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(default_handler)) as default_client,
            httpx.AsyncClient(transport=httpx.MockTransport(ol_handler)) as ol_client,
        ):
            @asynccontextmanager
            async def ol_provider():
                yield ol_client

            store = CoverStore(
                tmp_path / "covers",
                client=default_client,
                openlibrary_client_provider=ol_provider,
            )

            ol_res = await store.fetch_bytes("https://covers.openlibrary.org/b/isbn/9780131103627-L.jpg?default=false")
            assert ol_res == (b"ol-img", "image/jpeg")

            douban_res = await store.fetch_bytes("https://img3.doubanio.com/view/subject/l/public/s1.jpg")
            assert douban_res == (b"douban-img", "image/jpeg")

    asyncio.run(run())
    assert len(ol_seen) == 3
    assert ol_seen[0].startswith("https://covers.openlibrary.org/")
    assert ol_seen[1].startswith("https://archive.org/")
    assert ol_seen[2].startswith("https://ia600804.us.archive.org/")
    assert default_seen == ["https://img3.doubanio.com/view/subject/l/public/s1.jpg"]


def test_parse_positive_float_and_load_settings_env_branches(tmp_path, monkeypatch, caplog):
    assert _parse_positive_float(None, 3.0) == 3.0
    assert _parse_positive_float("abc", 3.0) == 3.0
    assert _parse_positive_float("0", 3.0) == 3.0
    assert _parse_positive_float("-1.5", 3.0) == 3.0
    assert _parse_positive_float("nan", 3.0) == 3.0
    assert _parse_positive_float("inf", 3.0) == 3.0
    assert _parse_positive_float("4.5", 3.0) == 4.5

    # DEL char must be rejected by validate_proxy_url
    with pytest.raises(ValueError):
        validate_proxy_url("http://192.168.1.10\x7f:7897")

    assert redact_proxy_url("http://alice:s3cr3t@192.168.1.10:99999") == "http://***@192.168.1.10:99999"
    assert redact_proxy_url("http://alice:s3cr#t@192.168.1.10:7897") == "<invalid-proxy>"
    assert redact_proxy_url("http://alice:p?ss@192.168.1.10:7897") == "<invalid-proxy>"
    assert redact_proxy_url("http://alice:p/ss@192.168.1.10:7897") == "<invalid-proxy>"

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENLIBRARY_PROXY", "http://alice:s3cr3t@192.168.1.10:99999")
    monkeypatch.setenv("OPENLIBRARY_CONNECT_TIMEOUT", "inf")
    monkeypatch.setenv("REQUEST_TIMEOUT", "-5")
    with caplog.at_level("WARNING", logger="app.config"):
        cfg = load_settings()
    assert cfg.openlibrary_proxy is None
    assert cfg.openlibrary_connect_timeout == 3.0
    assert cfg.request_timeout == 10.0
    assert "s3cr3t" not in caplog.text


def test_runtime_invalid_db_proxy_redacts_credentials(tmp_path, caplog):
    settings = Settings(data_dir=tmp_path, openlibrary_enabled=True, openlibrary_proxy=None)
    repo = BookRepository(settings.db_path)
    try:
        repo.set_meta("openlibrary_proxy", "http://bob:topsecret@192.168.1.10:99999")
        with caplog.at_level("WARNING", logger="app.services.providers.runtime"):
            runtime = ProviderRuntime(settings=settings, repo=repo)
        assert runtime.openlibrary_proxy is None
        assert "topsecret" not in caplog.text
        asyncio.run(runtime.aclose())
    finally:
        repo.close()


def test_runtime_hot_reload_avoids_stale_lease_and_reuses_douban_provider(tmp_path):
    from app.db import _UNSET

    settings = Settings(
        data_dir=tmp_path,
        douban_enabled=True,
        openlibrary_enabled=True,
        openlibrary_proxy=None,
    )
    repo = BookRepository(settings.db_path)
    close_started = asyncio.Event()
    allow_close_finish = asyncio.Event()
    observed_clients = []

    class _SlowCloseClient:
        def __init__(self, proxy):
            self.proxy = proxy

        async def aclose(self):
            close_started.set()
            await allow_close_finish.wait()

    async def run():
        default_client = httpx.AsyncClient()
        runtime = ProviderRuntime(settings=settings, repo=repo, default_client=default_client)
        douban_before = next(
            p for p in runtime.provider_chain._providers if p.name == "douban"
        )

        # Seed an idle old lease bound to proxy=None
        from app.services.providers.runtime import _ClientLease

        runtime._ol_lease = _ClientLease(_SlowCloseClient(None))

        # Start hot-reload to proxy p2; it will pause inside old_lease.client.aclose()
        update_task = asyncio.create_task(
            runtime.update_openlibrary_settings(
                enabled=True,
                proxy="http://192.168.1.20:7897",
            )
        )
        await close_started.wait()

        # Concurrent acquire during aclose MUST see the NEW proxy, not old None
        async with runtime.acquire_openlibrary_client() as client:
            observed_clients.append(client)
            transport = client._transport_for_url(httpx.URL("https://openlibrary.org/api/books"))
            proxy_url = getattr(getattr(transport, "_pool", None), "_proxy_url", None)
            assert proxy_url is not None and proxy_url.host == b"192.168.1.20"

        # Concurrent partial update passing _UNSET for proxy must preserve p2
        partial_task = asyncio.create_task(
            runtime.update_openlibrary_settings(enabled=False, proxy=_UNSET)
        )
        await asyncio.sleep(0)
        allow_close_finish.set()
        await asyncio.gather(update_task, partial_task)

        assert runtime.openlibrary_enabled is False
        assert runtime.openlibrary_proxy == "http://192.168.1.20:7897"

        douban_after = next(
            p for p in runtime.provider_chain._providers if p.name == "douban"
        )
        assert douban_after is douban_before
        await runtime.aclose()

    try:
        asyncio.run(run())
    finally:
        repo.close()
