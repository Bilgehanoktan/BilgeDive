"""DesktopLeaseLock TTL kilit testleri."""

import asyncio
import pytest

from bilgedive.control.lease_lock import DesktopBusyError, DesktopLeaseLock


@pytest.mark.asyncio
async def test_acquire_blocks_second_holder() -> None:
    lock = DesktopLeaseLock(default_ttl_sec=5.0)
    await lock.acquire("agent-1")
    with pytest.raises(DesktopBusyError):
        await lock.acquire("agent-2", wait_timeout_sec=0.0)
    await lock.release("agent-1")
    lease = await lock.acquire("agent-2")
    assert lease.holder_id == "agent-2"


@pytest.mark.asyncio
async def test_expired_lease_is_automatically_reclaimed() -> None:
    lock = DesktopLeaseLock(default_ttl_sec=0.05)
    await lock.acquire("agent-1")
    await asyncio.sleep(0.08)
    lease = await lock.acquire("agent-2")
    assert lease.holder_id == "agent-2"


@pytest.mark.asyncio
async def test_force_release_clears_lock() -> None:
    lock = DesktopLeaseLock(default_ttl_sec=10.0)
    await lock.acquire("agent-1")
    await lock.force_release()
    lease = await lock.acquire("agent-2")
    assert lease.holder_id == "agent-2"
