import asyncio
import json
from pathlib import Path

import httpx
import pytest
import respx

from app.services.providers.base import BookMetadata, ProviderError
from app.services.providers.chain import ProviderChain
from app.services.providers.douban import DoubanProvider, parse_douban_html
from app.services.providers.isbn_work import IsbnWorkProvider, parse_isbn_work_json
from app.services.providers.openlibrary import OpenLibraryProvider, parse_openlibrary_json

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
