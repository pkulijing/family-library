from __future__ import annotations

import json
import sqlite3
import statistics
import threading
import time
from pathlib import Path
from typing import Any, Protocol

from .models import (
    DEFAULT_SELL_REASONS,
    RESERVED_OPTION_NAMES,
    UNASSIGNED_FILTER,
    normalize_tags,
)


class _CoverRemover(Protocol):
    def remove(self, cover_file: str | None) -> None: ...


_UNSET: Any = object()
_OPTION_CATEGORIES = frozenset({"shelf", "owner", "sell_reason"})
_UNRESOLVED_OPTION_CATEGORIES = frozenset({"shelf", "owner"})
_STATUS_ORDER: tuple[str, ...] = ("unread", "reading", "read_keep", "read_sell", "collect")
_STATUS_LABELS: dict[str, str] = {
    "unread": "买未读",
    "reading": "在读",
    "read_keep": "读过收藏",
    "read_sell": "待出售",
    "collect": "收藏不读",
}
_COARSE_RATING_BUCKETS: tuple[tuple[str, str, float | None, float | None, float | None], ...] = (
    ("lt_6", "6.0 以下", None, 5.9, 6.0),
    ("6_7", "6.0–6.9", 6.0, 6.9, 7.0),
    ("7_8", "7.0–7.9", 7.0, 7.9, 8.0),
    ("8_9", "8.0–8.9", 8.0, 8.9, 9.0),
    ("gte_9", "9.0+", 9.0, None, None),
)
_FINE_RATING_BUCKETS: tuple[tuple[str, str, float | None, float | None, float | None], ...] = (
    ("lt_6", "<6.0", None, 5.9, 6.0),
    ("6.0_6.5", "6.0–6.4", 6.0, 6.4, 6.5),
    ("6.5_7.0", "6.5–6.9", 6.5, 6.9, 7.0),
    ("7.0_7.5", "7.0–7.4", 7.0, 7.4, 7.5),
    ("7.5_8.0", "7.5–7.9", 7.5, 7.9, 8.0),
    ("8.0_8.5", "8.0–8.4", 8.0, 8.4, 8.5),
    ("8.5_9.0", "8.5–8.9", 8.5, 8.9, 9.0),
    ("9.0_9.5", "9.0–9.4", 9.0, 9.4, 9.5),
    ("gte_9.5", "9.5+", 9.5, None, None),
)


class InvalidSellReasonError(ValueError):
    """Raised when a non-empty sell_reason is set on a book not marked read_sell."""


class DuplicateIsbnError(Exception):
    """Raised when SQLite UNIQUE(isbn) constraint rejects a duplicate insert."""

    def __init__(self, isbn: str, existing_book: dict[str, Any] | None = None) -> None:
        super().__init__(f"ISBN {isbn} already exists")
        self.isbn = isbn
        self.existing_book = existing_book


class DuplicateOptionError(Exception):
    """Raised when SQLite UNIQUE(category, name) constraint rejects a duplicate option."""

    def __init__(self, category: str, name: str) -> None:
        super().__init__(f"Option ({category}, {name}) already exists")
        self.category = category
        self.name = name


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
        "sell_reason",
        "shelf",
        "owner",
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
        "sell_reason",
        "shelf",
        "owner",
        "tags",
    }
)

