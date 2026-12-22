"""Günlük JSONL denetim kaydedicisi (thread-safe, UTF-8, hassas veri maskelemeli)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bilgedive.safety.redaction import redact_sensitive


class JSONLAuditLogger:
    def __init__(self, log_dir: str | Path = "logs") -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _current_file(self, now: datetime) -> Path:
        return self.log_dir / f"audit-{now.strftime('%Y-%m-%d')}.jsonl"

    def log_step(self, payload: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc)
        sanitized = redact_sensitive(payload)
        record = {"timestamp": now.isoformat(), **sanitized}
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        target_file = self._current_file(now)

        with self._lock:
            with target_file.open("a", encoding="utf-8") as fp:
                fp.write(line)
                fp.flush()
