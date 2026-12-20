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