_UNRESOLVED_MUTABLE_COLUMNS = frozenset(
    {
        "title",
        "shelf",
        "owner",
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
                    sell_reason TEXT,
                    shelf TEXT,
                    owner TEXT,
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
                    owner TEXT,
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

                CREATE TABLE IF NOT EXISTS library_options (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL CHECK(category IN ('shelf', 'owner', 'sell_reason')),
                    name TEXT NOT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(category, name)
                );
                CREATE INDEX IF NOT EXISTS idx_library_options_category
                    ON library_options (category, sort_order ASC, id ASC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_library_options_single_default
                    ON library_options (category) WHERE is_default = 1;

                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            try:
                cols = {
                    row["name"]
                    for row in self._conn.execute("PRAGMA table_info(books)").fetchall()
                }
                if "tags" not in cols:
                    self._conn.execute(
                        "ALTER TABLE books ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'"
                    )
                if "owner" not in cols:
                    self._conn.execute("ALTER TABLE books ADD COLUMN owner TEXT")
                if "sell_reason" not in cols:
                    self._conn.execute("ALTER TABLE books ADD COLUMN sell_reason TEXT")

                unresolved_cols = {
                    row["name"]
                    for row in self._conn.execute("PRAGMA table_info(unresolved_isbns)").fetchall()
                }
                if "owner" not in unresolved_cols:
                    self._conn.execute("ALTER TABLE unresolved_isbns ADD COLUMN owner TEXT")

                opts_row = self._conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'library_options'"
                ).fetchone()
                opts_ddl = (opts_row["sql"] or "") if opts_row is not None else ""
                if opts_ddl and "'sell_reason'" not in opts_ddl:
                    self._conn.execute("DROP TABLE IF EXISTS library_options__new")
                    self._conn.execute(
                        """
                        CREATE TABLE library_options__new (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            category TEXT NOT NULL CHECK(category IN ('shelf', 'owner', 'sell_reason')),
                            name TEXT NOT NULL,
                            is_default INTEGER NOT NULL DEFAULT 0,
                            sort_order INTEGER NOT NULL DEFAULT 0,
                            created_at INTEGER NOT NULL,
                            updated_at INTEGER NOT NULL,
                            UNIQUE(category, name)
                        )
                        """
                    )
                    self._conn.execute(
                        """
                        INSERT INTO library_options__new (
                            id, category, name, is_default, sort_order, created_at, updated_at
                        )
                        SELECT id, category, name, is_default, sort_order, created_at, updated_at
                        FROM library_options
                        """
                    )
                    self._conn.execute("DROP TABLE library_options")
                    self._conn.execute(
                        "ALTER TABLE library_options__new RENAME TO library_options"
                    )
                    self._conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_library_options_category "
                        "ON library_options (category, sort_order ASC, id ASC)"
                    )
                    self._conn.execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_library_options_single_default "
                        "ON library_options (category) WHERE is_default = 1"
                    )

                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_books_shelf ON books (shelf)"
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_books_owner ON books (owner)"
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_books_sell_reason ON books (sell_reason)"
                )
                if "douban_rating" in cols:
                    self._conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_books_douban_rating ON books (douban_rating)"
                    )

                seeded_row = self._conn.execute(
                    "SELECT value FROM app_meta WHERE key = 'options_seeded_v1'"
                ).fetchone()
                if seeded_row is None:
                    now = _now_ms()
                    for category in ("shelf", "owner"):
                        values: set[str] = set()
                        for table in ("books", "unresolved_isbns"):
                            self._conn.execute(
                                f"UPDATE {table} SET {category} = TRIM({category}) "
                                f"WHERE {category} IS NOT NULL AND TRIM({category}) != '' "
                                f"AND {category} != TRIM({category})"
                            )
                            rows = self._conn.execute(
                                f"SELECT DISTINCT {category} AS val FROM {table} "
                                f"WHERE {category} IS NOT NULL AND TRIM({category}) != ''"
                            ).fetchall()
                            for row in rows:
                                val = row["val"]
                                if val and val not in RESERVED_OPTION_NAMES:
                                    values.add(val)
                        for idx, name in enumerate(sorted(values)):
                            self._conn.execute(
                                """
                                INSERT OR IGNORE INTO library_options (
                                    category, name, is_default, sort_order, created_at, updated_at
                                ) VALUES (?, ?, 0, ?, ?, ?)
                                """,
                                (category, name, idx, now, now),
                            )
                    self._conn.execute(
                        "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('options_seeded_v1', '1')"
                    )

                sell_seeded_row = self._conn.execute(
                    "SELECT value FROM app_meta WHERE key = 'sell_reasons_seeded_v1'"
                ).fetchone()
                if sell_seeded_row is None:
                    now = _now_ms()
                    self._conn.execute(
                        "UPDATE books SET sell_reason = NULL "
                        "WHERE sell_reason IS NOT NULL AND TRIM(sell_reason) = ''"
                    )
                    self._conn.execute(
                        "UPDATE books SET sell_reason = TRIM(sell_reason) "
                        "WHERE sell_reason IS NOT NULL AND TRIM(sell_reason) != '' "
                        "AND sell_reason != TRIM(sell_reason)"
                    )
                    reason_values: list[str] = list(DEFAULT_SELL_REASONS)
                    seen_reasons: set[str] = set(reason_values)
                    existing_reason_rows = self._conn.execute(
                        "SELECT DISTINCT sell_reason AS val FROM books "
                        "WHERE sell_reason IS NOT NULL AND TRIM(sell_reason) != ''"
                    ).fetchall()
                    extra_reasons: list[str] = []
                    for row in existing_reason_rows:
                        val = row["val"]
                        if val and val not in RESERVED_OPTION_NAMES and val not in seen_reasons:
                            seen_reasons.add(val)
                            extra_reasons.append(val)
                    reason_values.extend(sorted(extra_reasons))
                    for idx, name in enumerate(reason_values):
                        self._conn.execute(
                            """
                            INSERT OR IGNORE INTO library_options (
                                category, name, is_default, sort_order, created_at, updated_at
                            ) VALUES ('sell_reason', ?, 0, ?, ?, ?)
                            """,
                            (name, idx, now, now),
                        )
                    self._conn.execute(
                        "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('sell_reasons_seeded_v1', '1')"
                    )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (key,),
            ).fetchone()
        return row["value"] if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)",
                    (key, value),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def get_openlibrary_settings(
        self,
        *,
        default_enabled: bool,
        default_proxy: str | None,
    ) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value FROM app_meta WHERE key IN ('openlibrary_enabled', 'openlibrary_proxy')"
            ).fetchall()
        values = {row["key"]: row["value"] for row in rows}
        if "openlibrary_enabled" in values:
            enabled = values["openlibrary_enabled"] == "1"
        else:
            enabled = default_enabled
        if "openlibrary_proxy" in values:
            proxy = values["openlibrary_proxy"].strip() or None
        else:
            proxy = default_proxy
        return {"enabled": enabled, "proxy": proxy}

    def save_openlibrary_settings(
        self,
        *,
        enabled: bool,
        proxy: str | None,
    ) -> dict[str, Any]:
        cleaned_proxy = proxy.strip() if isinstance(proxy, str) else ""
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('openlibrary_enabled', ?)",
                    ("1" if enabled else "0",),
                )
                self._conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('openlibrary_proxy', ?)",
                    (cleaned_proxy,),
                )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return {"enabled": enabled, "proxy": cleaned_proxy or None}

    def _build_book_where(
        self,
        *,
        q: str | None = None,
        status: str | None = None,
        sell_reason: str | None = None,
        shelf: str | None = None,
        owner: str | None = None,
        tag: str | None = None,
        rating_min: float | None = None,
        rating_max: float | None = None,
        rating_lt: float | None = None,
        unrated: bool | None = None,
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if q and q.strip():
            like = f"%{q.strip()}%"
            clauses.append(
                "(title LIKE ? OR author LIKE ? OR publisher LIKE ? OR isbn LIKE ? "
                "OR shelf LIKE ? OR owner LIKE ? OR sell_reason LIKE ? OR note LIKE ? OR tags LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like, like, like])

        if status and status.strip():
            clauses.append("status = ?")
            params.append(status.strip())

        if sell_reason and sell_reason.strip():
            cleaned_reason = sell_reason.strip()
            if cleaned_reason == UNASSIGNED_FILTER:
                clauses.append(
                    "status = 'read_sell' AND (sell_reason IS NULL OR TRIM(sell_reason) = '')"
                )
            else:
                clauses.append("status = 'read_sell' AND sell_reason = ?")
                params.append(cleaned_reason)

        if shelf and shelf.strip():
            cleaned_shelf = shelf.strip()
            if cleaned_shelf == UNASSIGNED_FILTER:
                clauses.append("(shelf IS NULL OR TRIM(shelf) = '')")
            else:
                clauses.append("shelf = ?")
                params.append(cleaned_shelf)

        if owner and owner.strip():
            cleaned_owner = owner.strip()
            if cleaned_owner == UNASSIGNED_FILTER:
                clauses.append("(owner IS NULL OR TRIM(owner) = '')")
            else:
                clauses.append("owner = ?")
                params.append(cleaned_owner)

        if tag and tag.strip():
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(books.tags) WHERE json_each.value = ?)"
            )
            params.append(tag.strip())

        if unrated is True:
            clauses.append("douban_rating IS NULL")
        elif unrated is False:
            clauses.append("douban_rating IS NOT NULL")

        if rating_min is not None:
            clauses.append("douban_rating >= ?")
            params.append(float(rating_min))

        if rating_max is not None:
            clauses.append("douban_rating <= ?")
            params.append(float(rating_max))

        if rating_lt is not None:
            clauses.append("douban_rating < ?")
            params.append(float(rating_lt))

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, params

    def list_books(
        self,
        q: str | None = None,
        status: str | None = None,
        sell_reason: str | None = None,
        shelf: str | None = None,
        owner: str | None = None,
        tag: str | None = None,
        rating_min: float | None = None,
        rating_max: float | None = None,
        rating_lt: float | None = None,
        unrated: bool | None = None,
    ) -> list[dict[str, Any]]:
        where_sql, params = self._build_book_where(
            q=q,
            status=status,
            sell_reason=sell_reason,
            shelf=shelf,
            owner=owner,
            tag=tag,
            rating_min=rating_min,
            rating_max=rating_max,
            rating_lt=rating_lt,
            unrated=unrated,
        )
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
            "sell_reason": data.get("sell_reason"),
            "shelf": data.get("shelf"),
            "owner": data.get("owner"),
            "note": data.get("note"),
            "tags": _dump_tags(data.get("tags")),
            "source": data.get("source") or "manual",
            "added_at": data.get("added_at") or now,
            "updated_at": data.get("updated_at") or now,
        }
        if record["status"] != "read_sell":
            if record["sell_reason"] is not None:
                raise InvalidSellReasonError("仅「待出售」状态的书籍可设置待出售原因")
            record["sell_reason"] = None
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

            effective_status = updates.get("status", existing["status"])
            if effective_status != "read_sell":
                if updates.get("sell_reason") is not None:
                    raise InvalidSellReasonError("仅「待出售」状态的书籍可设置待出售原因")
                if existing["sell_reason"] is not None or "sell_reason" in updates:
                    updates["sell_reason"] = None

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
                    unres_sync: dict[str, Any] = {}
                    new_title = updates.get("title")
                    if isinstance(new_title, str) and new_title.strip():
                        unres_sync["title"] = new_title.strip()
                    if "shelf" in updates:
                        unres_sync["shelf"] = updates["shelf"]
                    if "owner" in updates:
                        unres_sync["owner"] = updates["owner"]
                    if unres_sync:
                        unres_sync["updated_at"] = now
                        unres_set_sql = ", ".join(f"{col} = ?" for col in unres_sync)
                        unres_params = list(unres_sync.values()) + [book_id]
                        self._conn.execute(
                            f"UPDATE unresolved_isbns SET {unres_set_sql} WHERE book_id = ?",
                            unres_params,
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
            elif key in {"shelf", "owner", "sell_reason"}:
                # Explicitly provided shelf/owner/sell_reason (including None when user clears it) updates the column.
                updates[key] = value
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
            effective_status = updates.get("status", existing_dict.get("status") or "unread")
            if effective_status != "read_sell":
                if updates.get("sell_reason") is not None:
                    raise InvalidSellReasonError("仅「待出售」状态的书籍可设置待出售原因")
                if existing_dict.get("sell_reason") is not None or "sell_reason" in updates:
                    updates["sell_reason"] = None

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
                    unres_sync: dict[str, Any] = {}
                    new_title = updates.get("title")
                    if (
                        isinstance(new_title, str)
                        and new_title.strip()
                        and new_title.strip() != existing_dict.get("title")
                    ):
                        unres_sync["title"] = new_title.strip()
                    if "shelf" in updates:
                        unres_sync["shelf"] = updates["shelf"]
                    if "owner" in updates:
                        unres_sync["owner"] = updates["owner"]
                    if unres_sync:
                        unres_sync["updated_at"] = now
                        unres_set_sql = ", ".join(f"{col} = ?" for col in unres_sync)
                        unres_params = list(unres_sync.values()) + [book_id]
                        self._conn.execute(
                            f"UPDATE unresolved_isbns SET {unres_set_sql} WHERE book_id = ?",
                            unres_params,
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

    def batch_update_books(
        self,
        book_ids: list[int],
        *,
        status: Any = _UNSET,
        sell_reason: Any = _UNSET,
        shelf: Any = _UNSET,
        owner: Any = _UNSET,
    ) -> int:
        unique_ids = list(dict.fromkeys(int(bid) for bid in book_ids))
        book_updates: dict[str, Any] = {}
        unres_updates: dict[str, Any] = {}
        if shelf is not _UNSET:
            book_updates["shelf"] = shelf
            unres_updates["shelf"] = shelf
        if owner is not _UNSET:
            book_updates["owner"] = owner
            unres_updates["owner"] = owner
        if status is not _UNSET:
            if status is None:
                raise ValueError("阅读状态不能为空")
            book_updates["status"] = status
            if status != "read_sell":
                if sell_reason is not _UNSET and sell_reason is not None:
                    raise InvalidSellReasonError("仅「待出售」状态的书籍可设置待出售原因")
                book_updates["sell_reason"] = None
            elif sell_reason is not _UNSET:
                book_updates["sell_reason"] = sell_reason
        elif sell_reason is not _UNSET:
            book_updates["sell_reason"] = sell_reason
        if not unique_ids or not book_updates:
            return 0

        now = _now_ms()
        book_updates["updated_at"] = now
        book_set_sql = ", ".join(f"{col} = ?" for col in book_updates)
        book_update_values = list(book_updates.values())
        if unres_updates:
            unres_updates["updated_at"] = now
            unres_set_sql = ", ".join(f"{col} = ?" for col in unres_updates)
            unres_update_values = list(unres_updates.values())
        else:
            unres_set_sql = ""
            unres_update_values = []
        chunk_size = 400
        updated_count = 0

        with self._lock:
            try:
                if status is _UNSET and sell_reason is not _UNSET and sell_reason is not None:
                    for start in range(0, len(unique_ids), chunk_size):
                        chunk = unique_ids[start : start + chunk_size]
                        placeholders = ", ".join("?" for _ in chunk)
                        bad_row = self._conn.execute(
                            f"SELECT 1 FROM books WHERE id IN ({placeholders}) AND status != 'read_sell' LIMIT 1",
                            chunk,
                        ).fetchone()
                        if bad_row is not None:
                            raise InvalidSellReasonError(
                                "部分选中书籍不是「待出售」状态，请同时将阅读状态设为「待出售」或仅勾选「待出售」书籍"
                            )

                for start in range(0, len(unique_ids), chunk_size):
                    chunk = unique_ids[start : start + chunk_size]
                    placeholders = ", ".join("?" for _ in chunk)
                    cur = self._conn.execute(
                        f"UPDATE books SET {book_set_sql} WHERE id IN ({placeholders})",
                        book_update_values + chunk,
                    )
                    updated_count += cur.rowcount
                    if unres_updates:
                        self._conn.execute(
                            f"UPDATE unresolved_isbns SET {unres_set_sql} WHERE book_id IN ({placeholders})",
                            unres_update_values + chunk,
                        )
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return updated_count

    def _list_distinct_values_locked(self, category: str) -> list[str]:
        if category not in _OPTION_CATEGORIES:
            raise ValueError(f"Unsupported option category: {category}")
        configured = self._conn.execute(
            """
            SELECT name FROM library_options
            WHERE category = ?
            ORDER BY sort_order ASC, id ASC
            """,
            (category,),
        ).fetchall()
        status_clause = "status = 'read_sell' AND " if category == "sell_reason" else ""
        in_books = self._conn.execute(
            f"SELECT DISTINCT {category} AS val FROM books "
            f"WHERE {status_clause}{category} IS NOT NULL AND TRIM({category}) != '' "
            f"ORDER BY {category} ASC"
        ).fetchall()
        result: list[str] = []
        seen: set[str] = set()
        for row in configured:
            name = row["name"]
            if name and name not in seen:
                seen.add(name)
                result.append(name)
        for row in in_books:
            val = row["val"]
            if val and val not in seen:
                seen.add(val)
                result.append(val)
        return result

    def _list_distinct_values(self, category: str) -> list[str]:
        if category not in _OPTION_CATEGORIES:
            raise ValueError(f"Unsupported option category: {category}")
        with self._lock:
            return self._list_distinct_values_locked(category)

    def list_shelves(self) -> list[str]:
        return self._list_distinct_values("shelf")

    def list_owners(self) -> list[str]:
        return self._list_distinct_values("owner")

    def list_sell_reasons(self) -> list[str]:
        return self._list_distinct_values("sell_reason")

    def _option_book_counts_locked(self, category: str) -> dict[str, int]:
        if category not in _OPTION_CATEGORIES:
            raise ValueError(f"Unsupported option category: {category}")
        status_clause = "status = 'read_sell' AND " if category == "sell_reason" else ""
        rows = self._conn.execute(
            f"SELECT {category} AS val, COUNT(*) AS cnt FROM books "
            f"WHERE {status_clause}{category} IS NOT NULL AND TRIM({category}) != '' "
            f"GROUP BY {category}"
        ).fetchall()
        return {row["val"]: int(row["cnt"]) for row in rows}

    def _option_row_to_dict(
        self,
        row: sqlite3.Row,
        counts: dict[str, int],
    ) -> dict[str, Any]:
        return {
            "id": row["id"],
            "category": row["category"],
            "name": row["name"],
            "is_default": bool(row["is_default"]),
            "sort_order": int(row["sort_order"] or 0),
            "book_count": counts.get(row["name"], 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _list_options_locked(self, category: str | None = None) -> list[dict[str, Any]]:
        if category is not None and category not in _OPTION_CATEGORIES:
            raise ValueError(f"Unsupported option category: {category}")
        if category is not None:
            rows = self._conn.execute(
                """
                SELECT * FROM library_options
                WHERE category = ?
                ORDER BY sort_order ASC, id ASC
                """,
                (category,),
            ).fetchall()
            counts_map = {category: self._option_book_counts_locked(category)}
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM library_options
                ORDER BY category ASC, sort_order ASC, id ASC
                """
            ).fetchall()
            counts_map = {
                "shelf": self._option_book_counts_locked("shelf"),
                "owner": self._option_book_counts_locked("owner"),
                "sell_reason": self._option_book_counts_locked("sell_reason"),
            }
        return [self._option_row_to_dict(row, counts_map[row["category"]]) for row in rows]

    def _get_default_option_locked(self, category: str) -> str | None:
        if category not in _OPTION_CATEGORIES:
            raise ValueError(f"Unsupported option category: {category}")
        row = self._conn.execute(
            "SELECT name FROM library_options WHERE category = ? AND is_default = 1 LIMIT 1",
            (category,),
        ).fetchone()
        return row["name"] if row is not None else None

    def _get_defaults_locked(self) -> dict[str, str | None]:
        rows = self._conn.execute(
            "SELECT category, name FROM library_options WHERE is_default = 1"
        ).fetchall()
        defaults: dict[str, str | None] = {
            "shelf": None,
            "owner": None,
            "sell_reason": None,
        }
        for row in rows:
            defaults[row["category"]] = row["name"]
        return defaults

    def _unassigned_counts_locked(self) -> dict[str, int]:
        shelf_row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM books WHERE shelf IS NULL OR TRIM(shelf) = ''"
        ).fetchone()
        owner_row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM books WHERE owner IS NULL OR TRIM(owner) = ''"
        ).fetchone()
        sell_reason_row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM books "
            "WHERE status = 'read_sell' AND (sell_reason IS NULL OR TRIM(sell_reason) = '')"
        ).fetchone()
        return {
            "shelf": int(shelf_row["cnt"]),
            "owner": int(owner_row["cnt"]),
            "sell_reason": int(sell_reason_row["cnt"]),
        }

    def list_options(self, category: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return self._list_options_locked(category)

    def get_options_summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "shelves": self._list_options_locked("shelf"),
                "owners": self._list_options_locked("owner"),
                "sell_reasons": self._list_options_locked("sell_reason"),
                "defaults": self._get_defaults_locked(),
                "unassigned_counts": self._unassigned_counts_locked(),
            }

    def export_snapshot(self) -> dict[str, Any]:
        with self._lock:
            book_rows = self._conn.execute(
                "SELECT * FROM books ORDER BY added_at DESC, id DESC"
            ).fetchall()
            unresolved_rows = self._conn.execute(
                f"{_UNRESOLVED_SELECT_SQL} ORDER BY u.updated_at DESC, u.id DESC"
            ).fetchall()
            shelves = self._list_options_locked("shelf")
            owners = self._list_options_locked("owner")
            sell_reasons = self._list_options_locked("sell_reason")
        return {
            "books": [_row_to_dict(row) for row in book_rows],
            "unresolved": [_unresolved_row_to_dict(row) for row in unresolved_rows],
            "shelves": shelves,
            "owners": owners,
            "sell_reasons": sell_reasons,
        }

    def get_option_by_id(self, option_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM library_options WHERE id = ?",
                (option_id,),
            ).fetchone()
            if row is None:
                return None
            counts = self._option_book_counts_locked(row["category"])
        return self._option_row_to_dict(row, counts)

    def get_default_option(self, category: str) -> str | None:
        with self._lock:
            return self._get_default_option_locked(category)

    def get_defaults(self) -> dict[str, str | None]:
        with self._lock:
            return self._get_defaults_locked()

    def unassigned_counts(self) -> dict[str, int]:
        with self._lock:
            return self._unassigned_counts_locked()

    def create_option(
        self,
        category: str,
        name: str,
        is_default: bool = False,
    ) -> dict[str, Any]:
        if category not in _OPTION_CATEGORIES:
            raise ValueError(f"Unsupported option category: {category}")
        now = _now_ms()
        with self._lock:
            try:
                max_row = self._conn.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) AS max_order FROM library_options WHERE category = ?",
                    (category,),
                ).fetchone()
                next_order = int(max_row["max_order"]) + 1
                if is_default:
                    self._conn.execute(
                        "UPDATE library_options SET is_default = 0, updated_at = ? "
                        "WHERE category = ? AND is_default = 1",
                        (now, category),
                    )
                cur = self._conn.execute(
                    """
                    INSERT INTO library_options (
                        category, name, is_default, sort_order, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (category, name, 1 if is_default else 0, next_order, now, now),
                )
                self._conn.commit()
                option_id = cur.lastrowid
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                if "UNIQUE constraint failed" in str(exc):
                    raise DuplicateOptionError(category, name) from exc
                raise
            except BaseException:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                "SELECT * FROM library_options WHERE id = ?",
                (option_id,),
            ).fetchone()
            counts = self._option_book_counts_locked(category)
        return self._option_row_to_dict(row, counts)

    def update_option(
        self,
        option_id: int,
        *,
        name: Any = _UNSET,
        is_default: Any = _UNSET,
        sync_books: bool = True,
    ) -> dict[str, Any] | None:
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM library_options WHERE id = ?",
                (option_id,),
            ).fetchone()
            if existing is None:
                return None

            category = existing["category"]
            old_name = existing["name"]
            now = _now_ms()
            rename_target: str | None = None
            has_changes = False

            try:
                if name is not _UNSET and name != old_name:
                    self._conn.execute(
                        "UPDATE library_options SET name = ?, updated_at = ? WHERE id = ?",
                        (name, now, option_id),
                    )
                    rename_target = name
                    has_changes = True

                if is_default is not _UNSET:
                    flag = 1 if is_default else 0
                    if flag != int(existing["is_default"]):
                        if flag == 1:
                            self._conn.execute(
                                "UPDATE library_options SET is_default = 0, updated_at = ? "
                                "WHERE category = ? AND is_default = 1 AND id != ?",
                                (now, category, option_id),
                            )
                        self._conn.execute(
                            "UPDATE library_options SET is_default = ?, updated_at = ? WHERE id = ?",
                            (flag, now, option_id),
                        )
                        has_changes = True

                if rename_target is not None and sync_books:
                    self._conn.execute(
                        f"UPDATE books SET {category} = ?, updated_at = ? WHERE {category} = ?",
                        (rename_target, now, old_name),
                    )
                    if category in _UNRESOLVED_OPTION_CATEGORIES:
                        self._conn.execute(
                            f"UPDATE unresolved_isbns SET {category} = ?, updated_at = ? WHERE {category} = ?",
                            (rename_target, now, old_name),
                        )

                if has_changes:
                    self._conn.commit()
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                if "UNIQUE constraint failed" in str(exc) and name is not _UNSET:
                    raise DuplicateOptionError(category, str(name)) from exc
                raise
            except BaseException:
                self._conn.rollback()
                raise

            row = self._conn.execute(
                "SELECT * FROM library_options WHERE id = ?",
                (option_id,),
            ).fetchone()
            counts = self._option_book_counts_locked(category)
        return self._option_row_to_dict(row, counts)

    def delete_option(self, option_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM library_options WHERE id = ?",
                (option_id,),
            ).fetchone()
            if row is None:
                return None
            counts = self._option_book_counts_locked(row["category"])
            try:
                self._conn.execute("DELETE FROM library_options WHERE id = ?", (option_id,))
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
        return self._option_row_to_dict(row, counts)

    def _list_tags_locked(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT value AS name, COUNT(*) AS count
            FROM books, json_each(books.tags)
            GROUP BY value
            ORDER BY count DESC, value ASC
            """
        ).fetchall()
        return [{"name": row["name"], "count": row["count"]} for row in rows]

    def list_tags(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._list_tags_locked()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM books").fetchone()
            status_rows = self._conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM books GROUP BY status"
            ).fetchall()
        by_status = {row["status"]: row["cnt"] for row in status_rows}
        return {"total": total_row["cnt"], "by_status": by_status}

    def _compute_statistics_from_rows(
        self,
        library_total: int,
        rows: list[sqlite3.Row],
    ) -> dict[str, Any]:
        total = len(rows)
        ratings: list[float] = []
        owner_acc: dict[str, list[Any]] = {}
        shelf_acc: dict[str, list[Any]] = {}
        status_acc: dict[str, list[Any]] = {}

        def _add_group(
            acc: dict[str, list[Any]],
            key: str,
            label: str,
            rating: float | None,
            is_unassigned: bool,
        ) -> None:
            entry = acc.get(key)
            if entry is None:
                entry = [label, 0, 0, 0.0, is_unassigned]
                acc[key] = entry
            entry[1] += 1
            if rating is not None:
                entry[2] += 1
                entry[3] += rating

        coarse_counts = [0] * len(_COARSE_RATING_BUCKETS)
        fine_counts = [0] * len(_FINE_RATING_BUCKETS)

        for row in rows:
            raw_rating = row["douban_rating"]
            rating_val = float(raw_rating) if raw_rating is not None else None
            if rating_val is not None:
                ratings.append(rating_val)
                for idx, (_, _, r_min, _r_max, r_lt) in enumerate(_COARSE_RATING_BUCKETS):
                    if (r_min is None or rating_val >= r_min) and (
                        r_lt is None or rating_val < r_lt
                    ):
                        coarse_counts[idx] += 1
                        break
                for idx, (_, _, r_min, _r_max, r_lt) in enumerate(_FINE_RATING_BUCKETS):
                    if (r_min is None or rating_val >= r_min) and (
                        r_lt is None or rating_val < r_lt
                    ):
                        fine_counts[idx] += 1
                        break

            raw_owner = row["owner"]
            cleaned_owner = raw_owner.strip() if isinstance(raw_owner, str) else ""
            if cleaned_owner:
                _add_group(owner_acc, cleaned_owner, cleaned_owner, rating_val, False)
            else:
                _add_group(owner_acc, UNASSIGNED_FILTER, "未设置主人", rating_val, True)

            raw_shelf = row["shelf"]
            cleaned_shelf = raw_shelf.strip() if isinstance(raw_shelf, str) else ""
            if cleaned_shelf:
                _add_group(shelf_acc, cleaned_shelf, cleaned_shelf, rating_val, False)
            else:
                _add_group(shelf_acc, UNASSIGNED_FILTER, "未设置书架", rating_val, True)

            raw_status = row["status"]
            status_key = (raw_status.strip() if isinstance(raw_status, str) else "") or "unread"
            status_label = _STATUS_LABELS.get(status_key, status_key)
            _add_group(status_acc, status_key, status_label, rating_val, False)

        rated_count = len(ratings)
        unrated_count = total - rated_count
        overview = {
            "library_total": library_total,
            "total": total,
            "rated_count": rated_count,
            "unrated_count": unrated_count,
            "rated_ratio": round(rated_count / total, 4) if total else 0.0,
            "avg_rating": round(sum(ratings) / rated_count, 2) if rated_count else None,
            "median_rating": round(float(statistics.median(ratings)), 2) if rated_count else None,
            "min_rating": round(min(ratings), 1) if rated_count else None,
            "max_rating": round(max(ratings), 1) if rated_count else None,
        }

        def _finalize_groups(
            acc: dict[str, list[Any]],
            *,
            status_order: bool = False,
        ) -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []
            for key, (label, count, g_rated, g_sum, is_unassigned) in acc.items():
                items.append(
                    {
                        "key": key,
                        "label": label,
                        "count": count,
                        "ratio": round(count / total, 4) if total else 0.0,
                        "rated_count": g_rated,
                        "unrated_count": count - g_rated,
                        "avg_rating": round(g_sum / g_rated, 2) if g_rated else None,
                        "is_unassigned": is_unassigned,
                    }
                )
            if status_order:
                order_map = {k: idx for idx, k in enumerate(_STATUS_ORDER)}
                items.sort(key=lambda item: (order_map.get(item["key"], len(_STATUS_ORDER)), item["key"]))
            else:
                items.sort(key=lambda item: (item["is_unassigned"], -item["count"], item["key"]))
            return items

        def _build_rating_buckets(
            defs: tuple[tuple[str, str, float | None, float | None, float | None], ...],
            counts: list[int],
        ) -> list[dict[str, Any]]:
            buckets: list[dict[str, Any]] = []
            for (key, label, r_min, r_max, r_lt), cnt in zip(defs, counts):
                buckets.append(
                    {
                        "key": key,
                        "label": label,
                        "count": cnt,
                        "ratio": round(cnt / total, 4) if total else 0.0,
                        "rated_ratio": round(cnt / rated_count, 4) if rated_count else 0.0,
                        "is_unrated": False,
                        "rating_min": r_min,
                        "rating_max": r_max,
                        "rating_lt": r_lt,
                    }
                )
            buckets.append(
                {
                    "key": "unrated",
                    "label": "暂无评分",
                    "count": unrated_count,
                    "ratio": round(unrated_count / total, 4) if total else 0.0,
                    "rated_ratio": 0.0,
                    "is_unrated": True,
                    "rating_min": None,
                    "rating_max": None,
                    "rating_lt": None,
                }
            )
            return buckets

        return {
            "overview": overview,
            "by_owner": _finalize_groups(owner_acc),
            "by_shelf": _finalize_groups(shelf_acc),
            "by_status": _finalize_groups(status_acc, status_order=True),
            "by_rating_coarse": _build_rating_buckets(_COARSE_RATING_BUCKETS, coarse_counts),
            "by_rating_fine": _build_rating_buckets(_FINE_RATING_BUCKETS, fine_counts),
        }

    def get_statistics(
        self,
        q: str | None = None,
        status: str | None = None,
        sell_reason: str | None = None,
        shelf: str | None = None,
        owner: str | None = None,
        tag: str | None = None,
        rating_min: float | None = None,
        rating_max: float | None = None,
        rating_lt: float | None = None,
        unrated: bool | None = None,
    ) -> dict[str, Any]:
        where_sql, params = self._build_book_where(
            q=q,
            status=status,
            sell_reason=sell_reason,
            shelf=shelf,
            owner=owner,
            tag=tag,
            rating_min=rating_min,
            rating_max=rating_max,
            rating_lt=rating_lt,
            unrated=unrated,
        )
        with self._lock:
            library_total_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM books"
            ).fetchone()
            rows = self._conn.execute(
                f"SELECT owner, shelf, status, douban_rating FROM books {where_sql}",
                params,
            ).fetchall()
        return self._compute_statistics_from_rows(int(library_total_row["cnt"]), rows)

    def get_statistics_snapshot(
        self,
        q: str | None = None,
        status: str | None = None,
        sell_reason: str | None = None,
        shelf: str | None = None,
        owner: str | None = None,
        tag: str | None = None,
        rating_min: float | None = None,
        rating_max: float | None = None,
        rating_lt: float | None = None,
        unrated: bool | None = None,
    ) -> dict[str, Any]:
        where_sql, params = self._build_book_where(
            q=q,
            status=status,
            sell_reason=sell_reason,
            shelf=shelf,
            owner=owner,
            tag=tag,
            rating_min=rating_min,
            rating_max=rating_max,
            rating_lt=rating_lt,
            unrated=unrated,
        )
        with self._lock:
            library_total_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM books"
            ).fetchone()
            rows = self._conn.execute(
                f"SELECT owner, shelf, status, douban_rating FROM books {where_sql}",
                params,
            ).fetchall()
            shelves = self._list_distinct_values_locked("shelf")
            owners = self._list_distinct_values_locked("owner")
            sell_reasons = self._list_distinct_values_locked("sell_reason")
            tags = self._list_tags_locked()
        result = self._compute_statistics_from_rows(int(library_total_row["cnt"]), rows)
        result["shelves"] = shelves
        result["owners"] = owners
        result["sell_reasons"] = sell_reasons
        result["tags"] = tags
        return result

    def record_unresolved(
        self,
        *,
        isbn: str,
        raw_isbn: str | None = None,
        isbn10: str | None = None,
        title: str | None = None,
        shelf: str | None = None,
        owner: str | None = None,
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
                            isbn, raw_isbn, isbn10, title, shelf, owner, note,
                            provider_errors, attempts, book_id, status,
                            created_at, updated_at, last_tried_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'pending', ?, ?, ?)
                        """,
                        (
                            isbn,
                            cleaned_raw,
                            isbn10,
                            title,
                            shelf,
                            owner,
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
                    if owner is not None:
                        updates["owner"] = owner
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
                "OR u.title LIKE ? OR u.shelf LIKE ? OR u.owner LIKE ? OR u.note LIKE ? OR b.title LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like, like])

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
        shelf: Any = _UNSET,
        owner: Any = _UNSET,
        note: str | None = None,
        status: str = "unread",
        provider_errors: list[str] | None = None,
        add_to_library: bool = False,
        apply_defaults: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        now = _now_ms()
        cleaned_raw = (raw_isbn or isbn).strip() or isbn
        errors_json = _dump_errors(provider_errors) if provider_errors is not None else "[]"
        with self._lock:
            try:
                existing = self._conn.execute(
                    "SELECT * FROM unresolved_isbns WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                book_row = self._conn.execute(
                    "SELECT * FROM books WHERE isbn = ?",
                    (isbn,),
                ).fetchone()
                book_id: int | None = book_row["id"] if book_row is not None else None
                is_authoritative = (
                    book_row is not None and (book_row["source"] or "manual") != "manual"
                )

                if shelf is not _UNSET:
                    effective_shelf = shelf
                elif existing is not None:
                    effective_shelf = existing["shelf"]
                elif apply_defaults:
                    effective_shelf = self._get_default_option_locked("shelf")
                else:
                    effective_shelf = None

                if owner is not _UNSET:
                    effective_owner = owner
                elif existing is not None:
                    effective_owner = existing["owner"]
                elif apply_defaults:
                    effective_owner = self._get_default_option_locked("owner")
                else:
                    effective_owner = None

                if add_to_library:
                    if book_row is None:
                        cur = self._conn.execute(
                            """
                            INSERT INTO books (
                                isbn, title, status, shelf, owner, note, tags, source, added_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, '[]', 'manual', ?, ?)
                            """,
                            (isbn, title, status, effective_shelf, effective_owner, note, now, now),
                        )
                        book_id = cur.lastrowid
                    elif not is_authoritative:
                        book_sync: dict[str, Any] = {}
                        if title and title != book_row["title"]:
                            book_sync["title"] = title
                        if shelf is not _UNSET:
                            book_sync["shelf"] = shelf
                        if owner is not _UNSET:
                            book_sync["owner"] = owner
                        if book_sync:
                            book_sync["updated_at"] = now
                            book_set_sql = ", ".join(f"{col} = ?" for col in book_sync)
                            self._conn.execute(
                                f"UPDATE books SET {book_set_sql} WHERE id = ?",
                                list(book_sync.values()) + [book_id],
                            )

                target_status = "resolved" if is_authoritative else "pending"
                effective_title = book_row["title"] if is_authoritative else title

                if existing is None:
                    self._conn.execute(
                        """
                        INSERT INTO unresolved_isbns (
                            isbn, raw_isbn, isbn10, title, shelf, owner, note,
                            provider_errors, attempts, book_id, status,
                            created_at, updated_at, last_tried_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                        """,
                        (
                            isbn,
                            cleaned_raw,
                            isbn10,
                            effective_title,
                            effective_shelf,
                            effective_owner,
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
                        if shelf is not _UNSET:
                            updates["shelf"] = shelf
                        if owner is not _UNSET:
                            updates["owner"] = owner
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
                    effective_status = updates.get("status", existing_dict.get("status") or "unread")
                    if effective_status != "read_sell":
                        if updates.get("sell_reason") is not None:
                            raise InvalidSellReasonError("仅「待出售」状态的书籍可设置待出售原因")
                        if existing_dict.get("sell_reason") is not None or "sell_reason" in updates:
                            updates["sell_reason"] = None
                    if updates:
                        updates["updated_at"] = now
                        set_sql = ", ".join(f"{col} = ?" for col in updates)
                        params = list(updates.values()) + [book_id]
                        self._conn.execute(
                            f"UPDATE books SET {set_sql} WHERE id = ?",
                            params,
                        )
                    final_title = updates.get("title") or existing_dict.get("title")
                    final_shelf = updates["shelf"] if "shelf" in updates else existing_dict.get("shelf")
                    final_owner = updates["owner"] if "owner" in updates else existing_dict.get("owner")
                else:
                    raw_source = data.get("source")
                    cleaned_source = (str(raw_source).strip() if raw_source is not None else "") or "manual"
                    status_val = data.get("status") or default_status
                    sell_reason_val = data.get("sell_reason")
                    if status_val != "read_sell":
                        if sell_reason_val is not None:
                            raise InvalidSellReasonError("仅「待出售」状态的书籍可设置待出售原因")
                        sell_reason_val = None
                    shelf_val = data["shelf"] if "shelf" in data else item["shelf"]
                    owner_val = data["owner"] if "owner" in data else item["owner"]
                    tags_json = _dump_tags(data.get("tags"))
                    cur = self._conn.execute(
                        """
                        INSERT INTO books (
                            isbn, title, subtitle, author, translator, publisher,
                            pub_date, pages, price, description, douban_rating,
                            douban_url, cover_url, cover_file, status, sell_reason, shelf, owner,
                            note, tags, source, added_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                            sell_reason_val,
                            shelf_val,
                            owner_val,
                            item["note"],
                            tags_json,
                            cleaned_source,
                            now,
                            now,
                        ),
                    )
                    book_id = cur.lastrowid
                    final_title = data["title"]
                    final_shelf = shelf_val
                    final_owner = owner_val

                self._conn.execute(
                    """
                    UPDATE unresolved_isbns
                    SET status = 'resolved',
                        book_id = ?,
                        title = COALESCE(?, title),
                        shelf = ?,
                        owner = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (book_id, final_title, final_shelf, final_owner, now, item_id),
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
        owner: Any = _UNSET,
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
                    book_owner = item["owner"] if owner is _UNSET else owner
                    book_note = item["note"] if note is _UNSET else note
                    cur = self._conn.execute(
                        """
                        INSERT INTO books (
                            isbn, title, status, shelf, owner, note, tags, source, added_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, '[]', 'manual', ?, ?)
                        """,
                        (isbn, title, status, book_shelf, book_owner, book_note, now, now),
                    )
                    book_id = cur.lastrowid
                    effective_title = title
                elif not is_authoritative:
                    book_id = book_row["id"]
                    book_sync: dict[str, Any] = {}
                    if title != book_row["title"]:
                        book_sync["title"] = title
                    if shelf is not _UNSET:
                        book_sync["shelf"] = shelf
                    if owner is not _UNSET:
                        book_sync["owner"] = owner
                    if book_sync:
                        book_sync["updated_at"] = now
                        book_set_sql = ", ".join(f"{col} = ?" for col in book_sync)
                        self._conn.execute(
                            f"UPDATE books SET {book_set_sql} WHERE id = ?",
                            list(book_sync.values()) + [book_id],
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
                    if owner is not _UNSET:
                        unres_updates["owner"] = owner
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
                    linked_book_id = updates.get("book_id", existing["book_id"])
                    if linked_book_id is not None:
                        book_sync: dict[str, Any] = {}
                        new_title = updates.get("title")
                        if isinstance(new_title, str) and new_title.strip():
                            book_sync["title"] = new_title.strip()
                        if "shelf" in updates:
                            book_sync["shelf"] = updates["shelf"]
                        if "owner" in updates:
                            book_sync["owner"] = updates["owner"]
                        if book_sync:
                            book_sync["updated_at"] = now
                            book_set_sql = ", ".join(f"{col} = ?" for col in book_sync)
                            self._conn.execute(
                                f"UPDATE books SET {book_set_sql} WHERE id = ?",
                                list(book_sync.values()) + [linked_book_id],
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
