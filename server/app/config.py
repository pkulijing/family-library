from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_MAX_PROXY_URL_LEN = 256
_SOCKS_SCHEMES = frozenset({"socks", "socks4", "socks4a", "socks5", "socks5h"})


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_positive_float(value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value.strip())
    except ValueError:
        return default
    return parsed if math.isfinite(parsed) and parsed > 0 else default


def redact_proxy_url(value: str | None) -> str:
    if not value:
        return ""
    scheme_sep = value.find("://")
    if scheme_sep == -1:
        return "<invalid-proxy>" if "@" in value else value
    rest = value[scheme_sep + 3 :]
    if "@" in rest:
        authority_end = min(
            (idx for idx in (rest.find("/"), rest.find("?"), rest.find("#")) if idx != -1),
            default=len(rest),
        )
        at_idx = rest.rfind("@", 0, authority_end)
        if at_idx != -1:
            return f"{value[:scheme_sep + 3]}***@{rest[at_idx + 1:]}"
        return "<invalid-proxy>"
    return value


def validate_proxy_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > _MAX_PROXY_URL_LEN:
        raise ValueError("代理地址过长")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("代理地址不能包含空格或控制字符")
    if "://" not in cleaned:
        raise ValueError("代理地址需以 http:// 或 https:// 开头，例如 http://192.168.1.10:7897")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme in _SOCKS_SCHEMES:
        raise ValueError("暂不支持 SOCKS 代理，请填写 http:// 混合端口（Clash/Mihomo 端口可直接用 http://）")
    if scheme not in {"http", "https"}:
        raise ValueError("仅支持 http:// 或 https:// 代理协议")
    if not parsed.hostname:
        raise ValueError("代理地址缺少主机名或 IP")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("代理端口号无效（需为 1-65535）") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("代理端口号无效（需为 1-65535）")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("代理地址不应包含路径、查询参数或片段")
    return cleaned.rstrip("/")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    isbn_work_api_key: str = ""
    douban_enabled: bool = True
    openlibrary_enabled: bool = True
    openlibrary_proxy: str | None = None
    openlibrary_connect_timeout: float = 3.0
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
    raw_proxy = os.getenv("OPENLIBRARY_PROXY")
    openlibrary_proxy: str | None = None
    try:
        openlibrary_proxy = validate_proxy_url(raw_proxy)
    except ValueError as exc:
        logger.warning(
            "忽略无效的 OPENLIBRARY_PROXY 环境变量 (%r): %s",
            redact_proxy_url(raw_proxy),
            exc,
        )

    return Settings(
        data_dir=data_dir,
        isbn_work_api_key=os.getenv("ISBN_WORK_API_KEY", "").strip(),
        douban_enabled=_parse_bool(os.getenv("DOUBAN_ENABLED"), True),
        openlibrary_enabled=_parse_bool(os.getenv("OPENLIBRARY_ENABLED"), True),
        openlibrary_proxy=openlibrary_proxy,
        openlibrary_connect_timeout=_parse_positive_float(
            os.getenv("OPENLIBRARY_CONNECT_TIMEOUT"), 3.0
        ),
        request_timeout=_parse_positive_float(os.getenv("REQUEST_TIMEOUT"), 10.0),
        douban_min_interval=float(os.getenv("DOUBAN_MIN_INTERVAL", "0.8")),
    )
