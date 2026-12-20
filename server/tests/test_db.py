import sqlite3

import pytest

from app.db import BookRepository, DuplicateIsbnError


def test_create_find_and_duplicate_constraint(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        created = repo.create(
            {
                "isbn": "9787111544937",
                "title": "深入理解计算机系统 (第3版)",
                "author": "Randal E. Bryant / David O'Hallaron",
                "status": "unread",
                "shelf": "书房-1层",
                "source": "douban",
                "added_at": 1000,
            }
        )
        assert created["id"] > 0
        assert repo.find_by_isbn("9787111544937")["id"] == created["id"]
        assert repo.find_by_isbn("9780000000000") is None

        with pytest.raises(DuplicateIsbnError) as exc_info:
            repo.create(
                {
                    "isbn": "9787111544937",
                    "title": "重复书目",
                    "source": "manual",
                }
            )
        assert exc_info.value.isbn == "9787111544937"
        assert exc_info.value.existing_book is not None
        assert exc_info.value.existing_book["id"] == created["id"]
    finally:
        repo.close()


def test_list_order_search_filter_shelves_and_stats(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        repo.create(
            {
                "isbn": "9787111544937",
                "title": "深入理解计算机系统",
                "author": "Randal E. Bryant",
                "publisher": "机械工业出版社",
                "status": "reading",
                "shelf": "书房-1层",
                "added_at": 1000,
            }
        )
        repo.create(
            {
                "isbn": "9787544291170",
                "title": "百年孤独",
                "author": "加西亚·马尔克斯",
                "publisher": "南海出版公司",
                "status": "read_keep",
                "shelf": "客厅-2层",
                "added_at": 2000,
            }
        )

        ordered = repo.list_books()
        assert [b["isbn"] for b in ordered] == ["9787544291170", "9787111544937"]

        assert len(repo.list_books(q="马尔克斯")) == 1
        assert len(repo.list_books(q="9787111544937")) == 1
        assert len(repo.list_books(status="reading")) == 1
        assert len(repo.list_books(shelf="客厅-2层")) == 1

        assert repo.list_shelves() == ["书房-1层", "客厅-2层"]
        assert repo.stats() == {
            "total": 2,
            "by_status": {"reading": 1, "read_keep": 1},
        }
    finally:
        repo.close()


def test_update_set_cover_and_delete(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        created = repo.create(
            {
                "isbn": "9787544291170",
                "title": "百年孤独",
                "status": "unread",
                "shelf": "A",
            }
        )
        updated = repo.update(
            created["id"],
            {"status": "read_keep", "shelf": None, "note": "经典"},
        )
        assert updated["status"] == "read_keep"
        assert updated["shelf"] is None
        assert updated["note"] == "经典"

        with_cover = repo.set_cover_file(created["id"], "9787544291170.jpg")
        assert with_cover["cover_file"] == "9787544291170.jpg"

        deleted = repo.delete(created["id"])
        assert deleted["cover_file"] == "9787544291170.jpg"
        assert repo.get_by_id(created["id"]) is None
        assert repo.delete(created["id"]) is None
    finally:
        repo.close()


def test_tags_exact_filter_search_and_counts(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        repo.create(
            {
                "isbn": "9787111544937",
                "title": "深入理解计算机系统",
                "tags": ["计算机", "经典", "计算机"],
                "note": "硬核教材",
                "added_at": 1000,
            }
        )
        repo.create(
            {
                "isbn": "9787544291170",
                "title": "百年孤独",
                "tags": ["文学", "经典", "计算机科学"],
                "added_at": 2000,
            }
        )

        # Exact tag match must NOT falsely match substring "计算机科学"
        only_cs = repo.list_books(tag="计算机")
        assert [b["isbn"] for b in only_cs] == ["9787111544937"]
        assert only_cs[0]["tags"] == ["计算机", "经典"]

        # q search matches both tags and note
        assert [b["isbn"] for b in repo.list_books(q="硬核教材")] == ["9787111544937"]
        assert len(repo.list_books(q="计算机")) == 2

        # Tag aggregation counts and order (count DESC, name ASC)
        assert repo.list_tags() == [
            {"name": "经典", "count": 2},
            {"name": "文学", "count": 1},
            {"name": "计算机", "count": 1},
            {"name": "计算机科学", "count": 1},
        ]

        # Updating tags replaces list cleanly
        updated = repo.update(only_cs[0]["id"], {"tags": ["CSAPP", "经典", "CSAPP"]})
        assert updated["tags"] == ["CSAPP", "经典"]
        assert repo.list_books(tag="计算机") == []
    finally:
        repo.close()


def test_schema_migration_adds_tags_column(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            isbn TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            subtitle TEXT,
            author TEXT,
            translator TEXT,
            publisher TEXT,
            pub_date TEXT,
            pages TEXT,
            price TEXT,
            description TEXT,
            douban_rating REAL,
            douban_url TEXT,
            cover_url TEXT,
            cover_file TEXT,
            status TEXT NOT NULL DEFAULT 'unread',
            shelf TEXT,
            note TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            added_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO books (isbn, title, added_at, updated_at) VALUES (?, ?, ?, ?)",
        ("9787111544937", "旧库测试书", 1000, 1000),
    )
    conn.commit()
    conn.close()

    repo = BookRepository(db_path)
    try:
        book = repo.find_by_isbn("9787111544937")
        assert book is not None
        assert book["title"] == "旧库测试书"
        assert book["tags"] == []
        assert repo.list_unresolved(status="all") == []
        assert repo.unresolved_stats() == {"pending": 0, "resolved": 0, "total": 0}
    finally:
        repo.close()


def test_unresolved_isbns_crud_upsert_and_stats(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        first = repo.record_unresolved(
            isbn="9780131103627",
            raw_isbn="0-13-110362-8",
            isbn10="0131103628",
            shelf="书房上层",
            note="影印老书",
            provider_errors=["douban: 404"],
        )
        assert first["attempts"] == 1
        assert first["raw_isbn"] == "0-13-110362-8"
        assert first["isbn10"] == "0131103628"
        assert first["provider_errors"] == ["douban: 404"]
        assert first["status"] == "pending"

        # Upsert with canonical ISBN-13 must preserve original 10-digit raw_isbn
        second = repo.record_unresolved(
            isbn="9780131103627",
            raw_isbn="9780131103627",
            provider_errors=["openlibrary: 404"],
        )
        assert second["id"] == first["id"]
        assert second["attempts"] == 2
        assert second["raw_isbn"] == "0-13-110362-8"
        assert second["shelf"] == "书房上层"
        assert second["note"] == "影印老书"
        assert second["provider_errors"] == ["openlibrary: 404"]

        # Create a second unresolved record and filter by query & status
        other = repo.record_unresolved(
            isbn="9787302054900",
            raw_isbn="7-302-05490-8",
            isbn10="7302054908",
            title="编译原理影印版",
        )
        assert [r["isbn"] for r in repo.list_unresolved(status="pending", q="编译")] == ["9787302054900"]
        assert [r["isbn"] for r in repo.list_unresolved(status="pending", q="0131103628")] == ["9780131103627"]
        assert repo.unresolved_stats() == {"pending": 2, "resolved": 0, "total": 2}

        resolved = repo.update_unresolved(other["id"], {"status": "resolved"})
        assert resolved["status"] == "resolved"
        assert repo.unresolved_stats() == {"pending": 1, "resolved": 1, "total": 2}
        assert len(repo.list_unresolved(status="all")) == 2
        assert len(repo.list_unresolved(status="resolved")) == 1

        deleted = repo.delete_unresolved(other["id"])
        assert deleted is not None and deleted["id"] == other["id"]
        assert repo.get_unresolved_by_id(other["id"]) is None
    finally:
        repo.close()


def test_unresolved_book_sync_enrich_and_delete(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        book = repo.create(
            {
                "isbn": "9787302054900",
                "title": "临时书名",
                "status": "reading",
                "shelf": "客厅-2层",
                "note": "我的批注",
                "tags": ["影印版", "计算机"],
                "source": "manual",
            }
        )
        item = repo.record_unresolved(
            isbn="9787302054900",
            raw_isbn="7-302-05490-8",
            isbn10="7302054908",
            title="临时书名",
            book_id=book["id"],
        )

        # Updating book title syncs unresolved title
        repo.update(book["id"], {"title": "书库修改后书名"})
        assert repo.get_unresolved_by_id(item["id"])["title"] == "书库修改后书名"

        # Updating unresolved title syncs book title
        repo.update_unresolved(item["id"], {"title": "待补全修改后书名"})
        assert repo.get_by_id(book["id"])["title"] == "待补全修改后书名"

        # Enrich preserves user status/shelf/note, merges tags, updates bibliographic fields & title sync
        enriched = repo.enrich_book(
            book["id"],
            {
                "title": "编译原理（正式书名）",
                "author": "Aho / Ullman",
                "publisher": "清华大学出版社",
                "tags": ["计算机", "编译原理"],
                "source": "douban",
            },
            cover_file="9787302054900.jpg",
        )
        assert enriched["title"] == "编译原理（正式书名）"
        assert enriched["author"] == "Aho / Ullman"
        assert enriched["status"] == "reading"
        assert enriched["shelf"] == "客厅-2层"
        assert enriched["note"] == "我的批注"
        assert enriched["tags"] == ["影印版", "计算机", "编译原理"]
        assert enriched["source"] == "douban"
        assert enriched["cover_file"] == "9787302054900.jpg"
        assert repo.get_unresolved_by_id(item["id"])["title"] == "编译原理（正式书名）"

        # Deleting book clears unresolved.book_id instead of deleting unresolved record
        repo.delete(book["id"])
        after_delete = repo.get_unresolved_by_id(item["id"])
        assert after_delete is not None
        assert after_delete["book_id"] is None
    finally:
        repo.close()
