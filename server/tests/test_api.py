import re

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.providers.base import BookMetadata
from app.services.providers.chain import ProviderChain


class _StubProvider:
    def __init__(self, mapping=None):
        self.name = "douban"
        self.mapping = mapping or {}
        self.calls: list[str] = []

    async def fetch_by_isbn(self, isbn: str):
        self.calls.append(isbn)
        return self.mapping.get(isbn)


class _StubCoverStore:
    def __init__(self, covers_dir):
        self.covers_dir = covers_dir
        self.removed: list[str | None] = []

    async def fetch_bytes(self, url: str):
        from app.services.cover_store import DisallowedCoverHostError, is_allowed_cover_url

        if not is_allowed_cover_url(url):
            raise DisallowedCoverHostError("不允许的域名")
        return b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg"

    async def download_and_save(self, isbn: str, url: str):
        filename = f"{isbn}.jpg"
        (self.covers_dir / filename).write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
        return filename

    def remove(self, cover_file: str | None):
        self.removed.append(cover_file)
        if cover_file:
            (self.covers_dir / cover_file).unlink(missing_ok=True)


def _make_client(tmp_path, mapping=None):
    settings = Settings(data_dir=tmp_path)
    stub_provider = _StubProvider(mapping=mapping)
    stub_covers = _StubCoverStore(settings.covers_dir)
    app = create_app(
        settings=settings,
        provider_chain=ProviderChain([stub_provider]),
        cover_store=stub_covers,
    )
    return TestClient(app), stub_provider, stub_covers


def test_health_and_static_assets(tmp_path):
    client, _, _ = _make_client(tmp_path)
    with client:
        assert client.get("/api/health").json() == {"status": "ok", "providers": ["douban"]}
        assert client.get("/").status_code == 200
        assert client.get("/manifest.json").status_code == 200
        assert client.get("/styles.css").status_code == 200
        assert client.get("/icon.svg").status_code == 200


def test_static_asset_cache_headers_and_versioning(tmp_path):
    client, _, _ = _make_client(tmp_path)
    with client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert index_resp.headers.get("cache-control") == "no-cache"

        css_match = re.search(r'href="/styles\.css\?v=([0-9a-f]{10})"', index_resp.text)
        js_match = re.search(r'src="/js/app\.js\?v=([0-9a-f]{10})"', index_resp.text)
        assert css_match is not None
        assert js_match is not None
        asset_version = css_match.group(1)
        assert js_match.group(1) == asset_version

        for path in [
            f"/styles.css?v={asset_version}",
            "/styles.css",
            "/manifest.json",
            f"/js/app.js?v={asset_version}",
            "/js/api.js",
        ]:
            resp = client.get(path)
            assert resp.status_code == 200, path
            assert resp.headers.get("cache-control") == "no-cache", path

        api_js = client.get("/js/api.js")
        etag = api_js.headers.get("etag")
        assert etag
        not_modified = client.get("/js/api.js", headers={"If-None-Match": etag})
        assert not_modified.status_code == 304
        assert not_modified.headers.get("cache-control") == "no-cache"


def test_lookup_flow_and_zero_network_on_existing(tmp_path):
    sample = BookMetadata(
        isbn="9787111544937",
        title="深入理解计算机系统 (第3版)",
        author="Randal E. Bryant",
        publisher="机械工业出版社",
        douban_rating=9.7,
        cover_url="https://img3.doubanio.com/view/subject/l/public/s29195878.jpg",
        tags=["计算机", "CSAPP"],
        source="douban",
    )
    client, provider, _ = _make_client(tmp_path, mapping={"9787111544937": sample})
    with client:
        # Invalid ISBN -> 400
        assert client.get("/api/lookup/not-an-isbn").status_code == 400

        # Fetched from provider
        resp = client.get("/api/lookup/978-7-111-54493-7")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "fetched"
        assert data["metadata"]["title"] == "深入理解计算机系统 (第3版)"
        assert data["metadata"]["tags"] == ["计算机", "CSAPP"]
        assert provider.calls == ["9787111544937"]

        # Not found
        nf = client.get("/api/lookup/9787544291170")
        assert nf.status_code == 200
        assert nf.json()["status"] == "not_found"

        # Save book and re-lookup -> already_exists with zero additional provider calls
        provider.calls.clear()
        created = client.post(
            "/api/books",
            json={
                "isbn": "978-7-111-54493-7",
                "title": sample.title,
                "author": sample.author,
                "cover_url": sample.cover_url,
                "source": "douban",
            },
        )
        assert created.status_code == 201
        assert created.json()["cover_local_url"] == "/covers/9787111544937.jpg"

        again = client.get("/api/lookup/9787111544937")
        assert again.status_code == 200
        assert again.json()["status"] == "already_exists"
        assert again.json()["book"]["title"] == sample.title
        assert provider.calls == []


def test_books_crud_duplicate_and_export(tmp_path):
    client, _, stub_covers = _make_client(tmp_path)
    with client:
        payload = {
            "isbn": "0-13-110362-8",
            "title": "The C Programming Language",
            "author": "Kernighan & Ritchie",
            "cover_url": "https://covers.openlibrary.org/b/id/8231990-L.jpg",
            "shelf": "书房",
            "status": "unread",
            "tags": ["编程", "C语言", "编程"],
        }
        r1 = client.post("/api/books", json=payload)
        assert r1.status_code == 201
        book = r1.json()
        assert book["isbn"] == "9780131103627"
        assert book["tags"] == ["编程", "C语言"]
        book_id = book["id"]

        # Duplicate returns 409 with existing_book
        dup = client.post("/api/books", json=payload)
        assert dup.status_code == 409
        assert dup.json()["existing_book"]["id"] == book_id

        # List & filter (including exact tag filter and tags aggregation)
        listed = client.get("/api/books", params={"q": "C Programming", "shelf": "书房", "tag": "C语言"})
        assert listed.status_code == 200
        assert listed.json()["total"] == 1
        assert listed.json()["shelves"] == ["书房"]
        assert listed.json()["tags"] == [{"name": "C语言", "count": 1}, {"name": "编程", "count": 1}]

        miss_tag = client.get("/api/books", params={"tag": "C"})
        assert miss_tag.status_code == 200
        assert miss_tag.json()["total"] == 0

        # Update
        patched = client.patch(
            f"/api/books/{book_id}",
            json={"status": "read_keep", "note": "重读", "tags": ["经典", "C语言"]},
        )
        assert patched.status_code == 200
        assert patched.json()["status"] == "read_keep"
        assert patched.json()["note"] == "重读"
        assert patched.json()["tags"] == ["经典", "C语言"]

        # Export
        exported = client.get("/api/export")
        assert exported.status_code == 200
        assert exported.json()["count"] == 1
        assert "attachment;" in exported.headers["content-disposition"]

        # Delete removes cached cover file
        deleted = client.delete(f"/api/books/{book_id}")
        assert deleted.status_code == 204
        assert stub_covers.removed == ["9780131103627.jpg"]
        assert client.get(f"/api/books/{book_id}").status_code == 404


