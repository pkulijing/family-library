import sqlite3

import pytest

from app.db import UNASSIGNED_FILTER, BookRepository, DuplicateIsbnError, DuplicateOptionError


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


def test_legacy_migration_adds_owner_and_seeds_options_once(tmp_path):
    db_path = tmp_path / "legacy_shelves.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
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
            tags TEXT NOT NULL DEFAULT '[]',
            source TEXT NOT NULL DEFAULT 'manual',
            added_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );
        CREATE TABLE unresolved_isbns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            isbn TEXT NOT NULL UNIQUE,
            raw_isbn TEXT NOT NULL,
            isbn10 TEXT,
            title TEXT,
            shelf TEXT,
            note TEXT,
            provider_errors TEXT NOT NULL DEFAULT '[]',
            attempts INTEGER NOT NULL DEFAULT 1,
            book_id INTEGER,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            last_tried_at INTEGER NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO books (isbn, title, shelf, added_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("9787111544937", "旧书A", "客厅书柜", 1000, 1000),
    )
    conn.execute(
        "INSERT INTO books (isbn, title, shelf, added_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("9787544291170", "旧书B", "   ", 1001, 1001),
    )
    conn.execute(
        "INSERT INTO unresolved_isbns (isbn, raw_isbn, shelf, created_at, updated_at, last_tried_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ("9787302054900", "9787302054900", "书房上层", 1002, 1002, 1002),
    )
    conn.commit()
    conn.close()

    repo = BookRepository(db_path)
    try:
        book_a = repo.find_by_isbn("9787111544937")
        assert book_a is not None and book_a["owner"] is None
        unres = repo.find_unresolved_by_isbn("9787302054900")
        assert unres is not None and unres["owner"] is None

        shelf_options = repo.list_options("shelf")
        assert [opt["name"] for opt in shelf_options] == ["书房上层", "客厅书柜"]
        assert all(opt["is_default"] is False for opt in shelf_options)
        assert {opt["name"]: opt["book_count"] for opt in shelf_options} == {
            "书房上层": 0,
            "客厅书柜": 1,
        }

        # Delete a seeded option and reopen repo -> must NOT resurrect
        living_opt = next(opt for opt in shelf_options if opt["name"] == "客厅书柜")
        repo.delete_option(living_opt["id"])
    finally:
        repo.close()

    repo2 = BookRepository(db_path)
    try:
        assert [opt["name"] for opt in repo2.list_options("shelf")] == ["书房上层"]
        # Existing book still retains its shelf value and appears in list_shelves()
        assert repo2.find_by_isbn("9787111544937")["shelf"] == "客厅书柜"
        assert repo2.list_shelves() == ["书房上层", "客厅书柜"]
    finally:
        repo2.close()


def test_legacy_migration_trims_padded_option_values(tmp_path):
    db_path = tmp_path / "legacy_padded.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            isbn TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unread',
            shelf TEXT,
            note TEXT,
            tags TEXT NOT NULL DEFAULT '[]',
            source TEXT NOT NULL DEFAULT 'manual',
            added_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO books (isbn, title, shelf, added_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("9787111544937", "带空格书架", " 客厅书柜 ", 1000, 1000),
    )
    conn.commit()
    conn.close()

    repo = BookRepository(db_path)
    try:
        opts = repo.list_options("shelf")
        assert [(o["name"], o["book_count"]) for o in opts] == [("客厅书柜", 1)]
        assert repo.list_shelves() == ["客厅书柜"]
        assert len(repo.list_books(shelf="客厅书柜")) == 1
        repo.update_option(opts[0]["id"], name="客厅主柜", sync_books=True)
        assert repo.find_by_isbn("9787111544937")["shelf"] == "客厅主柜"
    finally:
        repo.close()


