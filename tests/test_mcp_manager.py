"""Çoklu MCP İstemci Yöneticisi (MCPManager) birim testleri."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from bilgedive.mcp_client.manager import MCPClientError, MCPManager


class FakeMCPProc:
    def __init__(self, responses: list[dict]) -> None:
        self.returncode = None
        self.stdin = MagicMock()
        self.stdin.write = MagicMock()
        self.stdin.drain = AsyncMock()
        self.stdout = MagicMock()
        self._lines = [(json.dumps(r) + "\n").encode("utf-8") for r in responses]
        self.stdout.readline = AsyncMock(side_effect=self._lines)
        self.terminate = MagicMock()
        self.wait = AsyncMock(return_value=0)
        self.kill = MagicMock()


def test_mcp_manager_loads_example_config() -> None:
    cfg = Path(__file__).resolve().parent.parent / "config" / "mcp_servers.example.json"
    mgr = MCPManager.from_json(cfg)
    assert set(mgr.specs.keys()) >= {"deskdive", "playwright", "github", "filesystem"}
    assert mgr.specs["deskdive"].args == ["mcp"]


@pytest.mark.asyncio
async def test_mcp_manager_starts_lists_and_calls_tool() -> None:
    fake = FakeMCPProc(
        responses=[
            {"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "deskdive"}}},
            {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "session_status"}]}},
            {"jsonrpc": "2.0", "id": 3, "result": {"isError": False, "content": [{"type": "text", "text": "{}"}]}},
        ]
    )
    cfg = Path(__file__).resolve().parent.parent / "config" / "mcp_servers.example.json"
    mgr = MCPManager.from_json(cfg)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake)):
        await mgr.start_server("deskdive")
        catalog = await mgr.list_all_tools()
        assert catalog == {"deskdive": ["session_status"]}
        res = await mgr.call("deskdive.session_status", {})
        assert res["isError"] is False

        with pytest.raises(MCPClientError):
            await mgr.call("invalid_no_dot", {})

    await mgr.close_all()
