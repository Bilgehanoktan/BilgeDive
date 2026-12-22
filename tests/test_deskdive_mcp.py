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
