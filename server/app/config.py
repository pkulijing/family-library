from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    isbn_work_api_key: str = ""
    douban_enabled: bool = True
    openlibrary_enabled: bool = True
    request_timeout: float = 10.0
    douban_min_interval: float = 0.8

    @property
    def db_path(self) -> Path:
        return self.data_dir / "library.db"

    @property
    def covers_dir(self) -> Path:
        return self.data_dir / "covers"


def load_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "data")).resolve()
    return Settings(
        data_dir=data_dir,
        isbn_work_api_key=os.getenv("ISBN_WORK_API_KEY", "").strip(),
        douban_enabled=_parse_bool(os.getenv("DOUBAN_ENABLED"), True),
        openlibrary_enabled=_parse_bool(os.getenv("OPENLIBRARY_ENABLED"), True),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT", "10.0")),
        douban_min_interval=float(os.getenv("DOUBAN_MIN_INTERVAL", "0.8")),
    )