def test_update_option_idempotent_default_does_not_leak_transaction(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        opt = repo.create_option("shelf", "客厅", is_default=True)
        assert repo._conn.in_transaction is False
        again = repo.update_option(opt["id"], is_default=True)
        assert again["is_default"] is True
        assert repo._conn.in_transaction is False
    finally:
        repo.close()


def test_unresolved_and_book_bidirectional_shelf_owner_sync(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        repo.create_option("shelf", "默认架", is_default=True)
        repo.create_option("owner", "爸爸", is_default=True)

        # apply_defaults=True only fills defaults for new unresolved records, preserves existing when _UNSET
        first_item, first_book = repo.record_unresolved_with_book(
            isbn="9787302054900",
            raw_isbn="9787302054900",
            title="占位书",
            add_to_library=True,
            apply_defaults=True,
        )
        assert first_item["shelf"] == "默认架"
        assert first_item["owner"] == "爸爸"
        assert first_book["shelf"] == "默认架"
        assert first_book["owner"] == "爸爸"

        # update_unresolved syncs shelf/owner back to linked book
        updated_item = repo.update_unresolved(
            first_item["id"],
            {"shelf": "书房A", "owner": "妈妈"},
        )
        assert updated_item["shelf"] == "书房A"
        assert updated_item["owner"] == "妈妈"
        assert repo.get_by_id(first_book["id"])["shelf"] == "书房A"
        assert repo.get_by_id(first_book["id"])["owner"] == "妈妈"

        # Re-recording with omitted shelf/owner preserves existing values under lock
        re_item, re_book = repo.record_unresolved_with_book(
            isbn="9787302054900",
            raw_isbn="9787302054900",
            provider_errors=["404"],
            apply_defaults=True,
        )
        assert re_item["shelf"] == "书房A"
        assert re_item["owner"] == "妈妈"
        assert re_book["shelf"] == "书房A"
        assert re_book["owner"] == "妈妈"

        # enrich_unresolved_and_book syncs updated shelf/owner back to unresolved record
        enr_item, enr_book = repo.enrich_unresolved_and_book(
            first_item["id"],
            {"title": "正式书名", "shelf": "客厅B", "owner": "孩子", "source": "douban"},
        )
        assert enr_book["shelf"] == "客厅B"
        assert enr_book["owner"] == "孩子"
        assert enr_item["shelf"] == "客厅B"
        assert enr_item["owner"] == "孩子"

        # attach_manual_book_to_unresolved syncs shelf/owner to existing manual book
        manual_book = repo.create(
            {"isbn": "9787111544937", "title": "手录书", "shelf": "旧架", "owner": "旧主", "source": "manual"}
        )
        unres2 = repo.record_unresolved(isbn="9787111544937", raw_isbn="9787111544937")
        att_item, att_book = repo.attach_manual_book_to_unresolved(
            unres2["id"],
            title="手录书改",
            shelf="新架",
            owner="新主",
        )
        assert att_item["shelf"] == "新架"
        assert att_item["owner"] == "新主"
        assert att_book["id"] == manual_book["id"]
        assert att_book["shelf"] == "新架"
        assert att_book["owner"] == "新主"

        # Atomic summary & export snapshots exist and stay self-consistent
        summary = repo.get_options_summary()
        assert summary["defaults"] == {"shelf": "默认架", "owner": "爸爸", "sell_reason": None}
        snapshot = repo.export_snapshot()
        assert len(snapshot["books"]) == 2
        assert len(snapshot["unresolved"]) == 2
        assert len(snapshot["shelves"]) == 1
        assert len(snapshot["owners"]) == 1
        assert len(snapshot["sell_reasons"]) == 3
    finally:
        repo.close()


def test_options_crud_single_default_rename_sync_and_delete(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        s1 = repo.create_option("shelf", "书房A", is_default=True)
        s2 = repo.create_option("shelf", "客厅B", is_default=False)
        o1 = repo.create_option("owner", "爸爸", is_default=True)
        assert s1["is_default"] is True
        assert repo.get_defaults() == {"shelf": "书房A", "owner": "爸爸", "sell_reason": None}

        with pytest.raises(DuplicateOptionError):
            repo.create_option("shelf", "书房A")

        # Switching default clears previous default in same category
        s2_def = repo.update_option(s2["id"], is_default=True)
        assert s2_def["is_default"] is True
        assert repo.get_option_by_id(s1["id"])["is_default"] is False
        assert repo.get_defaults() == {"shelf": "客厅B", "owner": "爸爸", "sell_reason": None}

        # Clearing default leaves category with no default
        repo.update_option(s2["id"], is_default=False)
        assert repo.get_defaults() == {"shelf": None, "owner": "爸爸", "sell_reason": None}

        b1 = repo.create(
            {
                "isbn": "9787111544937",
                "title": "CSAPP",
                "shelf": "书房A",
                "owner": "爸爸",
            }
        )
        u1 = repo.record_unresolved(
            isbn="9787302054900",
            raw_isbn="9787302054900",
            shelf="书房A",
            owner="爸爸",
            book_id=None,
        )
        b2 = repo.create({"isbn": "9787544291170", "title": "百年孤独"})
        assert repo.unassigned_counts() == {"shelf": 1, "owner": 1, "sell_reason": 0}

        # Rename syncs books and unresolved_isbns
        renamed = repo.update_option(s1["id"], name="书房一号柜", sync_books=True)
        assert renamed["name"] == "书房一号柜"
        assert renamed["book_count"] == 1
        assert repo.get_by_id(b1["id"])["shelf"] == "书房一号柜"
        assert repo.get_unresolved_by_id(u1["id"])["shelf"] == "书房一号柜"
        assert repo.get_by_id(b2["id"])["shelf"] is None

        # Rename collision raises DuplicateOptionError and rolls back
        with pytest.raises(DuplicateOptionError):
            repo.update_option(s1["id"], name="客厅B", sync_books=True)
        assert repo.get_by_id(b1["id"])["shelf"] == "书房一号柜"

        # Delete keeps existing book values intact
        repo.delete_option(o1["id"])
        assert repo.get_option_by_id(o1["id"]) is None
        assert repo.get_by_id(b1["id"])["owner"] == "爸爸"
        assert repo.get_defaults()["owner"] is None
    finally:
        repo.close()


def test_filter_by_owner_unassigned_and_batch_update_chunked(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        b1 = repo.create({"isbn": "9787111544937", "title": "书一", "shelf": "A架", "owner": "妈妈"})
        b2 = repo.create({"isbn": "9787544291170", "title": "书二", "shelf": "", "owner": None})
        b3 = repo.create({"isbn": "9780131103627", "title": "书三", "shelf": None, "owner": "爸爸"})
        u3 = repo.record_unresolved(
            isbn="9780131103627",
            raw_isbn="9780131103627",
            shelf=None,
            owner="爸爸",
            book_id=b3["id"],
        )

        assert [b["id"] for b in repo.list_books(owner="妈妈")] == [b1["id"]]
        assert [b["id"] for b in repo.list_books(q="妈妈")] == [b1["id"]]
        assert {b["id"] for b in repo.list_books(shelf=UNASSIGNED_FILTER)} == {b2["id"], b3["id"]}
        assert [b["id"] for b in repo.list_books(owner=UNASSIGNED_FILTER)] == [b2["id"]]

        # Partial update: only shelf
        assert repo.batch_update_books([b2["id"], b3["id"]], shelf="新书架") == 2
        assert repo.get_by_id(b2["id"])["shelf"] == "新书架"
        assert repo.get_by_id(b2["id"])["owner"] is None
        assert repo.get_by_id(b3["id"])["owner"] == "爸爸"
        assert repo.get_unresolved_by_id(u3["id"])["shelf"] == "新书架"

        # Explicit clear owner to None, leaving shelf untouched
        assert repo.batch_update_books([b1["id"], b3["id"]], owner=None) == 2
        assert repo.get_by_id(b1["id"])["shelf"] == "A架"
        assert repo.get_by_id(b1["id"])["owner"] is None
        assert repo.get_unresolved_by_id(u3["id"])["owner"] is None

        # Chunked batch update across > 400 books
        extra_ids = []
        for idx in range(450):
            row = repo.create({"isbn": f"978999{idx:07d}", "title": f"藏书{idx}"})
            extra_ids.append(row["id"])
        assert repo.batch_update_books(extra_ids, shelf="总库", owner="全家") == 450
        assert len(repo.list_books(shelf="总库", owner="全家")) == 450
    finally:
        repo.close()


def test_openlibrary_settings_meta_override_and_clear(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        # Falls back to env defaults when unset in DB
        assert repo.get_openlibrary_settings(
            default_enabled=True,
            default_proxy="http://192.168.1.10:7897",
        ) == {"enabled": True, "proxy": "http://192.168.1.10:7897"}

        # Saving explicit empty proxy overrides non-empty env default to None
        saved = repo.save_openlibrary_settings(enabled=False, proxy="")
        assert saved == {"enabled": False, "proxy": None}
        assert repo.get_openlibrary_settings(
            default_enabled=True,
            default_proxy="http://192.168.1.10:7897",
        ) == {"enabled": False, "proxy": None}

        # Updating back to enabled with proxy persists accurately
        saved2 = repo.save_openlibrary_settings(
            enabled=True,
            proxy="http://192.168.1.20:7897",
        )
        assert saved2 == {"enabled": True, "proxy": "http://192.168.1.20:7897"}
        assert repo.get_meta("openlibrary_enabled") == "1"
        assert repo.get_meta("openlibrary_proxy") == "http://192.168.1.20:7897"
        assert repo.get_openlibrary_settings(
            default_enabled=False,
            default_proxy=None,
        ) == {"enabled": True, "proxy": "http://192.168.1.20:7897"}
    finally:
        repo.close()


def test_legacy_options_table_migrates_check_constraint_and_seeds_sell_reasons_once(tmp_path):
    from app.models import DEFAULT_SELL_REASONS

    db_path = tmp_path / "legacy_options_v1.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            isbn TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unread',
            shelf TEXT,
            owner TEXT,
            note TEXT,
            tags TEXT NOT NULL DEFAULT '[]',
            source TEXT NOT NULL DEFAULT 'manual',
            added_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );
        CREATE TABLE library_options (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL CHECK(category IN ('shelf', 'owner')),
            name TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            UNIQUE(category, name)
        );
        CREATE INDEX idx_library_options_category
            ON library_options (category, sort_order ASC, id ASC);
        CREATE UNIQUE INDEX idx_library_options_single_default
            ON library_options (category) WHERE is_default = 1;
        CREATE TABLE app_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        INSERT INTO library_options (id, category, name, is_default, sort_order, created_at, updated_at)
            VALUES (10, 'shelf', '客厅主柜', 1, 0, 1000, 1000);
        INSERT INTO library_options (id, category, name, is_default, sort_order, created_at, updated_at)
            VALUES (20, 'owner', '爸爸', 1, 0, 1000, 1000);
        INSERT INTO app_meta (key, value) VALUES ('options_seeded_v1', '1');
        """
    )
    conn.commit()
    conn.close()

    repo = BookRepository(db_path)
    try:
        shelves = repo.list_options("shelf")
        owners = repo.list_options("owner")
        assert [(o["id"], o["name"], o["is_default"]) for o in shelves] == [(10, "客厅主柜", True)]
        assert [(o["id"], o["name"], o["is_default"]) for o in owners] == [(20, "爸爸", True)]

        reasons = repo.list_options("sell_reason")
        assert [o["name"] for o in reasons] == list(DEFAULT_SELL_REASONS)
        assert all(o["is_default"] is False for o in reasons)

        # Create, set default, rename and delete sell_reason options cleanly after CHECK rebuild
        extra = repo.create_option("sell_reason", "重复购买", is_default=True)
        assert repo.get_defaults()["sell_reason"] == "重复购买"
        renamed = repo.update_option(extra["id"], name="买重了", sync_books=True)
        assert renamed["name"] == "买重了"
        assert repo.get_defaults()["sell_reason"] == "买重了"

        first_default = reasons[0]
        repo.delete_option(first_default["id"])
    finally:
        repo.close()

    # Reopening repo must NOT resurrect the deleted seeded sell_reason
    repo2 = BookRepository(db_path)
    try:
        names = [o["name"] for o in repo2.list_options("sell_reason")]
        assert DEFAULT_SELL_REASONS[0] not in names
        assert "买重了" in names
        assert repo2.get_defaults() == {
            "shelf": "客厅主柜",
            "owner": "爸爸",
            "sell_reason": "买重了",
        }
    finally:
        repo2.close()


def test_sell_reason_invariants_option_rename_sync_and_batch_update(tmp_path):
    from app.db import InvalidSellReasonError

    repo = BookRepository(tmp_path / "library.db")
    try:
        # Cannot create non-read_sell book with sell_reason
        with pytest.raises(InvalidSellReasonError):
            repo.create(
                {
                    "isbn": "9787111544937",
                    "title": "不允许原因的未读书",
                    "status": "unread",
                    "sell_reason": "读完，不值得收藏",
                }
            )

        b1 = repo.create(
            {
                "isbn": "9787111544937",
                "title": "待出售A",
                "status": "read_sell",
                "sell_reason": "读完，不值得收藏",
            }
        )
        b2 = repo.create(
            {
                "isbn": "9787544291170",
                "title": "未读书B",
                "status": "unread",
            }
        )
        b3 = repo.create(
            {
                "isbn": "9780131103627",
                "title": "待出售无原因C",
                "status": "read_sell",
            }
        )
        assert repo.unassigned_counts()["sell_reason"] == 1

        # Rename sell_reason option syncs books without touching unresolved_isbns
        reason_opt = next(
            o for o in repo.list_options("sell_reason") if o["name"] == "读完，不值得收藏"
        )
        assert reason_opt["book_count"] == 1
        repo.update_option(reason_opt["id"], name="看完即出", sync_books=True)
        assert repo.get_by_id(b1["id"])["sell_reason"] == "看完即出"
        assert repo.list_sell_reasons()[0] == "看完即出"

        # Switching status away from read_sell automatically clears sell_reason
        moved = repo.update(b1["id"], {"status": "read_keep"})
        assert moved["status"] == "read_keep"
        assert moved["sell_reason"] is None

        # Cannot set non-null sell_reason when status != read_sell
        with pytest.raises(InvalidSellReasonError):
            repo.update(b2["id"], {"sell_reason": "太旧了或破损"})

        # Batch setting sell_reason without status rejects mixed selection and rolls back
        with pytest.raises(InvalidSellReasonError):
            repo.batch_update_books([b2["id"], b3["id"]], sell_reason="太旧了或破损")
        assert repo.get_by_id(b3["id"])["sell_reason"] is None

        # Batch setting status=read_sell + sell_reason succeeds across all selected books
        assert (
            repo.batch_update_books(
                [b1["id"], b2["id"], b3["id"]],
                status="read_sell",
                sell_reason="未读完，质量差",
            )
            == 3
        )
        for bid in (b1["id"], b2["id"], b3["id"]):
            row = repo.get_by_id(bid)
            assert row["status"] == "read_sell"
            assert row["sell_reason"] == "未读完，质量差"

        # Batch changing status away from read_sell clears sell_reason automatically
        assert repo.batch_update_books([b1["id"]], status="unread") == 1
        assert repo.get_by_id(b1["id"])["sell_reason"] is None

        # Batch clearing sell_reason keeps status=read_sell
        assert repo.batch_update_books([b2["id"]], sell_reason=None) == 1
        assert repo.get_by_id(b2["id"])["status"] == "read_sell"
        assert repo.get_by_id(b2["id"])["sell_reason"] is None

        # Unresolved record linked to b2 is NOT corrupted when batch updating status/sell_reason
        unres = repo.record_unresolved(
            isbn="9787544291170",
            raw_isbn="9787544291170",
            book_id=b2["id"],
        )
        assert repo.batch_update_books([b2["id"]], status="read_sell", sell_reason="太旧了或破损") == 1
        assert repo.get_unresolved_by_id(unres["id"])["status"] == "pending"

        # Enrich rejects non-null sell_reason when status != read_sell
        with pytest.raises(InvalidSellReasonError):
            repo.enrich_book(b1["id"], {"status": "unread", "sell_reason": "太旧了或破损"})
    finally:
        repo.close()


def test_list_books_douban_rating_and_sell_reason_filters(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        b69 = repo.create(
            {
                "isbn": "9780000000001",
                "title": "六点九分",
                "douban_rating": 6.9,
                "status": "read_sell",
                "sell_reason": "未读完，质量差",
            }
        )
        b70 = repo.create(
            {
                "isbn": "9780000000002",
                "title": "七点零分",
                "douban_rating": 7.0,
                "status": "read_sell",
                "sell_reason": "太旧了或破损",
            }
        )
        b80 = repo.create(
            {
                "isbn": "9780000000003",
                "title": "八点零分",
                "douban_rating": 8.0,
                "status": "read_sell",
                "sell_reason": None,
            }
        )
        b90 = repo.create(
            {
                "isbn": "9780000000004",
                "title": "九点零分",
                "douban_rating": 9.0,
                "status": "read_keep",
            }
        )
        bnone = repo.create(
            {
                "isbn": "9780000000005",
                "title": "无评分书",
                "douban_rating": None,
                "status": "unread",
            }
        )

        assert {b["id"] for b in repo.list_books(rating_min=8.0)} == {b80["id"], b90["id"]}
        assert {b["id"] for b in repo.list_books(rating_min=7.0, rating_max=8.0)} == {
            b70["id"],
            b80["id"],
        }
        assert {b["id"] for b in repo.list_books(rating_lt=7.0)} == {b69["id"]}
        assert {b["id"] for b in repo.list_books(unrated=True)} == {bnone["id"]}
        assert {b["id"] for b in repo.list_books(unrated=False)} == {
            b69["id"],
            b70["id"],
            b80["id"],
            b90["id"],
        }
        assert {b["id"] for b in repo.list_books(rating_min=0.0, rating_max=7.0)} == {
            b69["id"],
            b70["id"],
        }

        # sell_reason exact filter, __none__, and keyword search
        assert [b["id"] for b in repo.list_books(sell_reason="未读完，质量差")] == [b69["id"]]
        assert [b["id"] for b in repo.list_books(sell_reason=UNASSIGNED_FILTER)] == [b80["id"]]
        assert [b["id"] for b in repo.list_books(q="质量差")] == [b69["id"]]
        assert {b["id"] for b in repo.list_books(status="read_sell", rating_lt=8.0)} == {
            b69["id"],
            b70["id"],
        }
    finally:
        repo.close()


def test_get_statistics_groups_ratings_and_filters(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        # Empty library
        empty = repo.get_statistics()
        assert empty["overview"] == {
            "library_total": 0,
            "total": 0,
            "rated_count": 0,
            "unrated_count": 0,
            "rated_ratio": 0.0,
            "avg_rating": None,
            "median_rating": None,
            "min_rating": None,
            "max_rating": None,
        }
        assert empty["by_owner"] == []
        assert empty["by_shelf"] == []
        assert empty["by_status"] == []
        assert empty["by_rating_coarse"][-1]["key"] == "unrated"
        assert empty["by_rating_coarse"][-1]["count"] == 0
        assert len(empty["by_rating_fine"]) == 10  # 9 rated buckets + unrated

        samples = [
            ("9780000001001", "A", "客厅", "unread", 5.9, ["文学"]),
            ("9780000001002", "A", "客厅", "reading", 6.0, ["文学"]),
            ("9780000001003", "A", "书房", "read_keep", 6.4, ["历史"]),
            ("9780000001004", "A", "书房", "read_sell", 6.5, ["文学"]),
            ("9780000001005", "B", "客厅", "collect", 7.0, ["科学"]),
            ("9780000001006", "B", None, "unread", 8.0, ["科学"]),
            ("9780000001007", "B", "   ", "read_keep", 8.5, ["文学"]),
            ("9780000001008", None, "客厅", "unread", 8.9, ["技术"]),
            ("9780000001009", "   ", "客厅", "read_keep", 9.0, ["技术"]),
            ("9780000001010", "A", "客厅", "read_keep", 9.5, ["文学", "经典"]),
            ("9780000001011", "A", "书房", "unread", None, ["文学"]),
            ("9780000001012", None, None, "unread", None, []),
        ]
        for isbn, owner, shelf, status, rating, tags in samples:
            repo.create(
                {
                    "isbn": isbn,
                    "title": f"Book {isbn}",
                    "owner": owner,
                    "shelf": shelf,
                    "status": status,
                    "douban_rating": rating,
                    "tags": tags,
                }
            )

        full = repo.get_statistics()
        ov = full["overview"]
        assert ov["library_total"] == 12
        assert ov["total"] == 12
        assert ov["rated_count"] == 10
        assert ov["unrated_count"] == 2
        assert ov["rated_ratio"] == round(10 / 12, 4)
        assert ov["avg_rating"] == 7.57
        assert ov["median_rating"] == 7.5
        assert ov["min_rating"] == 5.9
        assert ov["max_rating"] == 9.5

        # Unassigned is placed at the end for both owner and shelf
        owners = full["by_owner"]
        assert [o["key"] for o in owners] == ["A", "B", UNASSIGNED_FILTER]
        assert owners[0]["count"] == 6
        assert owners[0]["rated_count"] == 5
        assert owners[0]["unrated_count"] == 1
        assert owners[0]["avg_rating"] == 6.86
        assert owners[2]["label"] == "未设置主人"
        assert owners[2]["is_unassigned"] is True
        assert owners[2]["count"] == 3

        shelves = full["by_shelf"]
        assert [s["key"] for s in shelves] == ["客厅", "书房", UNASSIGNED_FILTER]
        assert shelves[2]["label"] == "未设置书架"
        assert shelves[2]["count"] == 3

        # Status ordering matches fixed order
        assert [st["key"] for st in full["by_status"]] == [
            "unread",
            "reading",
            "read_keep",
            "read_sell",
            "collect",
        ]

        coarse = {b["key"]: b for b in full["by_rating_coarse"]}
        assert coarse["lt_6"]["count"] == 1
        assert coarse["6_7"]["count"] == 3
        assert coarse["7_8"]["count"] == 1
        assert coarse["8_9"]["count"] == 3
        assert coarse["gte_9"]["count"] == 2
        assert coarse["unrated"]["count"] == 2
        assert coarse["gte_9"]["ratio"] == round(2 / 12, 4)
        assert coarse["gte_9"]["rated_ratio"] == round(2 / 10, 4)
        assert coarse["unrated"]["rated_ratio"] == 0.0

        fine = {b["key"]: b for b in full["by_rating_fine"]}
        assert fine["lt_6"]["count"] == 1
        assert fine["6.0_6.5"]["count"] == 2
        assert fine["6.5_7.0"]["count"] == 1
        assert fine["7.0_7.5"]["count"] == 1
        assert fine["7.5_8.0"]["count"] == 0
        assert fine["8.0_8.5"]["count"] == 1
        assert fine["8.5_9.0"]["count"] == 2
        assert fine["9.0_9.5"]["count"] == 1
        assert fine["gte_9.5"]["count"] == 1
        assert fine["unrated"]["count"] == 2

        # Combined filters: owner=A rating stats
        owner_a = repo.get_statistics(owner="A")
        assert owner_a["overview"]["library_total"] == 12
        assert owner_a["overview"]["total"] == 6
        assert owner_a["overview"]["rated_count"] == 5
        assert owner_a["overview"]["unrated_count"] == 1
        assert owner_a["overview"]["avg_rating"] == 6.86
        assert owner_a["overview"]["median_rating"] == 6.4

        # Filter by unassigned owner
        unassigned_owner = repo.get_statistics(owner=UNASSIGNED_FILTER)
        assert unassigned_owner["overview"]["total"] == 3

        # Filter by shelf + status
        combo = repo.get_statistics(shelf="客厅", status="unread")
        assert combo["overview"]["total"] == 2

        # Filter by tag
        by_tag = repo.get_statistics(tag="经典")
        assert by_tag["overview"]["total"] == 1
        assert by_tag["overview"]["avg_rating"] == 9.5

        # Filter unrated=False
        rated_only = repo.get_statistics(unrated=False)
        assert rated_only["overview"]["total"] == 10
        assert rated_only["overview"]["unrated_count"] == 0

        # Filter rating_min=8.0
        high_rating = repo.get_statistics(rating_min=8.0)
        assert high_rating["overview"]["total"] == 5
        assert high_rating["overview"]["unrated_count"] == 0
    finally:
        repo.close()


def test_get_statistics_snapshot_returns_facets_in_single_call(tmp_path):
    repo = BookRepository(tmp_path / "library.db")
    try:
        repo.create(
            {
                "isbn": "9780000002001",
                "title": "Snapshot Book",
                "owner": "爸爸",
                "shelf": "书房",
                "status": "read_sell",
                "sell_reason": "重复购买",
                "douban_rating": 8.6,
                "tags": ["经典"],
            }
        )
        snap = repo.get_statistics_snapshot(owner="爸爸")
        assert snap["overview"]["library_total"] == 1
        assert snap["overview"]["total"] == 1
        assert snap["owners"] == ["爸爸"]
        assert snap["shelves"] == ["书房"]
        assert "重复购买" in snap["sell_reasons"]
        assert snap["tags"] == [{"name": "经典", "count": 1}]
    finally:
        repo.close()