def test_cover_proxy_ssrf_allowlist(tmp_path):
    client, _, _ = _make_client(tmp_path)
    with client:
        # Allowed host succeeds
        ok = client.get(
            "/api/cover-proxy",
            params={"url": "https://img3.doubanio.com/view/subject/l/public/s29195878.jpg"},
        )
        assert ok.status_code == 200
        assert ok.headers["content-type"] == "image/jpeg"

        # Disallowed hosts are rejected with 400
        for bad_url in [
            "http://127.0.0.1:8000/api/health",
            "http://169.254.169.254/latest/meta-data/",
            "https://evil.com/doubanio.com/x.jpg",
            "file:///etc/passwd",
        ]:
            resp = client.get("/api/cover-proxy", params={"url": bad_url})
            assert resp.status_code == 400, bad_url


def test_unresolved_lifecycle_retry_enrich_and_export(tmp_path):
    client, provider, _ = _make_client(tmp_path)
    with client:
        # 1. Lookup 10-digit ISBN -> not_found with canonical isbn, isbn10, raw_isbn
        raw = "0-13-110362-8"
        nf = client.get(f"/api/lookup/{raw}")
        assert nf.status_code == 200
        nf_data = nf.json()
        assert nf_data["status"] == "not_found"
        assert nf_data["isbn"] == "9780131103627"
        assert nf_data["isbn10"] == "0131103628"
        assert nf_data["raw_isbn"] == raw
        assert nf_data["unresolved"] is None

        # 2. Record-only (no title required)
        rec_only = client.post(
            "/api/unresolved",
            json={
                "isbn": raw,
                "raw_isbn": raw,
                "provider_errors": ["openlibrary: 404"],
                "add_to_library": False,
            },
        )
        assert rec_only.status_code == 201
        assert rec_only.json()["book"] is None
        item_id = rec_only.json()["item"]["id"]
        assert rec_only.json()["item"]["attempts"] == 1
        assert rec_only.json()["item"]["raw_isbn"] == raw

        # add_to_library=True requires title
        bad_add = client.post(
            "/api/unresolved",
            json={"isbn": raw, "add_to_library": True, "title": "  "},
        )
        assert bad_add.status_code == 400

        # 3. Record with title + add_to_library=True creates manual book & links book_id
        with_book = client.post(
            "/api/unresolved",
            json={
                "isbn": raw,
                "raw_isbn": raw,
                "title": "C语言影印旧版",
                "shelf": "书房上层",
                "note": "先占位",
                "status": "reading",
                "add_to_library": True,
            },
        )
        assert with_book.status_code == 201
        linked_book = with_book.json()["book"]
        assert linked_book is not None
        assert linked_book["source"] == "manual"
        assert linked_book["status"] == "reading"
        assert with_book.json()["item"]["id"] == item_id
        assert with_book.json()["item"]["book_id"] == linked_book["id"]
        assert with_book.json()["item"]["attempts"] == 2

        # 4. Regular lookup returns already_exists, while retry STILL queries provider
        provider.calls.clear()
        again = client.get(f"/api/lookup/{raw}")
        assert again.status_code == 200
        assert again.json()["status"] == "already_exists"
        assert provider.calls == []

        retry_miss = client.post(f"/api/unresolved/{item_id}/retry")
        assert retry_miss.status_code == 200
        assert retry_miss.json()["found"] is False
        assert retry_miss.json()["item"]["attempts"] == 3
        assert provider.calls == ["9780131103627"]

        # 5. Export JSON and TXT (must not be shadowed by /{item_id})
        exp_json = client.get("/api/unresolved/export", params={"status": "pending", "format": "json"})
        assert exp_json.status_code == 200
        assert "attachment;" in exp_json.headers["content-disposition"]
        assert exp_json.json()["count"] == 1
        assert exp_json.json()["items"][0]["isbn"] == "9780131103627"

        exp_txt = client.get("/api/unresolved/export", params={"status": "pending", "format": "txt"})
        assert exp_txt.status_code == 200
        assert "text/plain" in exp_txt.headers["content-type"]
        lines = exp_txt.text.strip().splitlines()
        assert lines[0] == "isbn13\tisbn10\traw_isbn\ttitle\tnote"
        assert lines[1].startswith("9780131103627\t0131103628\t0-13-110362-8\tC语言影印旧版\t先占位")

        # 6. Retry succeeds once provider has data, then enrich updates book & resolves item
        provider.mapping["9780131103627"] = BookMetadata(
            isbn="9780131103627",
            title="The C Programming Language",
            author="Kernighan & Ritchie",
            publisher="Prentice Hall",
            cover_url="https://covers.openlibrary.org/b/id/8231990-L.jpg",
            tags=["C", "Programming"],
            source="openlibrary",
        )
        retry_hit = client.post(f"/api/unresolved/{item_id}/retry")
        assert retry_hit.status_code == 200
        assert retry_hit.json()["found"] is True
        assert retry_hit.json()["metadata"]["title"] == "The C Programming Language"
        assert retry_hit.json()["existing_book"]["id"] == linked_book["id"]

        enrich = client.post(
            f"/api/unresolved/{item_id}/enrich",
            json={
                "title": "The C Programming Language",
                "author": "Kernighan & Ritchie",
                "publisher": "Prentice Hall",
                "cover_url": "https://covers.openlibrary.org/b/id/8231990-L.jpg",
                "tags": ["C", "Programming"],
                "source": "openlibrary",
            },
        )
        assert enrich.status_code == 200
        enriched_book = enrich.json()["book"]
        assert enriched_book["title"] == "The C Programming Language"
        assert enriched_book["status"] == "reading"
        assert enriched_book["shelf"] == "书房上层"
        assert enriched_book["note"] == "先占位"
        assert enriched_book["cover_local_url"] == "/covers/9780131103627.jpg"
        assert enrich.json()["item"]["status"] == "resolved"

        # Full library export includes unresolved items
        full_export = client.get("/api/export")
        assert full_export.status_code == 200
        assert full_export.json()["count"] == 1
        assert len(full_export.json()["unresolved"]) == 1

        # 7. Deleting unresolved record keeps the linked book intact
        del_unres = client.delete(f"/api/unresolved/{item_id}")
        assert del_unres.status_code == 204
        assert client.get(f"/api/books/{linked_book['id']}").status_code == 200

        # 8. Adding a non-manual book auto-resolves a pending unresolved record
        other_isbn = "9787544291170"
        rec_other = client.post("/api/unresolved", json={"isbn": other_isbn, "add_to_library": False})
        assert rec_other.status_code == 201
        other_unres_id = rec_other.json()["item"]["id"]
        created_other = client.post(
            "/api/books",
            json={"isbn": other_isbn, "title": "百年孤独", "source": "douban"},
        )
        assert created_other.status_code == 201
        listed_resolved = client.get("/api/unresolved", params={"status": "resolved"}).json()
        assert [i["id"] for i in listed_resolved["items"]] == [other_unres_id]
        assert listed_resolved["items"][0]["book_id"] == created_other.json()["id"]

        # 9. Deleting the book clears unresolved.book_id cleanly
        assert client.delete(f"/api/books/{created_other.json()['id']}").status_code == 204
        after_book_del = client.get("/api/unresolved", params={"status": "resolved"}).json()
        assert after_book_del["items"][0]["book_id"] is None


