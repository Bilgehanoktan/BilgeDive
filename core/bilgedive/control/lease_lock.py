"""Süre sınırlı (TTL) tekil masaüstü yürütme kilidi."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import AsyncIterator


class DesktopBusyError(RuntimeError):
    """Masaüstü kilidi başka bir görev tarafından tutulduğunda fırlatılır."""


@dataclass(slots=True)
class LeaseInfo:
    holder_id: str
    acquired_at: float
    expires_at: float


class DesktopLeaseLock:
    """Fare/klavye çakışmalarını önleyen TTL tabanlı tekil masaüstü kilidi."""

    def __init__(self, default_ttl_sec: float = 10.0) -> None:
        self.default_ttl_sec = default_ttl_sec
        self._guard = asyncio.Lock()
        self._current: LeaseInfo | None = None

    def _clear_if_expired(self, now: float) -> None:
        if self._current is not None and now >= self._current.expires_at:
            self._current = None

    async def acquire(
        self,
        holder_id: str,
        ttl_sec: float | None = None,
        wait_timeout_sec: float = 0.0,
    ) -> LeaseInfo:
        ttl = ttl_sec if ttl_sec is not None else self.default_ttl_sec
        deadline = time.monotonic() + max(0.0, wait_timeout_sec)

        while True:
            async with self._guard:
                now = time.monotonic()
                self._clear_if_expired(now)

                if self._current is None or self._current.holder_id == holder_id:
                    self._current = LeaseInfo(
                        holder_id=holder_id,
                        acquired_at=now,
                        expires_at=now + ttl,
                    )
                    return self._current

                remaining = self._current.expires_at - now

            if time.monotonic() >= deadline:
                raise DesktopBusyError(
                    f"BUSY_LOCKED: Masaüstü '{self._current.holder_id}' tarafından kilitli "
                    f"(kalan ~{remaining:.1f}sn)."
                )
            await asyncio.sleep(0.05)

    async def renew(
        self,
        holder_id: str,
        ttl_sec: float | None = None,
    ) -> LeaseInfo | None:
        """Aktif kilit aynı holder_id'ye aitse TTL süresini yeniler."""
        ttl = ttl_sec if ttl_sec is not None else self.default_ttl_sec
        async with self._guard:
            now = time.monotonic()
            self._clear_if_expired(now)
            if self._current is not None and self._current.holder_id == holder_id:
                self._current = LeaseInfo(
                    holder_id=holder_id,
                    acquired_at=self._current.acquired_at,
                    expires_at=now + ttl,
                )
                return self._current
            return None

    async def release(self, holder_id: str) -> None:
        async with self._guard:
            if self._current is not None and self._current.holder_id == holder_id:
                self._current = None

    async def force_release(self) -> None:
        async with self._guard:
            self._current = None

    @asynccontextmanager
    async def hold(
        self,
        holder_id: str,
        ttl_sec: float | None = None,
        wait_timeout_sec: float = 0.0,
    ) -> AsyncIterator[LeaseInfo]:
        lease = await self.acquire(
            holder_id=holder_id,
            ttl_sec=ttl_sec,
            wait_timeout_sec=wait_timeout_sec,
        )
        try:
            yield lease
        finally:
            await self.release(holder_id)
