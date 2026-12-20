from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Protocol

from .models import normalize_tags


class _CoverRemover(Protocol):
    def remove(self, cover_file: str | None) -> None: ...


_UNSET: Any = object()


class DuplicateIsbnError(Exception):
    """Raised when SQLite UNIQUE(isbn) constraint rejects a duplicate insert."""

    def __init__(self, isbn: str, existing_book: dict[str, Any] | None = None) -> None:
        super().__init__(f"ISBN {isbn} already exists")
        self.isbn = isbn
        self.existing_book = existing_book


_MUTABLE_COLUMNS = frozenset(
    {
        "title",
        "subtitle",
        "author",
        "translator",
        "publisher",
        "pub_date",
        "pages",
        "price",
        "description",
        "douban_rating",
        "douban_url",
        "status",
        "shelf",
        "note",
        "tags",
    }
)


_ENRICH_COLUMNS = frozenset(
    {
        "title",
        "subtitle",
        "author",
        "translator",
        "publisher",
        "pub_date",
        "pages",
        "price",
        "description",
        "douban_rating",
        "douban_url",
        "cover_url",
        "source",
        "status",
        "shelf",
        "tags",
    }
)

_UNRESOLVED_MUTABLE_COLUMNS = frozenset(
    {
        "title",
        "shelf",
        "note",
        "status",
        "book_id",
        "provider_errors",
        "attempts",
        "last_tried_at",
    }
)

_UNRESOLVED_SELECT_SQL = (
    "SELECT u.*, b.title AS book_title, b.source AS book_source "
    "FROM unresolved_isbns u "
    "LEFT JOIN books b ON u.book_id = b.id"
)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    raw_tags = data.get("tags")
    if isinstance(raw_tags, str):
        try:
            parsed = json.loads(raw_tags)
            data["tags"] = parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            data["tags"] = []
    elif raw_tags is None:
        data["tags"] = []
    return data


def _unresolved_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    raw_errors = data.get("provider_errors")
    if isinstance(raw_errors, str):
        try:
            parsed = json.loads(raw_errors)
            data["provider_errors"] = (
                [str(item) for item in parsed] if isinstance(parsed, list) else []
            )
        except json.JSONDecodeError:
            data["provider_errors"] = []
    elif raw_errors is None:
        data["provider_errors"] = []
    data.setdefault("book_title", None)
    data.setdefault("book_source", None)
    return data


def _dump_tags(raw_tags: Any) -> str:
    if isinstance(raw_tags, list):
        return json.dumps(normalize_tags(raw_tags), ensure_ascii=False)
    return "[]"


def _dump_errors(raw_errors: Any) -> str:
    if isinstance(raw_errors, list):
        return json.dumps([str(item) for item in raw_errors], ensure_ascii=False)
    return "[]"


