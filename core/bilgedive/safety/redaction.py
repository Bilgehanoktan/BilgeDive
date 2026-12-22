"""Hassas veri maskeleme (redaction) yardımcıları — loglar ve onay önizlemeleri için."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "***REDACTED***"

SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "pwd",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})\b"),
    re.compile(r"\b(ghp_[0-9A-Za-z]{20,})\b"),
    re.compile(r"\b(github_pat_[0-9A-Za-z_]{20,})\b"),
    re.compile(r"\b(gsk_[0-9A-Za-z]{20,})\b"),
    re.compile(r"\b(xox[baprs]-[0-9A-Za-z\-]{10,})\b"),
)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    return any(tok in lowered for tok in SENSITIVE_KEY_TOKENS)


def redact_text(text: str, max_len: int | None = None) -> str:
    """Metin içindeki bilinen API anahtarı ve Bearer token kalıplarını maskeler."""
    masked = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 1 and pattern.pattern.startswith("(?i)(bearer"):
            masked = pattern.sub(rf"\1{REDACTED}", masked)
        else:
            masked = pattern.sub(REDACTED, masked)
    if max_len is not None and len(masked) > max_len:
        return masked[:max_len] + "…"
    return masked


def redact_sensitive(obj: Any, max_str_len: int | None = None) -> Any:
    """İç içe dict/list yapılarındaki hassas anahtarları ve secret kalıplarını özyinelemeli maskeler."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                cleaned[key_str] = REDACTED
            else:
                cleaned[key_str] = redact_sensitive(v, max_str_len=max_str_len)
        return cleaned
    if isinstance(obj, list):
        return [redact_sensitive(item, max_str_len=max_str_len) for item in obj]
    if isinstance(obj, tuple):
        return [redact_sensitive(item, max_str_len=max_str_len) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj, max_len=max_str_len)
    return obj
