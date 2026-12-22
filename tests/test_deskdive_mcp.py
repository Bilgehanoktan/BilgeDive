"""Gerçek DeskDive v0.4.2 MCP sözleşmesi (text+image, envelope, gizlilik) testleri."""

import json
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from bilgedive.control.deskdive_mcp import DeskDiveMCPExecutor, MCPProtocolError
from bilgedive.control.lease_lock import DesktopLeaseLock
from bilgedive.core.models import ProposedAction
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine


class FakeStdioProcess:
    def __init__(self, responses: list[dict]) -> None:
        self.returncode = None
        self.stdin = MagicMock()
        self.written: list[dict] = []

        def _capture_write(data: bytes) -> None:
            self.written.append(json.loads(data.decode("utf-8")))

        self.stdin.write = MagicMock(side_effect=_capture_write)
        self.stdin.drain = AsyncMock()
        self.stdout = MagicMock()
        self._lines = [
            (json.dumps(r, ensure_ascii=False) + "\n").encode("utf-8") for r in responses
        ]
        self.stdout.readline = AsyncMock(side_effect=self._lines)
        self.terminate = MagicMock()
        self.wait = AsyncMock(return_value=0)
        self.kill = MagicMock()


@pytest.mark.asyncio
async def test_observe_masks_blocked_process_uia_and_screenshot() -> None:
    fake_proc = FakeStdioProcess(
        responses=[
            {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "active_window": {"title": "Kasa", "app": "keepass.exe"},
                                    "envelope": {"observation_id": 1},
                                }
                            ),
                        },
                        {"type": "image", "mimeType": "image/jpeg", "data": "SECRET_JPEG_B64"},
                    ]
                },
            },
        ]
    )
    policy = PolicyEngine(PolicyConfig(blocked_processes={"keepass.exe"}))
    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=DesktopLeaseLock(),
        policy_engine=policy,
        precheck_foreground=False,
    )

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        await executor.start()
        obs = await executor.observe()

    assert obs.privacy_blocked is True
    assert obs.uia_tree is None
    assert obs.screenshot_b64 is None
    await executor.close()


@pytest.mark.asyncio
async def test_observe_parses_v042_image_and_attaches_envelope_to_desktop_act() -> None:
    fake_proc = FakeStdioProcess(
        responses=[
            {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "active_window": {"title": "Notlar", "app": "notepad.exe"},
                                    "envelope": {"observation_id": 7, "seq": 1},
                                }
                            ),
                        },
                        {"type": "image", "mimeType": "image/jpeg", "data": "VALID_JPEG_B64"},
                    ]
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "result": {"content": [{"type": "text", "text": json.dumps({"ok": True})}]},
            },
        ]
    )
    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=DesktopLeaseLock(),
        precheck_foreground=False,
    )

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        await executor.start()
        obs = await executor.observe()
        assert obs.screenshot_b64 == "VALID_JPEG_B64"
        assert executor.last_observation_id == 7

        ok_res = await executor.execute(
            ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": {"click": {"at": {"x": 0.5, "y": 0.5}}}},
                model_route="ollama/test",
            )
        )
        assert ok_res["ok"] is True

        # Son gönderilen tools/call isteğinde envelope otomatik eklenmiş olmalı
        act_call = fake_proc.written[-1]
        assert act_call["params"]["name"] == "desktop_act"
        assert act_call["params"]["arguments"]["envelope"] == {"observation_id": 7, "seq": 1}

        with pytest.raises(MCPProtocolError):
            await executor.call_tool("deskdive.get_active_window", {})

    await executor.close()


@pytest.mark.asyncio
async def test_resume_session_sends_session_resume_tool_call() -> None:
    fake_proc = FakeStdioProcess(
        responses=[
            {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"content": [{"type": "text", "text": json.dumps({"state": "running"})}]},
            },
        ]
    )
    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=DesktopLeaseLock(),
        precheck_foreground=False,
    )
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        await executor.start()
        res = await executor.resume_session()
        assert res == {"state": "running"}
        assert fake_proc.written[-1]["params"]["name"] == "session_resume"
    await executor.close()


def test_cursor_glide_waypoints_and_target_extraction() -> None:
    from bilgedive.control.deskdive_mcp import (
        _extract_pointer_target_point,
        compute_glide_waypoints,
    )

    pts = compute_glide_waypoints(100, 100, 700, 400, steps=16)
    assert len(pts) == 16
    assert pts[-1] == (700, 400)
    assert pts[0] != (100, 100)
    assert compute_glide_waypoints(50, 50, 51, 51) == [(51, 51)]

    assert _extract_pointer_target_point(
        {"action": {"click": {"target": {"point": {"x": 0.25, "y": 0.75}}, "button": "left", "count": 1}}}
    ) == (0.25, 0.75)
    assert _extract_pointer_target_point({"action": {"move": {"target": {"point": {"x": 0.5, "y": 0.5}}}}}) == (0.5, 0.5)
    assert _extract_pointer_target_point({"action": {"drag": {"from": {"point": {"x": 0.1, "y": 0.2}}, "to": {"point": {"x": 0.8, "y": 0.9}}}}}) == (0.1, 0.2)
    assert _extract_pointer_target_point({"action": {"text": "merhaba"}}) is None