def test_unresolved_review_regressions(tmp_path):
    client, provider, _ = _make_client(tmp_path)
    with client:
        # Invalid ISBN -> 400; missing ID -> 404 across endpoints
        assert client.post("/api/unresolved", json={"isbn": "bad"}).status_code == 400
        assert client.patch("/api/unresolved/999", json={"title": "x"}).status_code == 404
        assert client.post("/api/unresolved/999/retry").status_code == 404
        assert client.post("/api/unresolved/999/enrich", json={"title": "x"}).status_code == 404
        assert client.delete("/api/unresolved/999").status_code == 404

        # 1. Omitting provider_errors on upsert must preserve previous errors
        r1 = client.post(
            "/api/unresolved",
            json={
                "isbn": "0-13-110362-8",
                "raw_isbn": "0-13-110362-8",
                "provider_errors": ["openlibrary: 404"],
                "add_to_library": False,
            },
        )
        assert r1.status_code == 201
        item_id = r1.json()["item"]["id"]

        r2 = client.post(
            "/api/unresolved",
            json={
                "isbn": "0-13-110362-8",
                "title": "占位书名",
                "shelf": "A1",
                "note": "含\t制表符\n换行",
                "status": "reading",
                "add_to_library": True,
            },
        )
        assert r2.status_code == 201
        assert r2.json()["item"]["provider_errors"] == ["openlibrary: 404"]
        book_id = r2.json()["book"]["id"]

        # TXT export sanitizes tabs & newlines so each record stays one line
        txt = client.get("/api/unresolved/export", params={"format": "txt"}).text
        txt_lines = txt.strip().splitlines()
        assert len(txt_lines) == 2
        assert "含 制表符 换行" in txt_lines[1]

        # 2. Explicit status=null in PATCH returns 400 (not 500)
        assert client.patch(f"/api/unresolved/{item_id}", json={"status": None}).status_code == 400

        # PATCH partial update preserves untouched fields
        patched = client.patch(f"/api/unresolved/{item_id}", json={"shelf": "B2"})
        assert patched.status_code == 200
        assert patched.json()["shelf"] == "B2"
        assert patched.json()["title"] == "占位书名"

        # 3. Enrich existing book preserves omitted/None fields, updates explicit status/shelf, handles blank source
        client.patch(
            f"/api/books/{book_id}",
            json={"translator": "徐宝文", "price": "30.00", "description": "手动简介"},
        )
        enriched = client.post(
            f"/api/unresolved/{item_id}/enrich",
            json={
                "title": "The C Programming Language",
                "author": "K&R",
                "translator": None,
                "source": "   ",
                "status": "read_keep",
                "shelf": "客厅-2层",
                "tags": ["C"],
            },
        )
        assert enriched.status_code == 200
        b = enriched.json()["book"]
        assert b["translator"] == "徐宝文"
        assert b["price"] == "30.00"
        assert b["description"] == "手动简介"
        assert b["source"] == "manual"
        assert b["status"] == "read_keep"
        assert b["shelf"] == "客厅-2层"

        # 4. Enrich with existing_book=None creates book and inherits note/shelf/status
        isbn2 = "9787544291170"
        rec2 = client.post(
            "/api/unresolved",
            json={"isbn": isbn2, "note": "旧版影印", "shelf": "书房C", "add_to_library": False},
        )
        item2_id = rec2.json()["item"]["id"]
        enr2 = client.post(
            f"/api/unresolved/{item2_id}/enrich",
            json={"title": "百年孤独", "source": "douban", "status": "collect"},
        )
        assert enr2.status_code == 200
        b2 = enr2.json()["book"]
        assert b2["title"] == "百年孤独"
        assert b2["note"] == "旧版影印"
        assert b2["shelf"] == "书房C"
        assert b2["status"] == "collect"
        assert enr2.json()["item"]["status"] == "resolved"

        # 5. Manual book creation links book_id on existing pending item without resolving it
        isbn3 = "9787302054900"
        rec3 = client.post("/api/unresolved", json={"isbn": isbn3, "add_to_library": False})
        item3_id = rec3.json()["item"]["id"]
        manual_book = client.post(
            "/api/books",
            json={"isbn": isbn3, "title": "编译原理手录", "source": "manual"},
        )
        assert manual_book.status_code == 201
        listed3 = client.get("/api/unresolved", params={"status": "pending"}).json()["items"]
        match3 = [i for i in listed3 if i["id"] == item3_id][0]
        assert match3["book_id"] == manual_book.json()["id"]
        assert match3["status"] == "pending"

        # 6. record_unresolved(add_to_library=True) syncing title when matching existing unlinked manual book
        isbn4 = "9787111544937"
        unres4 = client.post("/api/unresolved", json={"isbn": isbn4, "add_to_library": False}).json()["item"]
        b4 = client.post("/api/books", json={"isbn": isbn4, "title": "老书A", "source": "manual"}).json()
        sync4 = client.post(
            "/api/unresolved",
            json={"isbn": isbn4, "title": "新书名B", "add_to_library": True},
        )
        assert sync4.status_code == 201
        assert sync4.json()["item"]["id"] == unres4["id"]
        assert sync4.json()["item"]["title"] == "新书名B"
        assert sync4.json()["book"]["id"] == b4["id"]
        assert sync4.json()["book"]["title"] == "新书名B"

        # Confirm none of the above endpoints called external metadata providers
        assert provider.calls == []


