from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .config import validate_proxy_url


class ReadingStatus(str, Enum):
    unread = "unread"
    reading = "reading"
    read_keep = "read_keep"
    read_sell = "read_sell"
    collect = "collect"


UnresolvedStatus = Literal["pending", "resolved"]
OptionCategory = Literal["shelf", "owner", "sell_reason"]
DEFAULT_SELL_REASONS: tuple[str, ...] = (
    "读完，不值得收藏",
    "未读完，质量差",
    "太旧了或破损",
)
UNASSIGNED_FILTER = "__none__"
RESERVED_OPTION_NAMES = frozenset({UNASSIGNED_FILTER, "__keep__", "__clear__"})
_MAX_OPTION_NAME_LEN = 60


def normalize_tags(raw: list[str] | None) -> list[str]:
    if not raw:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        tag = str(item).strip()
        if tag and tag not in seen:
            seen.add(tag)
            result.append(tag)
    return result


class BookMetadataOut(BaseModel):
    isbn: str
    title: str
    subtitle: str | None = None
    author: str | None = None
    translator: str | None = None
    publisher: str | None = None
    pub_date: str | None = None
    pages: str | None = None
    price: str | None = None
    description: str | None = None
    douban_rating: float | None = None
    douban_url: str | None = None
    cover_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: str


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _validate_option_name(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("名称不能为空")
    if len(stripped) > _MAX_OPTION_NAME_LEN:
        raise ValueError(f"名称长度不能超过 {_MAX_OPTION_NAME_LEN} 个字符")
    if stripped in RESERVED_OPTION_NAMES:
        raise ValueError("该名称为系统保留值，请换一个名称")
    return stripped


def _clean_book_option(value: str | None) -> str | None:
    cleaned = _strip_optional(value)
    if cleaned in RESERVED_OPTION_NAMES:
        raise ValueError("无效的属性值")
    return cleaned


class BookCreate(BaseModel):
    isbn: str
    title: str
    subtitle: str | None = None
    author: str | None = None
    translator: str | None = None
    publisher: str | None = None
    pub_date: str | None = None
    pages: str | None = None
    price: str | None = None
    description: str | None = None
    douban_rating: float | None = None
    douban_url: str | None = None
    cover_url: str | None = None
    status: ReadingStatus = ReadingStatus.unread
    sell_reason: str | None = None
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: str = "manual"

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("书名不能为空")
        return stripped

    @field_validator("shelf", "owner", "sell_reason")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)

    @model_validator(mode="after")
    def validate_sell_reason(self) -> BookCreate:
        if self.status != ReadingStatus.read_sell and self.sell_reason is not None:
            raise ValueError("仅「待出售」状态的书籍可设置待出售原因")
        return self

    @field_validator(
        "subtitle",
        "author",
        "translator",
        "publisher",
        "pub_date",
        "pages",
        "price",
        "description",
        "douban_url",
        "cover_url",
        "note",
        "source",
    )
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class BookUpdate(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    author: str | None = None
    translator: str | None = None
    publisher: str | None = None
    pub_date: str | None = None
    pages: str | None = None
    price: str | None = None
    description: str | None = None
    douban_rating: float | None = None
    douban_url: str | None = None
    status: ReadingStatus | None = None
    sell_reason: str | None = None
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    tags: list[str] | None = None

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_tags(value)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("书名不能为空")
        return stripped

    @field_validator("shelf", "owner", "sell_reason")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)

    @model_validator(mode="after")
    def validate_sell_reason(self) -> BookUpdate:
        if (
            self.status is not None
            and self.status != ReadingStatus.read_sell
            and self.sell_reason is not None
        ):
            raise ValueError("仅「待出售」状态的书籍可设置待出售原因")
        return self

    @field_validator(
        "subtitle",
        "author",
        "translator",
        "publisher",
        "pub_date",
        "pages",
        "price",
        "description",
        "douban_url",
        "note",
    )
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class BookBatchUpdate(BaseModel):
    book_ids: list[int] = Field(min_length=1)
    status: ReadingStatus | None = None
    sell_reason: str | None = None
    shelf: str | None = None
    owner: str | None = None

    @field_validator("book_ids")
    @classmethod
    def validate_book_ids(cls, value: list[int]) -> list[int]:
        deduped: list[int] = []
        seen: set[int] = set()
        for raw_id in value:
            if raw_id <= 0:
                raise ValueError("book_ids 必须为正整数")
            if raw_id not in seen:
                seen.add(raw_id)
                deduped.append(raw_id)
        if not deduped:
            raise ValueError("请选择至少一本书")
        return deduped

    @field_validator("shelf", "owner", "sell_reason")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)