class BookRepository:
    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self.init_schema()

    def init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS books (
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
                CREATE INDEX IF NOT EXISTS idx_books_added_at ON books (added_at DESC);
                CREATE INDEX IF NOT EXISTS idx_books_status ON books (status);

                CREATE TABLE IF NOT EXISTS unresolved_isbns (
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
                CREATE INDEX IF NOT EXISTS idx_unresolved_status_updated
                    ON unresolved_isbns (status, updated_at DESC);
                """
            )
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(books)").fetchall()
            }
            if "tags" not in cols:
                self._conn.execute(
                    "ALTER TABLE books ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'"
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def list_books(
        self,
        q: str | None = None,
        status: str | None = None,
        shelf: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if q and q.strip():
            like = f"%{q.strip()}%"
            clauses.append(
                "(title LIKE ? OR author LIKE ? OR publisher LIKE ? OR isbn LIKE ? "
                "OR shelf LIKE ? OR note LIKE ? OR tags LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like])

        if status and status.strip():
            clauses.append("status = ?")
            params.append(status.strip())

        if shelf and shelf.strip():
            clauses.append("shelf = ?")
            params.append(shelf.strip())

        if tag and tag.strip():
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(books.tags) WHERE json_each.value = ?)"
            )
            params.append(tag.strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM books {where_sql} ORDER BY added_at DESC, id DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_row_to_dict(row) for row in rows]

    def get_by_id(self, book_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def find_by_isbn(self, isbn: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM books WHERE isbn = ?",
                (isbn,),
            ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        now = _now_ms()
        record = {
            "isbn": data["isbn"],
            "title": data["title"],
            "subtitle": data.get("subtitle"),
            "author": data.get("author"),
            "translator": data.get("translator"),
            "publisher": data.get("publisher"),
            "pub_date": data.get("pub_date"),
            "pages": data.get("pages"),
            "price": data.get("price"),
            "description": data.get("description"),
            "douban_rating": data.get("douban_rating"),
            "douban_url": data.get("douban_url"),
            "cover_url": data.get("cover_url"),
            "cover_file": data.get("cover_file"),
            "status": data.get("status") or "unread",
            "shelf": data.get("shelf"),
            "note": data.get("note"),
            "tags": _dump_tags(data.get("tags")),
            "source": data.get("source") or "manual",
            "added_at": data.get("added_at") or now,
            "updated_at": data.get("updated_at") or now,
        }
        columns = list(record.keys())
        placeholders = ", ".join("?" for _ in columns)
        col_sql = ", ".join(columns)
        values = [record[col] for col in columns]

        with self._lock:
            try:
                cur = self._conn.execute(
                    f"INSERT INTO books ({col_sql}) VALUES ({placeholders})",
                    values,
                )
                self._conn.commit()
                new_id = cur.lastrowid
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                msg = str(exc)
                if "UNIQUE constraint failed" in msg and "books.isbn" in msg:
                    existing_row = self._conn.execute(
                        "SELECT * FROM books WHERE isbn = ?",
                        (record["isbn"],),
                    ).fetchone()
                    raise DuplicateIsbnError(
                        record["isbn"],
                        _row_to_dict(existing_row) if existing_row is not None else None,
                    ) from exc
                raise

            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (new_id,),
            ).fetchone()
        return _row_to_dict(row)

    def update(self, book_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        updates = {k: v for k, v in patch.items() if k in _MUTABLE_COLUMNS}
        if "tags" in updates:
            updates["tags"] = _dump_tags(updates["tags"])
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if existing is None:
                return None

            if updates:
                now = _now_ms()
                updates["updated_at"] = now
                set_sql = ", ".join(f"{col} = ?" for col in updates)
                params = list(updates.values()) + [book_id]
                try:
                    self._conn.execute(
                        f"UPDATE books SET {set_sql} WHERE id = ?",
                        params,
                    )
                    new_title = updates.get("title")
                    if isinstance(new_title, str) and new_title.strip():
                        self._conn.execute(
                            "UPDATE unresolved_isbns SET title = ?, updated_at = ? WHERE book_id = ?",
                            (new_title.strip(), now, book_id),
                        )
                    self._conn.commit()
                except BaseException:
                    self._conn.rollback()
                    raise

            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def _build_enrich_updates(
        self,
        existing_dict: dict[str, Any],
        metadata: dict[str, Any],
        cover_file: str | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        for key, value in metadata.items():
            if key not in _ENRICH_COLUMNS:
                continue
            if key == "tags":
                new_tags = value if isinstance(value, list) else []
                merged_tags = normalize_tags(list(existing_dict.get("tags") or []) + new_tags)
                updates["tags"] = _dump_tags(merged_tags)
            elif key == "source":
                cleaned_source = (str(value).strip() if value is not None else "") or "manual"
                updates["source"] = cleaned_source
            elif key == "shelf":
                # Explicitly provided shelf (including None when user clears it) updates the column.
                updates["shelf"] = value
            elif value is not None:
                updates[key] = value
        if cover_file is not None:
            updates["cover_file"] = cover_file
        return updates

    def enrich_book(
        self,
        book_id: int,
        metadata: dict[str, Any],
        cover_file: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if existing is None:
                return None

            existing_dict = _row_to_dict(existing)
            updates = self._build_enrich_updates(existing_dict, metadata, cover_file=cover_file)

            if updates:
                now = _now_ms()
                updates["updated_at"] = now
                set_sql = ", ".join(f"{col} = ?" for col in updates)
                params = list(updates.values()) + [book_id]
                try:
                    self._conn.execute(
                        f"UPDATE books SET {set_sql} WHERE id = ?",
                        params,
                    )
                    new_title = updates.get("title")
                    if (
                        isinstance(new_title, str)
                        and new_title.strip()
                        and new_title.strip() != existing_dict.get("title")
                    ):
                        self._conn.execute(
                            "UPDATE unresolved_isbns SET title = ?, updated_at = ? WHERE book_id = ?",
                            (new_title.strip(), now, book_id),
                        )
                    self._conn.commit()
                except BaseException:
                    self._conn.rollback()
                    raise

            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def replace_cover_file(
        self,
        book_id: int,
        cover_file: str | None,
    ) -> tuple[dict[str, Any], str | None] | None:
        with self._lock:
            existing = self._conn.execute(
                "SELECT cover_file FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if existing is None:
                return None
            previous_cover: str | None = existing["cover_file"]
            try:
                self._conn.execute(
                    "UPDATE books SET cover_file = ?, updated_at = ? WHERE id = ?",
                    (cover_file, _now_ms(), book_id),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _row_to_dict(row), previous_cover

    def set_cover_file(self, book_id: int, cover_file: str | None) -> dict[str, Any] | None:
        replaced = self.replace_cover_file(book_id, cover_file)
        return replaced[0] if replaced is not None else None

    def delete(self, book_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if row is None:
                return None
            try:
                self._conn.execute(
                    "UPDATE unresolved_isbns SET book_id = NULL, updated_at = ? WHERE book_id = ?",
                    (_now_ms(), book_id),
                )
                self._conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return _row_to_dict(row)

    def list_shelves(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT shelf FROM books WHERE shelf IS NOT NULL AND shelf != '' ORDER BY shelf ASC"
            ).fetchall()
        return [row["shelf"] for row in rows]

    def list_tags(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT value AS name, COUNT(*) AS count
                FROM books, json_each(books.tags)
                GROUP BY value
                ORDER BY count DESC, value ASC
                """
            ).fetchall()
        return [{"name": row["name"], "count": row["count"]} for row in rows]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM books").fetchone()
            status_rows = self._conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM books GROUP BY status"
            ).fetchall()
        by_status = {row["status"]: row["cnt"] for row in status_rows}
        return {"total": total_row["cnt"], "by_status": by_status}

    def record_unresolved(
        self,
        *,
        isbn: str,
        raw_isbn: str | None = None,
        isbn10: str | None = None,
        title: str | None = None,
        shelf: str | None = None,
        note: str | None = None,
        provider_errors: list[str] | None = None,
        book_id: int | None = None,
    ) -> dict[str, Any]:
        now = _now_ms()
        cleaned_raw = (raw_isbn or isbn).strip() or isbn
        errors_json = _dump_errors(provider_errors) if provider_errors is not None else "[]"
        with self._lock:
            try:
                existing = self._conn.execute(
                    "SELECT * FROM unresolved_isbns WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                if existing is None:
                    self._conn.execute(
                        """
                        INSERT INTO unresolved_isbns (
                            isbn, raw_isbn, isbn10, title, shelf, note,
                            provider_errors, attempts, book_id, status,
                            created_at, updated_at, last_tried_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 'pending', ?, ?, ?)
                        """,
                        (
                            isbn,
                            cleaned_raw,
                            isbn10,
                            title,
                            shelf,
                            note,
                            errors_json,
                            book_id,
                            now,
                            now,
                            now,
                        ),
                    )
                else:
                    updates: dict[str, Any] = {
                        "status": "pending",
                        "attempts": int(existing["attempts"] or 0) + 1,
                        "last_tried_at": now,
                        "updated_at": now,
                    }
                    if provider_errors is not None:
                        updates["provider_errors"] = errors_json
                    if isbn10 is not None and not existing["isbn10"]:
                        updates["isbn10"] = isbn10
                    if title is not None:
                        updates["title"] = title
                    if shelf is not None:
                        updates["shelf"] = shelf
                    if note is not None:
                        updates["note"] = note
                    if book_id is not None:
                        updates["book_id"] = book_id
                    if raw_isbn and raw_isbn.strip() and existing["raw_isbn"] == isbn:
                        updates["raw_isbn"] = raw_isbn.strip()
                    set_sql = ", ".join(f"{col} = ?" for col in updates)
                    params = list(updates.values()) + [existing["id"]]
                    self._conn.execute(
                        f"UPDATE unresolved_isbns SET {set_sql} WHERE id = ?",
                        params,
                    )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.isbn = ?",
                (isbn,),
            ).fetchone()
        return _unresolved_row_to_dict(row)

    def list_unresolved(
        self,
        status: str | None = "pending",
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if status in {"pending", "resolved"}:
            clauses.append("u.status = ?")
            params.append(status)

        if q and q.strip():
            like = f"%{q.strip()}%"
            clauses.append(
                "(u.isbn LIKE ? OR u.raw_isbn LIKE ? OR u.isbn10 LIKE ? "
                "OR u.title LIKE ? OR u.shelf LIKE ? OR u.note LIKE ? OR b.title LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"{_UNRESOLVED_SELECT_SQL} {where_sql} ORDER BY u.updated_at DESC, u.id DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_unresolved_row_to_dict(row) for row in rows]

    def get_unresolved_by_id(self, item_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                (item_id,),
            ).fetchone()
        return _unresolved_row_to_dict(row) if row is not None else None

    def find_unresolved_by_isbn(self, isbn: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.isbn = ?",
                (isbn,),
            ).fetchone()
        return _unresolved_row_to_dict(row) if row is not None else None

    def record_unresolved_with_book(
        self,
        *,
        isbn: str,
        raw_isbn: str | None = None,
        isbn10: str | None = None,
        title: str | None = None,
        shelf: str | None = None,
        note: str | None = None,
        status: str = "unread",
        provider_errors: list[str] | None = None,
        add_to_library: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        now = _now_ms()
        cleaned_raw = (raw_isbn or isbn).strip() or isbn
        errors_json = _dump_errors(provider_errors) if provider_errors is not None else "[]"
        with self._lock:
            try:
                book_row = self._conn.execute(
                    "SELECT * FROM books WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                book_id: int | None = book_row["id"] if book_row is not None else None
                is_authoritative = (
                    book_row is not None and (book_row["source"] or "manual") != "manual"
                )

                if add_to_library:
                    if book_row is None:
                        cur = self._conn.execute(
                            """
                            INSERT INTO books (
                                isbn, title, status, shelf, note, tags, source, added_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, '[]', 'manual', ?, ?)
                            """,
                            (isbn, title, status, shelf, note, now, now),
                        )
                        book_id = cur.lastrowid
                    elif not is_authoritative and title and title != book_row["title"]:
                        self._conn.execute(
                            "UPDATE books SET title = ?, updated_at = ? WHERE id = ?",
                            (title, now, book_id),
                        )

                target_status = "resolved" if is_authoritative else "pending"
                effective_title = book_row["title"] if is_authoritative else title

                existing = self._conn.execute(
                    "SELECT * FROM unresolved_isbns WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                if existing is None:
                    self._conn.execute(
                        """
                        INSERT INTO unresolved_isbns (
                            isbn, raw_isbn, isbn10, title, shelf, note,
                            provider_errors, attempts, book_id, status,
                            created_at, updated_at, last_tried_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                        """,
                        (
                            isbn,
                            cleaned_raw,
                            isbn10,
                            effective_title,
                            shelf,
                            note,
                            errors_json,
                            book_id,
                            target_status,
                            now,
                            now,
                            now,
                        ),
                    )
                else:
                    updates: dict[str, Any] = {
                        "status": target_status,
                        "updated_at": now,
                    }
                    if not is_authoritative:
                        updates["attempts"] = int(existing["attempts"] or 0) + 1
                        updates["last_tried_at"] = now
                        if provider_errors is not None:
                            updates["provider_errors"] = errors_json
                        if shelf is not None:
                            updates["shelf"] = shelf
                        if note is not None:
                            updates["note"] = note
                    if isbn10 is not None and not existing["isbn10"]:
                        updates["isbn10"] = isbn10
                    if effective_title is not None:
                        updates["title"] = effective_title
                    if book_id is not None:
                        updates["book_id"] = book_id
                    if raw_isbn and raw_isbn.strip() and existing["raw_isbn"] == isbn:
                        updates["raw_isbn"] = raw_isbn.strip()
                    set_sql = ", ".join(f"{col} = ?" for col in updates)
                    params = list(updates.values()) + [existing["id"]]
                    self._conn.execute(
                        f"UPDATE unresolved_isbns SET {set_sql} WHERE id = ?",
                        params,
                    )

                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

            item_row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.isbn = ?",
                (isbn,),
            ).fetchone()
            final_book_row = (
                self._conn.execute(
                    "SELECT * FROM books WHERE id = ?",
                    (book_id,),
                ).fetchone()
                if book_id is not None
                else None
            )
        return (
            _unresolved_row_to_dict(item_row),
            _row_to_dict(final_book_row) if final_book_row is not None else None,
        )

    def enrich_unresolved_and_book(
        self,
        item_id: int,
        data: dict[str, Any],
        default_status: str = "unread",
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        now = _now_ms()
        with self._lock:
            try:
                item = self._conn.execute(
                    "SELECT * FROM unresolved_isbns WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if item is None:
                    return None

                isbn = item["isbn"]
                existing_book = self._conn.execute(
                    "SELECT * FROM books WHERE isbn = ?",
                    (isbn,),
                ).fetchone()

                if existing_book is not None:
                    book_id = existing_book["id"]
                    existing_dict = _row_to_dict(existing_book)
                    updates = self._build_enrich_updates(existing_dict, data)
                    if updates:
                        updates["updated_at"] = now
                        set_sql = ", ".join(f"{col} = ?" for col in updates)
                        params = list(updates.values()) + [book_id]
                        self._conn.execute(
                            f"UPDATE books SET {set_sql} WHERE id = ?",
                            params,
                        )
                    final_title = updates.get("title") or existing_dict.get("title")
                else:
                    raw_source = data.get("source")
                    cleaned_source = (str(raw_source).strip() if raw_source is not None else "") or "manual"
                    status_val = data.get("status") or default_status
                    shelf_val = data["shelf"] if "shelf" in data else item["shelf"]
                    tags_json = _dump_tags(data.get("tags"))
                    cur = self._conn.execute(
                        """
                        INSERT INTO books (
                            isbn, title, subtitle, author, translator, publisher,
                            pub_date, pages, price, description, douban_rating,
                            douban_url, cover_url, cover_file, status, shelf,
                            note, tags, source, added_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            isbn,
                            data["title"],
                            data.get("subtitle"),
                            data.get("author"),
                            data.get("translator"),
                            data.get("publisher"),
                            data.get("pub_date"),
                            data.get("pages"),
                            data.get("price"),
                            data.get("description"),
                            data.get("douban_rating"),
                            data.get("douban_url"),
                            data.get("cover_url"),
                            status_val,
                            shelf_val,
                            item["note"],
                            tags_json,
                            cleaned_source,
                            now,
                            now,
                        ),
                    )
                    book_id = cur.lastrowid
                    final_title = data["title"]

                self._conn.execute(
                    """
                    UPDATE unresolved_isbns
                    SET status = 'resolved',
                        book_id = ?,
                        title = COALESCE(?, title),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (book_id, final_title, now, item_id),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

            item_row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                (item_id,),
            ).fetchone()
            book_row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _unresolved_row_to_dict(item_row), _row_to_dict(book_row)

    def attach_manual_book_to_unresolved(
        self,
        item_id: int,
        *,
        title: str,
        shelf: Any = _UNSET,
        note: Any = _UNSET,
        status: str = "unread",
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        now = _now_ms()
        with self._lock:
            try:
                item = self._conn.execute(
                    "SELECT * FROM unresolved_isbns WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if item is None:
                    return None

                isbn = item["isbn"]
                book_row = self._conn.execute(
                    "SELECT * FROM books WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                is_authoritative = (
                    book_row is not None and (book_row["source"] or "manual") != "manual"
                )

                if book_row is None:
                    book_shelf = item["shelf"] if shelf is _UNSET else shelf
                    book_note = item["note"] if note is _UNSET else note
                    cur = self._conn.execute(
                        """
                        INSERT INTO books (
                            isbn, title, status, shelf, note, tags, source, added_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, '[]', 'manual', ?, ?)
                        """,
                        (isbn, title, status, book_shelf, book_note, now, now),
                    )
                    book_id = cur.lastrowid
                    effective_title = title
                elif not is_authoritative:
                    book_id = book_row["id"]
                    if title != book_row["title"]:
                        self._conn.execute(
                            "UPDATE books SET title = ?, updated_at = ? WHERE id = ?",
                            (title, now, book_id),
                        )
                    effective_title = title
                else:
                    book_id = book_row["id"]
                    effective_title = book_row["title"]

                unres_updates: dict[str, Any] = {
                    "book_id": book_id,
                    "title": effective_title,
                    "updated_at": now,
                }
                if is_authoritative:
                    unres_updates["status"] = "resolved"
                else:
                    if shelf is not _UNSET:
                        unres_updates["shelf"] = shelf
                    if note is not _UNSET:
                        unres_updates["note"] = note

                set_sql = ", ".join(f"{col} = ?" for col in unres_updates)
                params = list(unres_updates.values()) + [item_id]
                self._conn.execute(
                    f"UPDATE unresolved_isbns SET {set_sql} WHERE id = ?",
                    params,
                )

                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

            item_row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                (item_id,),
            ).fetchone()
            final_book_row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _unresolved_row_to_dict(item_row), _row_to_dict(final_book_row)

    def remove_cover_if_unreferenced(
        self,
        cover_store: _CoverRemover,
        cover_file: str | None,
    ) -> bool:
        if not cover_file:
            return False
        with self._lock:
            ref = self._conn.execute(
                "SELECT 1 FROM books WHERE cover_file = ? LIMIT 1",
                (cover_file,),
            ).fetchone()
            if ref is not None:
                return False
            cover_store.remove(cover_file)
            return True

    def bump_unresolved_attempt(
        self,
        item_id: int,
        last_tried_at: int,
        provider_errors: list[str],
    ) -> dict[str, Any] | None:
        now = _now_ms()
        errors_json = _dump_errors(provider_errors)
        with self._lock:
            try:
                cur = self._conn.execute(
                    """
                    UPDATE unresolved_isbns
                    SET attempts = COALESCE(attempts, 0) + 1,
                        last_tried_at = ?,
                        provider_errors = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (last_tried_at, errors_json, now, item_id),
                )
                if cur.rowcount == 0:
                    self._conn.rollback()
                    return None
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                (item_id,),
            ).fetchone()
        return _unresolved_row_to_dict(row) if row is not None else None

    def link_unresolved_book_by_isbn(
        self,
        isbn: str,
        book_id: int,
    ) -> dict[str, Any] | None:
        now = _now_ms()
        with self._lock:
            try:
                book_exists = self._conn.execute(
                    "SELECT 1 FROM books WHERE id = ?",
                    (book_id,),
                ).fetchone()
                if book_exists is None:
                    return None
                cur = self._conn.execute(
                    """
                    UPDATE unresolved_isbns
                    SET book_id = ?,
                        updated_at = ?
                    WHERE isbn = ?
                    """,
                    (book_id, now, isbn),
                )
                if cur.rowcount == 0:
                    self._conn.rollback()
                    return None
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.isbn = ?",
                (isbn,),
            ).fetchone()
        return _unresolved_row_to_dict(row) if row is not None else None

    def update_unresolved(
        self,
        item_id: int,
        patch: dict[str, Any],
    ) -> dict[str, Any] | None:
        updates = {k: v for k, v in patch.items() if k in _UNRESOLVED_MUTABLE_COLUMNS}
        if "provider_errors" in updates:
            updates["provider_errors"] = _dump_errors(updates["provider_errors"])

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM unresolved_isbns WHERE id = ?",
                (item_id,),
            ).fetchone()
            if existing is None:
                return None

            if updates:
                now = _now_ms()
                updates["updated_at"] = now
                set_sql = ", ".join(f"{col} = ?" for col in updates)
                params = list(updates.values()) + [item_id]
                try:
                    self._conn.execute(
                        f"UPDATE unresolved_isbns SET {set_sql} WHERE id = ?",
                        params,
                    )
                    new_title = updates.get("title")
                    linked_book_id = updates.get("book_id", existing["book_id"])
                    if (
                        isinstance(new_title, str)
                        and new_title.strip()
                        and linked_book_id is not None
                    ):
                        self._conn.execute(
                            "UPDATE books SET title = ?, updated_at = ? WHERE id = ?",
                            (new_title.strip(), now, linked_book_id),
                        )
                    self._conn.commit()
                except BaseException:
                    self._conn.rollback()
                    raise

            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                (item_id,),
            ).fetchone()
        return _unresolved_row_to_dict(row) if row is not None else None

    def mark_unresolved_resolved_by_isbn(
        self,
        isbn: str,
        book_id: int | None = None,
    ) -> dict[str, Any] | None:
        now = _now_ms()
        with self._lock:
            try:
                existing = self._conn.execute(
                    "SELECT * FROM unresolved_isbns WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                if existing is None:
                    return None
                safe_book_id: int | None = None
                if book_id is not None:
                    book_exists = self._conn.execute(
                        "SELECT 1 FROM books WHERE id = ?",
                        (book_id,),
                    ).fetchone()
                    if book_exists is None:
                        return None
                    safe_book_id = book_id
                self._conn.execute(
                    """
                    UPDATE unresolved_isbns
                    SET status = 'resolved',
                        book_id = COALESCE(?, book_id),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (safe_book_id, now, existing["id"]),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                (existing["id"],),
            ).fetchone()
        return _unresolved_row_to_dict(row) if row is not None else None

    def delete_unresolved(self, item_id: int) -> dict[str, Any] | None:
        with self._lock:
            try:
                row = self._conn.execute(
                    f"{_UNRESOLVED_SELECT_SQL} WHERE u.id = ?",
                    (item_id,),
                ).fetchone()
                if row is None:
                    return None
                self._conn.execute("DELETE FROM unresolved_isbns WHERE id = ?", (item_id,))
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return _unresolved_row_to_dict(row)

    def unresolved_stats(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM unresolved_isbns GROUP BY status"
            ).fetchall()
        counts = {row["status"]: int(row["cnt"]) for row in rows}
        pending = counts.get("pending", 0)
        resolved = counts.get("resolved", 0)
        return {"pending": pending, "resolved": resolved, "total": pending + resolved}