def test_retry_deleted_mid_lookup_and_enrich_orphan_cover_cleanup(tmp_path):
    settings = Settings(data_dir=tmp_path)
    stub_provider = _StubProvider()
    stub_covers = _StubCoverStore(settings.covers_dir)
    app = create_app(
        settings=settings,
        provider_chain=ProviderChain([stub_provider]),
        cover_store=stub_covers,
    )
    client = TestClient(app)
    with client:
        repo = app.state.repo
        rec = client.post(
            "/api/unresolved",
            json={"isbn": "9780131103627", "add_to_library": False},
        ).json()["item"]

        # Simulate record deleted during provider.fetch_by_isbn -> retry returns 404
        orig_fetch = stub_provider.fetch_by_isbn

        async def deleting_fetch(isbn: str):
            repo.delete_unresolved(rec["id"])
            return await orig_fetch(isbn)

        stub_provider.fetch_by_isbn = deleting_fetch
        assert client.post(f"/api/unresolved/{rec['id']}/retry").status_code == 404
        stub_provider.fetch_by_isbn = orig_fetch

        # Simulate book deleted during cover download in enrich -> orphan cover removed
        rec2 = client.post(
            "/api/unresolved",
            json={"isbn": "9787544291170", "title": "百年孤独", "add_to_library": True},
        ).json()
        book2_id = rec2["book"]["id"]
        item2_id = rec2["item"]["id"]
        orig_dl = stub_covers.download_and_save

        async def deleting_download(isbn: str, url: str):
            filename = await orig_dl(isbn, url)
            repo.delete(book2_id)
            return filename

        stub_covers.download_and_save = deleting_download
        res = client.post(
            f"/api/unresolved/{item2_id}/enrich",
            json={
                "title": "百年孤独",
                "cover_url": "https://img3.doubanio.com/view/subject/l/public/s1.jpg",
                "source": "douban",
            },
        )
        assert res.status_code == 200
        assert "9787544291170.jpg" in stub_covers.removed
        assert not (settings.covers_dir / "9787544291170.jpg").exists()


def test_unconverged_review_fixes_regressions(tmp_path):
    import asyncio
    import re
    import httpx
    import respx
    from app.services.cover_store import CoverStore

    settings = Settings(data_dir=tmp_path)
    stub_provider = _StubProvider()
    stub_covers = _StubCoverStore(settings.covers_dir)
    app = create_app(
        settings=settings,
        provider_chain=ProviderChain([stub_provider]),
        cover_store=stub_covers,
    )
    client = TestClient(app)
    with client:
        repo = app.state.repo

        # record_unresolved_with_book never overwrites authoritative book title
        # or reopens resolved status (both add_to_library=True and False)
        auth_isbn = "9787111544937"
        auth_book = client.post(
            "/api/books",
            json={"isbn": auth_isbn, "title": "深入理解计算机系统 (第3版)", "source": "douban"},
        ).json()
        r_auth_add = client.post(
            "/api/unresolved",
            json={
                "isbn": auth_isbn,
                "title": "临时占位",
                "provider_errors": ["douban: rate limited"],
                "add_to_library": True,
            },
        )
        assert r_auth_add.status_code == 201
        assert r_auth_add.json()["book"]["title"] == "深入理解计算机系统 (第3版)"
        assert r_auth_add.json()["item"]["title"] == "深入理解计算机系统 (第3版)"
        assert r_auth_add.json()["item"]["status"] == "resolved"

        r_auth_rec = client.post(
            "/api/unresolved",
            json={"isbn": auth_isbn, "provider_errors": ["timeout"], "add_to_library": False},
        )
        assert r_auth_rec.status_code == 201
        assert r_auth_rec.json()["item"]["status"] == "resolved"
        assert r_auth_rec.json()["item"]["attempts"] == 1
        assert client.get(f"/api/books/{auth_book['id']}").json()["title"] == "深入理解计算机系统 (第3版)"

        # POST /api/unresolved/{id}/book attaches manual book without altering
        # attempts, last_tried_at, provider_errors, or existing status (pending or resolved)
        p_isbn = "9780131103627"
        rec_p = client.post(
            "/api/unresolved",
            json={
                "isbn": p_isbn,
                "shelf": "书房预设",
                "note": "原备注",
                "provider_errors": ["openlibrary: 404"],
                "add_to_library": False,
            },
        ).json()["item"]
        assert client.post(f"/api/unresolved/{rec_p['id']}/book", json={"title": "   "}).status_code in {400, 422}
        assert client.post("/api/unresolved/99999/book", json={"title": "x"}).status_code == 404

        # Omitting shelf/note inherits existing unresolved values into the new book and keeps them
        attached_p = client.post(
            f"/api/unresolved/{rec_p['id']}/book",
            json={"title": "C语言影印版", "status": "reading"},
        )
        assert attached_p.status_code == 200
        ap_item = attached_p.json()["item"]
        ap_book = attached_p.json()["book"]
        assert ap_book["title"] == "C语言影印版"
        assert ap_book["source"] == "manual"
        assert ap_book["status"] == "reading"
        assert ap_book["shelf"] == "书房预设"
        assert ap_book["note"] == "原备注"
        assert ap_item["book_id"] == ap_book["id"]
        assert ap_item["shelf"] == "书房预设"
        assert ap_item["note"] == "原备注"
        assert ap_item["attempts"] == rec_p["attempts"]
        assert ap_item["last_tried_at"] == rec_p["last_tried_at"]
        assert ap_item["provider_errors"] == ["openlibrary: 404"]
        assert ap_item["status"] == "pending"

        # Same check for a resolved record with book_id=None
        r_isbn = "9787302054900"
        rec_r = client.post(
            "/api/unresolved",
            json={"isbn": r_isbn, "provider_errors": ["douban: 404"], "add_to_library": False},
        ).json()["item"]
        rec_r = client.patch(f"/api/unresolved/{rec_r['id']}", json={"status": "resolved"}).json()
        attached_r = client.post(
            f"/api/unresolved/{rec_r['id']}/book",
            json={"title": "编译原理手录"},
        )
        assert attached_r.status_code == 200
        assert attached_r.json()["item"]["status"] == "resolved"
        assert attached_r.json()["item"]["attempts"] == rec_r["attempts"]
        assert attached_r.json()["item"]["last_tried_at"] == rec_r["last_tried_at"]
        assert attached_r.json()["item"]["provider_errors"] == ["douban: 404"]

        # Attaching to an item whose ISBN already has an authoritative book preserves title, shelf/note, and resolves
        unres_auth_id = r_auth_rec.json()["item"]["id"]
        client.patch(f"/api/unresolved/{unres_auth_id}", json={"shelf": "客厅A", "note": "初扫备注"})
        attached_auth = client.post(
            f"/api/unresolved/{unres_auth_id}/book",
            json={"title": "不应覆盖豆瓣书名"},
        )
        assert attached_auth.status_code == 200
        assert attached_auth.json()["book"]["title"] == "深入理解计算机系统 (第3版)"
        assert attached_auth.json()["item"]["title"] == "深入理解计算机系统 (第3版)"
        assert attached_auth.json()["item"]["shelf"] == "客厅A"
        assert attached_auth.json()["item"]["note"] == "初扫备注"
        assert attached_auth.json()["item"]["status"] == "resolved"

        # enrich_unresolved omitting source preserves existing books.source
        enr_keep_src = client.post(
            f"/api/unresolved/{unres_auth_id}/enrich",
            json={"title": "深入理解计算机系统（第3版修订）"},
        )
        assert enr_keep_src.status_code == 200
        assert enr_keep_src.json()["book"]["source"] == "douban"

        # mark_unresolved_resolved_by_isbn returns None if book_id no longer exists
        assert repo.mark_unresolved_resolved_by_isbn(p_isbn, book_id=999999) is None
        assert repo.find_unresolved_by_isbn(p_isbn)["status"] == "pending"

        # remove_cover_if_unreferenced protects active book sharing same filename
        c_isbn = "9787544291170"
        rec_c = client.post(
            "/api/unresolved",
            json={"isbn": c_isbn, "title": "百年孤独", "add_to_library": True},
        ).json()
        book_c1_id = rec_c["book"]["id"]
        item_c_id = rec_c["item"]["id"]
        orig_dl = stub_covers.download_and_save

        async def rebuild_during_download(isbn: str, url: str):
            filename = await orig_dl(isbn, url)
            repo.delete(book_c1_id)
            new_book = repo.create({"isbn": isbn, "title": "百年孤独(重建)", "source": "douban"})
            repo.set_cover_file(new_book["id"], filename)
            return filename

        stub_covers.download_and_save = rebuild_during_download
        res_c = client.post(
            f"/api/unresolved/{item_c_id}/enrich",
            json={
                "title": "百年孤独",
                "cover_url": "https://img3.doubanio.com/view/subject/l/public/s2.jpg",
                "source": "douban",
            },
        )
        assert res_c.status_code == 200
        assert (settings.covers_dir / f"{c_isbn}.jpg").exists()
        stub_covers.download_and_save = orig_dl

        # real CoverStore generates distinct filenames per download, and replace_cover_file
        # returns the actually superseded cover so concurrent updates clean intermediate files
        with respx.mock:
            respx.get("https://img3.doubanio.com/view/subject/l/public/a.jpg").mock(
                return_value=httpx.Response(200, content=b"\xff\xd8\xff\xe0A", headers={"content-type": "image/jpeg"})
            )
            respx.get("https://img3.doubanio.com/view/subject/l/public/b.jpg").mock(
                return_value=httpx.Response(200, content=b"\xff\xd8\xff\xe0B", headers={"content-type": "image/jpeg"})
            )
            real_store = CoverStore(tmp_path / "real_covers")

            async def run_downloads():
                f1 = await real_store.download_and_save("9780131103627", "https://img3.doubanio.com/view/subject/l/public/a.jpg")
                f2 = await real_store.download_and_save("9780131103627", "https://img3.doubanio.com/view/subject/l/public/b.jpg")
                return f1, f2

            f1, f2 = asyncio.run(run_downloads())
            assert f1 is not None and f2 is not None
            assert f1 != f2
            assert re.match(r"^9780131103627-[0-9a-f]{8}\.jpg$", f1)
            assert re.match(r"^9780131103627-[0-9a-f]{8}\.jpg$", f2)
            assert (tmp_path / "real_covers" / f1).read_bytes() == b"\xff\xd8\xff\xe0A"
            assert (tmp_path / "real_covers" / f2).read_bytes() == b"\xff\xd8\xff\xe0B"

            # Simulate concurrent cover swap: replace_cover_file returns f1 when overwritten by f2
            repo.set_cover_file(ap_book["id"], f1)
            swapped = repo.replace_cover_file(ap_book["id"], f2)
            assert swapped is not None and swapped[1] == f1
            assert repo.remove_cover_if_unreferenced(real_store, swapped[1]) is True
            assert not (tmp_path / "real_covers" / f1).exists()
            assert (tmp_path / "real_covers" / f2).exists()