class BookBatchUpdateResponse(BaseModel):
    updated: int


class OptionCreate(BaseModel):
    category: OptionCategory
    name: str
    is_default: bool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _validate_option_name(value)


class OptionUpdate(BaseModel):
    name: str | None = None
    is_default: bool | None = None
    sync_books: bool = True

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_option_name(value)


class OptionOut(BaseModel):
    id: int
    category: OptionCategory
    name: str
    is_default: bool = False
    sort_order: int = 0
    book_count: int = 0
    created_at: int
    updated_at: int


class OptionsSummaryOut(BaseModel):
    shelves: list[OptionOut] = Field(default_factory=list)
    owners: list[OptionOut] = Field(default_factory=list)
    sell_reasons: list[OptionOut] = Field(default_factory=list)
    defaults: dict[str, str | None] = Field(default_factory=dict)
    unassigned_counts: dict[str, int] = Field(default_factory=dict)


class BookOut(BaseModel):
    id: int
    isbn: str
    title: str
    subtitle: str | None = None
    author: str | None = None
    translator: str | None = None
    publisher: str | None = None
    pub_date: str | None = None
    pages: str | None = None
    price: str | None = None
    description: str | None = None
    douban_rating: float | None = None
    douban_url: str | None = None
    cover_url: str | None = None
    cover_local_url: str | None = None
    status: ReadingStatus = ReadingStatus.unread
    sell_reason: str | None = None
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: str
    added_at: int
    updated_at: int


class UnresolvedIsbnCreate(BaseModel):
    isbn: str
    raw_isbn: str | None = None
    title: str | None = None
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    status: ReadingStatus = ReadingStatus.unread
    provider_errors: list[str] | None = None
    add_to_library: bool = False

    @field_validator("shelf", "owner")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)

    @field_validator("raw_isbn", "title", "note")
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class UnresolvedIsbnUpdate(BaseModel):
    title: str | None = None
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    status: UnresolvedStatus | None = None

    @field_validator("shelf", "owner")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)

    @field_validator("title", "note")
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class UnresolvedAttachBookRequest(BaseModel):
    title: str
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    status: ReadingStatus = ReadingStatus.unread

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("书名不能为空")
        return stripped

    @field_validator("shelf", "owner")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)

    @field_validator("note")
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class UnresolvedIsbnOut(BaseModel):
    id: int
    isbn: str
    raw_isbn: str
    isbn10: str | None = None
    title: str | None = None
    shelf: str | None = None
    owner: str | None = None
    note: str | None = None
    provider_errors: list[str] = Field(default_factory=list)
    attempts: int = 1
    book_id: int | None = None
    book_title: str | None = None
    book_source: str | None = None
    status: UnresolvedStatus = "pending"
    created_at: int
    updated_at: int
    last_tried_at: int


class UnresolvedCreateResponse(BaseModel):
    item: UnresolvedIsbnOut
    book: BookOut | None = None


class UnresolvedRetryResponse(BaseModel):
    found: bool
    item: UnresolvedIsbnOut
    metadata: BookMetadataOut | None = None
    existing_book: BookOut | None = None
    provider_errors: list[str] = Field(default_factory=list)


class UnresolvedEnrichRequest(BaseModel):
    title: str
    subtitle: str | None = None
    author: str | None = None
    translator: str | None = None
    publisher: str | None = None
    pub_date: str | None = None
    pages: str | None = None
    price: str | None = None
    description: str | None = None
    douban_rating: float | None = None
    douban_url: str | None = None
    cover_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: str = "manual"
    status: ReadingStatus = ReadingStatus.unread
    sell_reason: str | None = None
    shelf: str | None = None
    owner: str | None = None

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("书名不能为空")
        return stripped

    @field_validator("source", mode="before")
    @classmethod
    def clean_source(cls, value: object) -> str:
        if value is None:
            return "manual"
        stripped = str(value).strip()
        return stripped or "manual"

    @field_validator("shelf", "owner", "sell_reason")
    @classmethod
    def clean_book_options(cls, value: str | None) -> str | None:
        return _clean_book_option(value)

    @field_validator(
        "subtitle",
        "author",
        "translator",
        "publisher",
        "pub_date",
        "pages",
        "price",
        "description",
        "douban_url",
        "cover_url",
    )
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class LookupResponse(BaseModel):
    status: Literal["already_exists", "fetched", "not_found"]
    isbn: str
    raw_isbn: str | None = None
    isbn10: str | None = None
    book: BookOut | None = None
    metadata: BookMetadataOut | None = None
    unresolved: UnresolvedIsbnOut | None = None
    provider_errors: list[str] = Field(default_factory=list)


