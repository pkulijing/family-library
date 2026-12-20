from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .models import normalize_tags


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


def _dump_tags(raw_tags: Any) -> str:
    if isinstance(raw_tags, list):
        return json.dumps(normalize_tags(raw_tags), ensure_ascii=False)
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
                updates["updated_at"] = _now_ms()
                set_sql = ", ".join(f"{col} = ?" for col in updates)
                params = list(updates.values()) + [book_id]
                self._conn.execute(
                    f"UPDATE books SET {set_sql} WHERE id = ?",
                    params,
                )
                self._conn.commit()

            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def set_cover_file(self, book_id: int, cover_file: str | None) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE books SET cover_file = ?, updated_at = ? WHERE id = ?",
                (cover_file, _now_ms(), book_id),
            )
            if cur.rowcount == 0:
                self._conn.rollback()
                return None
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def delete(self, book_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
            self._conn.commit()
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