def test_options_api_defaults_batch_update_and_export(tmp_path):
    client, _, _ = _make_client(tmp_path)
    with client:
        # 1. Create options & duplicate conflict
        s1 = client.post("/api/options", json={"category": "shelf", "name": "客厅书柜-1", "is_default": True})
        assert s1.status_code == 201
        s1_id = s1.json()["id"]
        assert s1.json()["is_default"] is True

        s2 = client.post("/api/options", json={"category": "shelf", "name": "书房A"})
        assert s2.status_code == 201
        s2_id = s2.json()["id"]

        dup = client.post("/api/options", json={"category": "shelf", "name": "客厅书柜-1"})
        assert dup.status_code == 409

        reserved = client.post("/api/options", json={"category": "shelf", "name": "__none__"})
        assert reserved.status_code == 422
        assert client.post("/api/options", json={"category": "shelf", "name": "__keep__"}).status_code == 422
        assert client.post("/api/options", json={"category": "shelf", "name": "__clear__"}).status_code == 422

        o1 = client.post("/api/options", json={"category": "owner", "name": "爸爸", "is_default": True})
        assert o1.status_code == 201
        o1_id = o1.json()["id"]

        o2 = client.post("/api/options", json={"category": "owner", "name": "妈妈"})
        assert o2.status_code == 201

        # 2. POST /api/books applies defaults when omitted, keeps None when explicitly passed
        b1_resp = client.post("/api/books", json={"isbn": "9787111544937", "title": "默认属性书"})
        assert b1_resp.status_code == 201
        b1 = b1_resp.json()
        assert b1["shelf"] == "客厅书柜-1"
        assert b1["owner"] == "爸爸"

        b2_resp = client.post(
            "/api/books",
            json={"isbn": "9787544291170", "title": "显式清空书", "shelf": None, "owner": None},
        )
        assert b2_resp.status_code == 201
        b2 = b2_resp.json()
        assert b2["shelf"] is None
        assert b2["owner"] is None

        b3_resp = client.post(
            "/api/books",
            json={"isbn": "9780131103627", "title": "指定属性书", "shelf": "书房A", "owner": "妈妈"},
        )
        assert b3_resp.status_code == 201
        b3 = b3_resp.json()

        # 3. GET /api/options summary & unassigned_counts
        opts = client.get("/api/options")
        assert opts.status_code == 200
        opts_data = opts.json()
        assert opts_data["defaults"] == {"shelf": "客厅书柜-1", "owner": "爸爸", "sell_reason": None}
        assert opts_data["unassigned_counts"] == {"shelf": 1, "owner": 1, "sell_reason": 0}
        assert {item["name"]: item["book_count"] for item in opts_data["shelves"]} == {
            "客厅书柜-1": 1,
            "书房A": 1,
        }

        # 4. PATCH /api/options validation, default toggle & rename sync
        assert client.patch(f"/api/options/{s1_id}", json={"name": None}).status_code == 400
        assert client.patch(f"/api/options/{s1_id}", json={"is_default": None}).status_code == 400
        renamed = client.patch(f"/api/options/{s1_id}", json={"name": "客厅主柜", "sync_books": True})
        assert renamed.status_code == 200
        assert client.get(f"/api/books/{b1['id']}").json()["shelf"] == "客厅主柜"

        assert client.patch(f"/api/options/{s2_id}", json={"is_default": True}).status_code == 200
        assert client.get("/api/options").json()["defaults"]["shelf"] == "书房A"

        # 5. GET /api/books filtering by owner and __none__
        listed_all = client.get("/api/books")
        assert listed_all.status_code == 200
        assert listed_all.json()["owners"] == ["爸爸", "妈妈"]

        assert [b["id"] for b in client.get("/api/books", params={"owner": "爸爸"}).json()["items"]] == [b1["id"]]
        assert [b["id"] for b in client.get("/api/books", params={"shelf": "__none__"}).json()["items"]] == [b2["id"]]
        assert [b["id"] for b in client.get("/api/books", params={"owner": "__none__"}).json()["items"]] == [b2["id"]]

        # 6. PATCH /api/books/batch must NOT be shadowed by /api/books/{book_id}
        assert client.patch("/api/books/batch", json={"book_ids": [b1["id"]]}).status_code == 400
        assert client.patch("/api/books/batch", json={"book_ids": [], "shelf": "书房A"}).status_code == 422
        assert client.patch("/api/books/batch", json={"book_ids": [0], "shelf": "书房A"}).status_code == 422

        batch_shelf = client.patch(
            "/api/books/batch",
            json={"book_ids": [b2["id"], b3["id"]], "shelf": "客厅主柜"},
        )
        assert batch_shelf.status_code == 200
        assert batch_shelf.json() == {"updated": 2}
        assert client.get(f"/api/books/{b2['id']}").json()["shelf"] == "客厅主柜"
        assert client.get(f"/api/books/{b2['id']}").json()["owner"] is None
        assert client.get(f"/api/books/{b3['id']}").json()["owner"] == "妈妈"

        batch_clear = client.patch(
            "/api/books/batch",
            json={"book_ids": [b1["id"], b3["id"]], "owner": None},
        )
        assert batch_clear.status_code == 200
        assert batch_clear.json() == {"updated": 2}
        assert client.get(f"/api/books/{b1['id']}").json()["owner"] is None
        assert client.get(f"/api/books/{b3['id']}").json()["owner"] is None

        # 7. Export includes options
        exported = client.get("/api/export")
        assert exported.status_code == 200
        exp_data = exported.json()
        assert "options" in exp_data
        assert [item["name"] for item in exp_data["options"]["shelves"]] == ["客厅主柜", "书房A"]
        assert [item["name"] for item in exp_data["options"]["owners"]] == ["爸爸", "妈妈"]

        # 8. Delete option preserves books & unresolved defaults
        assert client.delete(f"/api/options/{o1_id}").status_code == 204
        assert client.delete(f"/api/options/{o1_id}").status_code == 404
        assert client.get("/api/options").json()["defaults"]["owner"] is None

        # 9. POST /api/unresolved applies default shelf to brand-new record, does not overwrite existing when omitted
        unres1 = client.post(
            "/api/unresolved",
            json={"isbn": "9787302054900", "title": "老书占位", "add_to_library": True},
        )
        assert unres1.status_code == 201
        assert unres1.json()["item"]["shelf"] == "书房A"
        assert unres1.json()["book"]["shelf"] == "书房A"

        unres_again = client.post(
            "/api/unresolved",
            json={"isbn": "9787302054900", "provider_errors": ["douban: 404"], "add_to_library": False},
        )
        assert unres_again.status_code == 201
        assert unres_again.json()["item"]["shelf"] == "书房A"