class OpenLibrarySettingsOut(BaseModel):
    enabled: bool
    proxy: str | None = None
    connect_timeout: float
    env_default_enabled: bool
    env_default_proxy: str | None = None
    active_providers: list[str] = Field(default_factory=list)


class OpenLibrarySettingsUpdate(BaseModel):
    enabled: bool | None = None
    proxy: str | None = None

    @field_validator("proxy")
    @classmethod
    def check_proxy(cls, value: str | None) -> str | None:
        return validate_proxy_url(value)


class OpenLibraryTestRequest(BaseModel):
    proxy: str | None = None

    @field_validator("proxy")
    @classmethod
    def check_proxy(cls, value: str | None) -> str | None:
        return validate_proxy_url(value)


class OpenLibraryTestResponse(BaseModel):
    ok: bool
    via_proxy: bool
    proxy: str | None = None
    latency_ms: int
    message: str
    sample_title: str | None = None


class StatsOverviewOut(BaseModel):
    library_total: int = 0
    total: int = 0
    rated_count: int = 0
    unrated_count: int = 0
    rated_ratio: float = 0.0
    avg_rating: float | None = None
    median_rating: float | None = None
    min_rating: float | None = None
    max_rating: float | None = None


class StatGroupItemOut(BaseModel):
    key: str
    label: str
    count: int = 0
    ratio: float = 0.0
    rated_count: int = 0
    unrated_count: int = 0
    avg_rating: float | None = None
    is_unassigned: bool = False


class StatRatingBucketOut(BaseModel):
    key: str
    label: str
    count: int = 0
    ratio: float = 0.0
    rated_ratio: float = 0.0
    is_unrated: bool = False
    rating_min: float | None = None
    rating_max: float | None = None
    rating_lt: float | None = None


class TagCountOut(BaseModel):
    name: str
    count: int


class StatsResponseOut(BaseModel):
    overview: StatsOverviewOut
    by_owner: list[StatGroupItemOut] = Field(default_factory=list)
    by_shelf: list[StatGroupItemOut] = Field(default_factory=list)
    by_status: list[StatGroupItemOut] = Field(default_factory=list)
    by_rating_coarse: list[StatRatingBucketOut] = Field(default_factory=list)
    by_rating_fine: list[StatRatingBucketOut] = Field(default_factory=list)
    shelves: list[str] = Field(default_factory=list)
    owners: list[str] = Field(default_factory=list)
    sell_reasons: list[str] = Field(default_factory=list)
    tags: list[TagCountOut] = Field(default_factory=list)


def row_to_option_out(row: dict) -> OptionOut:
    return OptionOut(
        id=row["id"],
        category=row["category"],
        name=row["name"],
        is_default=bool(row.get("is_default")),
        sort_order=int(row.get("sort_order") or 0),
        book_count=int(row.get("book_count") or 0),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_unresolved_out(row: dict) -> UnresolvedIsbnOut:
    status_raw = row.get("status")
    status: UnresolvedStatus = "resolved" if status_raw == "resolved" else "pending"
    return UnresolvedIsbnOut(
        id=row["id"],
        isbn=row["isbn"],
        raw_isbn=row.get("raw_isbn") or row["isbn"],
        isbn10=row.get("isbn10"),
        title=row.get("title"),
        shelf=row.get("shelf"),
        owner=row.get("owner"),
        note=row.get("note"),
        provider_errors=[str(e) for e in (row.get("provider_errors") or [])],
        attempts=int(row.get("attempts") or 1),
        book_id=row.get("book_id"),
        book_title=row.get("book_title"),
        book_source=row.get("book_source"),
        status=status,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_tried_at=row["last_tried_at"],
    )


def row_to_book_out(row: dict) -> BookOut:
    cover_file = row.get("cover_file")
    return BookOut(
        id=row["id"],
        isbn=row["isbn"],
        title=row["title"],
        subtitle=row.get("subtitle"),
        author=row.get("author"),
        translator=row.get("translator"),
        publisher=row.get("publisher"),
        pub_date=row.get("pub_date"),
        pages=row.get("pages"),
        price=row.get("price"),
        description=row.get("description"),
        douban_rating=row.get("douban_rating"),
        douban_url=row.get("douban_url"),
        cover_url=row.get("cover_url"),
        cover_local_url=f"/covers/{cover_file}" if cover_file else None,
        status=ReadingStatus(row.get("status") or "unread"),
        sell_reason=row.get("sell_reason"),
        shelf=row.get("shelf"),
        owner=row.get("owner"),
        note=row.get("note"),
        tags=list(row.get("tags") or []),
        source=row.get("source") or "manual",
        added_at=row["added_at"],
        updated_at=row["updated_at"],
    )
