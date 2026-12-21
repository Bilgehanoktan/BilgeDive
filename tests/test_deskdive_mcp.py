"""Gerçek DeskDive MCP sözleşmesi (deskdive mcp / 6 gerçek araç) testleri."""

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
        self.stdin.write = MagicMock()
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
                                    "active_window": "Kasa",
                                    "process_name": "keepass.exe",
                                    "uia_tree": {"secret": "gizli"},
                                    "screenshot_b64": "AAAA",
                                }
                            ),
                        }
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
    )

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        await executor.start()
        obs = await executor.observe()

    assert obs.privacy_blocked is True
    assert obs.uia_tree is None
    assert obs.screenshot_b64 is None
    await executor.close()


@pytest.mark.asyncio
async def test_execute_real_deskdive_tool_and_reject_invalid_tool_name() -> None:
    fake_proc = FakeStdioProcess(
        responses=[
            {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"content": [{"type": "text", "text": json.dumps({"ok": True})}]},
            },
        ]
    )
    executor = DeskDiveMCPExecutor(command=["deskdive", "mcp"], lease_lock=DesktopLeaseLock())

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        await executor.start()
        ok_res = await executor.execute(
            ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": "click", "target": "Kaydet"},
                model_route="ollama/test",
            )
        )
        assert ok_res["ok"] is True

        # Eski/yanlış araç adları doğrudan sözleşme hatasıyla reddedilmeli
        with pytest.raises(MCPProtocolError):
            await executor.call_tool("deskdive.get_active_window", {})

    await executor.close()