def test_openlibrary_settings_api_hot_reload_and_persistence(tmp_path):
    import httpx
    import respx

    db_settings = Settings(
        data_dir=tmp_path,
        douban_enabled=True,
        openlibrary_enabled=True,
        openlibrary_proxy=None,
        openlibrary_connect_timeout=2.5,
        douban_min_interval=0.0,
    )

    with respx.mock(assert_all_called=False) as router:
        douban_route = router.get("https://book.douban.com/isbn/9780131103627/").mock(
            return_value=httpx.Response(404)
        )
        ol_route = router.get("https://openlibrary.org/api/books").mock(
            return_value=httpx.Response(
                200,
                json={
                    "ISBN:9780131103627": {
                        "title": "The C Programming Language",
                        "authors": [{"name": "Brian W. Kernighan"}],
                    }
                },
            )
        )

        app1 = create_app(settings=db_settings)
        with TestClient(app1) as client:
            initial = client.get("/api/settings/openlibrary")
            assert initial.status_code == 200
            assert initial.json() == {
                "enabled": True,
                "proxy": None,
                "connect_timeout": 2.5,
                "env_default_enabled": True,
                "env_default_proxy": None,
                "active_providers": ["douban", "openlibrary"],
            }
            assert client.get("/api/health").json()["providers"] == ["douban", "openlibrary"]

            # Invalid proxy inputs rejected with 422
            for bad_proxy in ["socks5://192.168.1.10:7897", "192.168.1.10:7897"]:
                bad_resp = client.patch("/api/settings/openlibrary", json={"proxy": bad_proxy})
                assert bad_resp.status_code == 422, bad_proxy

            # Disable Open Library -> hot reloads /api/health and skips OL during lookup
            disabled = client.patch("/api/settings/openlibrary", json={"enabled": False})
            assert disabled.status_code == 200
            assert disabled.json()["enabled"] is False
            assert disabled.json()["active_providers"] == ["douban"]
            assert client.get("/api/health").json()["providers"] == ["douban"]

            miss = client.get("/api/lookup/9780131103627")
            assert miss.status_code == 200
            assert miss.json()["status"] == "not_found"
            assert ol_route.call_count == 0
            assert douban_route.call_count == 1

            # Re-enable with proxy -> hot reloads and succeeds on lookup
            reenabled = client.patch(
                "/api/settings/openlibrary",
                json={"enabled": True, "proxy": "http://192.168.1.10:7897/"},
            )
            assert reenabled.status_code == 200
            assert reenabled.json()["enabled"] is True
            assert reenabled.json()["proxy"] == "http://192.168.1.10:7897"
            assert reenabled.json()["active_providers"] == ["douban", "openlibrary"]
            assert client.get("/api/health").json()["providers"] == ["douban", "openlibrary"]

            hit = client.get("/api/lookup/9780131103627")
            assert hit.status_code == 200
            assert hit.json()["status"] == "fetched"
            assert hit.json()["metadata"]["source"] == "openlibrary"
            assert ol_route.call_count == 1

            # Export does not include deployment proxy config
            exported = client.get("/api/export")
            assert exported.status_code == 200
            assert "192.168.1.10:7897" not in exported.text

            # Connectivity test: mocked 200 succeeds
            ok_test = client.post("/api/settings/openlibrary/test", json={})
            assert ok_test.status_code == 200
            assert ok_test.json()["ok"] is True
            assert ok_test.json()["via_proxy"] is True
            assert ok_test.json()["proxy"] == "http://192.168.1.10:7897"
            assert ok_test.json()["sample_title"] == "The C Programming Language"

            # Explicit empty proxy overrides saved proxy for direct test
            direct_test = client.post("/api/settings/openlibrary/test", json={"proxy": ""})
            assert direct_test.status_code == 200
            assert direct_test.json()["ok"] is True
            assert direct_test.json()["via_proxy"] is False
            assert direct_test.json()["proxy"] is None

            # Mocked ProxyError & ConnectTimeout return HTTP 200 with ok=False diagnostics
            ol_route.mock(side_effect=httpx.ProxyError("proxy down"))
            proxy_err = client.post("/api/settings/openlibrary/test", json={})
            assert proxy_err.status_code == 200
            assert proxy_err.json()["ok"] is False
            assert "代理" in proxy_err.json()["message"]

            ol_route.mock(side_effect=httpx.ConnectTimeout("timeout"))
            timeout_err = client.post("/api/settings/openlibrary/test", json={"proxy": ""})
            assert timeout_err.status_code == 200
            assert timeout_err.json()["ok"] is False
            assert "直连 Open Library 超时" in timeout_err.json()["message"]

        # Persists across a fresh app instance on the same SQLite DB
        app2 = create_app(settings=db_settings)
        with TestClient(app2) as client2:
            persisted = client2.get("/api/settings/openlibrary")
            assert persisted.status_code == 200
            assert persisted.json()["enabled"] is True
            assert persisted.json()["proxy"] == "http://192.168.1.10:7897"

            # Clearing proxy persists as None across restart
            cleared = client2.patch("/api/settings/openlibrary", json={"proxy": ""})
            assert cleared.status_code == 200
            assert cleared.json()["proxy"] is None

        app3 = create_app(
            settings=Settings(
                data_dir=tmp_path,
                openlibrary_enabled=True,
                openlibrary_proxy="http://env-proxy:7897",
            )
        )
        with TestClient(app3) as client3:
            after_clear = client3.get("/api/settings/openlibrary")
            assert after_clear.status_code == 200
            assert after_clear.json()["proxy"] is None
            assert after_clear.json()["env_default_proxy"] == "http://env-proxy:7897"