@pytest.mark.asyncio
async def test_execute_glides_cursor_before_click_when_animate_cursor_enabled() -> None:
    fake_proc = FakeStdioProcess(
        responses=[
            {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps({"ok": True})}]}},
        ]
    )
    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=DesktopLeaseLock(),
        precheck_foreground=False,
        animate_cursor=True,
    )
    glided: list[tuple[float, float]] = []

    async def fake_glide(nx: float, ny: float, **_kw) -> bool:
        glided.append((nx, ny))
        return True

    with (
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)),
        patch("bilgedive.control.deskdive_mcp.smooth_glide_cursor_normalized", side_effect=fake_glide),
    ):
        await executor.start()
        res = await executor.execute(
            ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": {"click": {"target": {"point": {"x": 0.6, "y": 0.4}}, "button": "left", "count": 1}}},
                model_route="ollama/test",
            )
        )
    assert res["ok"] is True
    assert glided == [(0.6, 0.4)]
    await executor.close()


@pytest.mark.asyncio
async def test_execute_aborts_without_call_tool_on_user_takeover() -> None:
    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=DesktopLeaseLock(),
        precheck_foreground=False,
        animate_cursor=True,
    )
    executor.call_tool = AsyncMock(return_value={"ok": True})  # type: ignore[method-assign]

    with patch(
        "bilgedive.control.deskdive_mcp.smooth_glide_cursor_normalized",
        AsyncMock(return_value=False),
    ):
        res = await executor.execute(
            ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": {"click": {"target": {"point": {"x": 0.5, "y": 0.5}}, "button": "left", "count": 1}}},
                model_route="ollama/test",
            )
        )

    assert res["ok"] is False
    assert res.get("cancelled") is True
    assert res.get("reason") == "user_takeover"
    assert "user_takeover" in (res.get("error") or "")
    executor.call_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_calculator_expression_stops_on_privacy_blocked_and_renews_lease() -> None:
    from bilgedive.core.models import Observation

    lease_lock = DesktopLeaseLock(default_ttl_sec=10.0)
    renew_spy = AsyncMock(wraps=lease_lock.renew)
    lease_lock.renew = renew_spy  # type: ignore[method-assign]

    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=lease_lock,
        precheck_foreground=False,
    )

    obs_calls = 0

    async def fake_observe() -> Observation:
        nonlocal obs_calls
        obs_calls += 1
        executor.last_envelope = {"observation_id": obs_calls}
        # 3. karakter adımında gizlilik engeli gelsin
        if obs_calls == 3:
            return Observation(active_window="KeePass", process_name="keepass.exe", privacy_blocked=True)
        return Observation(active_window="Hesap Makinesi", process_name="CalculatorApp.exe", privacy_blocked=False)

    executor.observe = fake_observe  # type: ignore[method-assign]
    executor.call_tool = AsyncMock(return_value={"ok": True})  # type: ignore[method-assign]

    async with lease_lock.hold(holder_id="calc-holder", wait_timeout_sec=1.0):
        res = await executor._execute_calculator_expression("12+34", holder_id="calc-holder")

    assert res["ok"] is False
    assert res.get("reason") == "privacy_blocked"
    # Sadece ilk 2 karakter ('1', '2') için desktop_act çağrılmış olmalı; kalanlar çağrılmamalı
    assert executor.call_tool.await_count == 2
    assert renew_spy.await_count == 2


@pytest.mark.asyncio
async def test_calculator_expression_renews_lease_across_long_expression() -> None:
    from bilgedive.core.models import Observation

    lease_lock = DesktopLeaseLock(default_ttl_sec=5.0)
    renew_spy = AsyncMock(wraps=lease_lock.renew)
    lease_lock.renew = renew_spy  # type: ignore[method-assign]

    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=lease_lock,
        precheck_foreground=False,
    )
    executor.observe = AsyncMock(  # type: ignore[method-assign]
        return_value=Observation(active_window="Hesap Makinesi", process_name="CalculatorApp.exe", privacy_blocked=False)
    )
    executor.call_tool = AsyncMock(return_value={"ok": True})  # type: ignore[method-assign]

    async with lease_lock.hold(holder_id="calc-long", wait_timeout_sec=1.0):
        res = await executor._execute_calculator_expression("12345+67890", holder_id="calc-long")

    assert res["ok"] is True
    # "12345+67890=" -> 12 tuş, her adımda lease yenilenmeli
    assert renew_spy.await_count == 12
    assert executor.call_tool.await_count == 12


@pytest.mark.asyncio
async def test_emergency_stop_terminates_hung_rpc_within_two_seconds() -> None:
    import asyncio
    import time

    hung_read = asyncio.Event()

    class HungProcess:
        def __init__(self) -> None:
            self.returncode = None
            self.stdin = MagicMock()
            self.stdin.write = MagicMock()
            self.stdin.drain = AsyncMock()
            self.stdout = MagicMock()
            self.stderr = None

            async def _hang_readline() -> bytes:
                await hung_read.wait()
                return b""

            self.stdout.readline = AsyncMock(side_effect=_hang_readline)
            self.terminate = MagicMock(side_effect=self._mark_terminated)
            self.kill = MagicMock(side_effect=self._mark_terminated)
            self.wait = AsyncMock(return_value=0)

        def _mark_terminated(self) -> None:
            self.returncode = -15
            hung_read.set()

    proc = HungProcess()
    executor = DeskDiveMCPExecutor(
        command=["deskdive", "mcp"],
        lease_lock=DesktopLeaseLock(),
        precheck_foreground=False,
        request_timeout_sec=10.0,
    )
    executor._proc = proc  # type: ignore[assignment]

    # Askıda bir RPC isteği _io_lock'ı tutuyor
    inflight = asyncio.create_task(executor.call_tool("deskdive.desktop_observe", {}))
    await asyncio.sleep(0.05)
    assert executor._io_lock.locked()

    t0 = time.monotonic()
    await executor.emergency_stop_session()
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    assert proc.terminate.called
    assert executor._proc is None

    with pytest.raises(MCPProtocolError):
        await inflight