def test_douban_rating_filters_and_sell_reason_lifecycle(tmp_path):
    from app.models import DEFAULT_SELL_REASONS

    client, _, _ = _make_client(tmp_path)
    with client:
        # 1. Pre-seeded sell_reason options exist and can be managed
        opts = client.get("/api/options").json()
        assert [item["name"] for item in opts["sell_reasons"]] == list(DEFAULT_SELL_REASONS)
        assert opts["defaults"]["sell_reason"] is None

        first_reason_id = opts["sell_reasons"][0]["id"]
        assert client.patch(
            f"/api/options/{first_reason_id}",
            json={"is_default": True},
        ).status_code == 200
        assert client.get("/api/options").json()["defaults"]["sell_reason"] == DEFAULT_SELL_REASONS[0]

        # 2. Non-read_sell book ignores default sell_reason and rejects explicit sell_reason
        unread_resp = client.post(
            "/api/books",
            json={"isbn": "9787111544937", "title": "高分好书", "douban_rating": 9.3, "status": "unread"},
        )
        assert unread_resp.status_code == 201
        unread_book = unread_resp.json()
        assert unread_book["sell_reason"] is None

        bad_create = client.post(
            "/api/books",
            json={
                "isbn": "9787544291170",
                "title": "非法原因书",
                "status": "reading",
                "sell_reason": "太旧了或破损",
            },
        )
        assert bad_create.status_code == 422

        # 3. read_sell book receives default sell_reason when omitted, respects explicit None
        sell_default_resp = client.post(
            "/api/books",
            json={
                "isbn": "9787544291170",
                "title": "待售默认原因",
                "douban_rating": 6.5,
                "status": "read_sell",
            },
        )
        assert sell_default_resp.status_code == 201
        sell_default = sell_default_resp.json()
        assert sell_default["sell_reason"] == DEFAULT_SELL_REASONS[0]

        sell_blank_resp = client.post(
            "/api/books",
            json={
                "isbn": "9780131103627",
                "title": "待售无原因",
                "douban_rating": 7.5,
                "status": "read_sell",
                "sell_reason": None,
            },
        )
        assert sell_blank_resp.status_code == 201
        sell_blank = sell_blank_resp.json()
        assert sell_blank["sell_reason"] is None

        unrated_resp = client.post(
            "/api/books",
            json={"isbn": "9787302054900", "title": "暂无评分书", "douban_rating": None},
        )
        assert unrated_resp.status_code == 201
        unrated_book = unrated_resp.json()

        # 4. Rating filters and sell_reason filters on GET /api/books
        assert [b["id"] for b in client.get("/api/books", params={"rating_min": 8.0}).json()["items"]] == [
            unread_book["id"]
        ]
        assert {
            b["id"] for b in client.get("/api/books", params={"rating_lt": 8.0}).json()["items"]
        } == {sell_default["id"], sell_blank["id"]}
        assert [
            b["id"] for b in client.get("/api/books", params={"rating_min": 7.0, "rating_max": 8.0}).json()["items"]
        ] == [sell_blank["id"]]
        assert [b["id"] for b in client.get("/api/books", params={"unrated": True}).json()["items"]] == [
            unrated_book["id"]
        ]
        assert [
            b["id"] for b in client.get("/api/books", params={"sell_reason": DEFAULT_SELL_REASONS[0]}).json()["items"]
        ] == [sell_default["id"]]
        assert [
            b["id"] for b in client.get("/api/books", params={"sell_reason": "__none__"}).json()["items"]
        ] == [sell_blank["id"]]
        assert client.get("/api/books", params={"rating_min": 11}).status_code == 422
        assert client.get("/api/books", params={"rating_lt": 0}).status_code == 422

        # 5. Rename sell_reason syncs books
        assert client.patch(
            f"/api/options/{first_reason_id}",
            json={"name": "读完不留", "sync_books": True},
        ).status_code == 200
        assert client.get(f"/api/books/{sell_default['id']}").json()["sell_reason"] == "读完不留"

        # 6. PATCH /api/books/{id} clears sell_reason when leaving read_sell and rejects mismatch
        assert client.patch(
            f"/api/books/{unread_book['id']}",
            json={"sell_reason": "太旧了或破损"},
        ).status_code == 400
        assert client.patch(
            f"/api/books/{unread_book['id']}",
            json={"status": "read_keep", "sell_reason": "太旧了或破损"},
        ).status_code == 422
        switched = client.patch(f"/api/books/{sell_default['id']}", json={"status": "read_keep"})
        assert switched.status_code == 200
        assert switched.json()["sell_reason"] is None

        # 7. PATCH /api/books/batch updates status & sell_reason and enforces invariant
        assert client.patch(
            "/api/books/batch",
            json={"book_ids": [unread_book["id"]], "sell_reason": "太旧了或破损"},
        ).status_code == 400
        assert client.patch(
            "/api/books/batch",
            json={"book_ids": [unread_book["id"]], "status": None},
        ).status_code == 400
        batch_ok = client.patch(
            "/api/books/batch",
            json={
                "book_ids": [sell_default["id"], sell_blank["id"]],
                "status": "read_sell",
                "sell_reason": "太旧了或破损",
            },
        )
        assert batch_ok.status_code == 200
        assert batch_ok.json() == {"updated": 2}
        assert client.get(f"/api/books/{sell_blank['id']}").json()["sell_reason"] == "太旧了或破损"

        # 8. Export includes options.sell_reasons and book.sell_reason
        exported = client.get("/api/export").json()
        assert "sell_reasons" in exported["options"]
        assert "读完不留" in [item["name"] for item in exported["options"]["sell_reasons"]]
        exported_blank = next(b for b in exported["books"] if b["id"] == sell_blank["id"])
        assert exported_blank["sell_reason"] == "太旧了或破损"

        # 9. Delete sell_reason option preserves existing books' sell_reason
        broken_opt = next(item for item in exported["options"]["sell_reasons"] if item["name"] == "太旧了或破损")
        assert client.delete(f"/api/options/{broken_opt['id']}").status_code == 204
        assert client.get(f"/api/books/{sell_blank['id']}").json()["sell_reason"] == "太旧了或破损"

        # 10. Enrich unresolved rejects non-null sell_reason when status != read_sell,
        # and accepts it when status == read_sell
        unres = client.post(
            "/api/unresolved",
            json={"isbn": "9787121380471", "title": "占位待补", "add_to_library": False},
        ).json()["item"]
        assert client.post(
            f"/api/unresolved/{unres['id']}/enrich",
            json={"title": "补全书", "status": "unread", "sell_reason": "未读完，质量差"},
        ).status_code == 400
        enr_ok = client.post(
            f"/api/unresolved/{unres['id']}/enrich",
            json={"title": "补全书", "status": "read_sell", "sell_reason": "未读完，质量差"},
        )
        assert enr_ok.status_code == 200
        assert enr_ok.json()["book"]["status"] == "read_sell"
        assert enr_ok.json()["book"]["sell_reason"] == "未读完，质量差"


def test_stats_api_filters_and_static_assets(tmp_path):
    import re

    client, _, _ = _make_client(tmp_path)
    with client:
        # Static assets & navigation structure
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        html = index_resp.text
        assert 'id="tab-stats"' in html
        assert 'id="btn-header-settings"' in html
        assert client.get("/js/stats_view.js").status_code == 200
        assert client.get("/styles.css").status_code == 200

        mobile_nav_match = re.search(r'<nav class="mobile-nav"[^>]*>(.*?)</nav>', html, re.S)
        assert mobile_nav_match is not None
        mobile_tabs = re.findall(r'data-tab="([^"]+)"', mobile_nav_match.group(1))
        assert mobile_tabs == ["scan", "shelf", "pending", "stats"]

        # Seed books
        books = [
            {
                "isbn": "9787111544937",
                "title": "深入理解计算机系统",
                "owner": "爸爸",
                "shelf": "书房",
                "status": "read_keep",
                "douban_rating": 9.7,
                "tags": ["计算机", "经典"],
            },
            {
                "isbn": "9787544291170",
                "title": "百年孤独",
                "owner": "爸爸",
                "shelf": "客厅",
                "status": "unread",
                "douban_rating": 9.3,
                "tags": ["文学", "经典"],
            },
            {
                "isbn": "9780131103627",
                "title": "C 程序设计语言",
                "owner": "妈妈",
                "shelf": "客厅",
                "status": "read_keep",
                "douban_rating": 8.4,
                "tags": ["计算机"],
            },
            {
                "isbn": "9787302054900",
                "title": "无评分旧书",
                "owner": None,
                "shelf": "客厅",
                "status": "unread",
                "douban_rating": None,
                "tags": ["工具"],
            },
        ]
        for payload in books:
            resp = client.post("/api/books", json=payload)
            assert resp.status_code == 201

        # Full stats
        full_resp = client.get("/api/stats")
        assert full_resp.status_code == 200
        full = full_resp.json()
        assert full["overview"]["library_total"] == 4
        assert full["overview"]["total"] == 4
        assert full["overview"]["rated_count"] == 3
        assert full["overview"]["unrated_count"] == 1
        assert full["overview"]["avg_rating"] == 9.13
        assert full["overview"]["median_rating"] == 9.3
        assert [item["key"] for item in full["by_owner"]] == ["爸爸", "妈妈", "__none__"]
        assert [item["key"] for item in full["by_shelf"]] == ["客厅", "书房"]
        assert full["by_rating_coarse"][-1]["key"] == "unrated"
        assert full["by_rating_coarse"][-1]["count"] == 1
        assert "经典" in [t["name"] for t in full["tags"]]

        # Filter by owner
        dad = client.get("/api/stats", params={"owner": "爸爸"}).json()
        assert dad["overview"]["library_total"] == 4
        assert dad["overview"]["total"] == 2
        assert dad["overview"]["avg_rating"] == 9.5
        assert dad["overview"]["median_rating"] == 9.5

        # Filter by unassigned owner
        unassigned = client.get("/api/stats", params={"owner": "__none__"}).json()
        assert unassigned["overview"]["total"] == 1
        assert unassigned["overview"]["unrated_count"] == 1
        assert unassigned["overview"]["avg_rating"] is None

        # Filter by shelf, status, tag, unrated, rating_min
        assert client.get("/api/stats", params={"shelf": "客厅"}).json()["overview"]["total"] == 3
        assert client.get("/api/stats", params={"status": "read_keep"}).json()["overview"]["total"] == 2
        assert client.get("/api/stats", params={"tag": "经典"}).json()["overview"]["total"] == 2
        assert client.get("/api/stats", params={"unrated": "false"}).json()["overview"]["total"] == 3
        assert client.get("/api/stats", params={"rating_min": 9.0}).json()["overview"]["total"] == 2

        # Invalid rating bounds -> 422
        assert client.get("/api/stats", params={"rating_min": 11}).status_code == 422
        assert client.get("/api/stats", params={"rating_lt": 0}).status_code == 422

        # Half-open rating_lt drill-down contract for >1-decimal ratings and gte:8.5 intersection
        frac_resp = client.post(
            "/api/books",
            json={
                "isbn": "9787121380471",
                "title": "小数评分书",
                "douban_rating": 6.95,
            },
        )
        assert frac_resp.status_code == 201
        frac_stats = client.get("/api/stats").json()
        bucket_6_7 = next(b for b in frac_stats["by_rating_coarse"] if b["key"] == "6_7")
        assert bucket_6_7["count"] == 1
        assert bucket_6_7["rating_lt"] == 7.0
        assert (
            len(
                client.get(
                    "/api/books",
                    params={
                        "rating_min": bucket_6_7["rating_min"],
                        "rating_lt": bucket_6_7["rating_lt"],
                    },
                ).json()["items"]
            )
            == 1
        )
        assert (
            len(
                client.get(
                    "/api/books",
                    params={"rating_min": 8.5, "rating_lt": 9.0},
                ).json()["items"]
            )
            == 0
        )
