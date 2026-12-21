"""Gerçek lymvista/DeskDive MCP sözleşmesine uyumlu masaüstü yürütücüsü.

Gerçek DeskDive CLI başlatması: `deskdive mcp` (stdio JSON-RPC 2.0)
Gerçek DeskDive MCP araçları:
  - desktop_observe
  - desktop_act
  - overlay_annotate
  - session_status
  - session_resume
  - session_stop
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from bilgedive.control.lease_lock import DesktopLeaseLock
from bilgedive.core.models import Observation, ProposedAction
from bilgedive.safety.policy_engine import PolicyEngine

DESKDIVE_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "desktop_observe",
        "desktop_act",
        "overlay_annotate",
        "session_status",
        "session_resume",
        "session_stop",
    }
)


class MCPProtocolError(RuntimeError):
    """MCP JSON-RPC 2.0 iletişim veya araç hatası."""


class DeskDiveMCPExecutor:
    """DeskDive MCP sunucusunu yöneten ve gizlilik + kilit kurallarını uygulayan yürütücü."""

    def __init__(
        self,
        command: list[str] | None = None,
        lease_lock: DesktopLeaseLock | None = None,
        policy_engine: PolicyEngine | None = None,
        request_timeout_sec: float = 15.0,
        include_screenshot: bool = False,
    ) -> None:
        self.command = command or ["deskdive", "mcp"]
        self.lease_lock = lease_lock or DesktopLeaseLock(default_ttl_sec=10.0)
        self.policy_engine = policy_engine
        self.request_timeout_sec = request_timeout_sec
        self.include_screenshot = include_screenshot

        self._proc: asyncio.subprocess.Process | None = None
        self._rpc_id = 0
        self._io_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return

        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        await self._send_request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "bilgedive", "version": "0.1.0"},
            },
        )
        await self._send_notification("notifications/initialized", {})

    async def close(self) -> None:
        await self.lease_lock.force_release()
        if self._proc is None:
            return
        if self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            except TimeoutError:
                self._proc.kill()
        self._proc = None

    async def observe(self) -> Observation:
        # Önce hafif gözlem al; gizlilik engeli varsa UIA ve ekran görüntüsünü modele hiç iletme
        if self.policy_engine is not None and self.policy_engine.global_privacy_mode:
            return Observation(active_window="", process_name="", privacy_blocked=True)

        raw = await self.call_tool(
            "deskdive.desktop_observe",
            {"include_screenshot": self.include_screenshot},
        )

        active_window = str(raw.get("active_window") or raw.get("title") or "")
        process_name = str(raw.get("process_name") or raw.get("app") or "")
        obs = Observation(
            active_window=active_window,
            process_name=process_name,
        )

        if self.policy_engine is not None:
            blocked, _ = self.policy_engine.is_privacy_blocked(obs)
            if blocked:
                obs.privacy_blocked = True
                obs.uia_tree = None
                obs.screenshot_b64 = None
                return obs

        uia = raw.get("uia_tree") or raw.get("elements")
        obs.uia_tree = uia if isinstance(uia, dict) else ({"elements": uia} if uia else None)
        shot = raw.get("screenshot_b64") or raw.get("image_b64")
        obs.screenshot_b64 = str(shot) if shot else None
        return obs

    async def execute(self, action: ProposedAction) -> dict[str, Any]:
        holder_id = f"exec-{uuid.uuid4().hex[:8]}"
        async with self.lease_lock.hold(holder_id=holder_id, wait_timeout_sec=2.0):
            try:
                result = await self.call_tool(action.tool, action.args)
                return {"ok": True, "result": result, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}

    async def emergency_stop_session(self) -> None:
        """DeskDive oturumunu durdurmaya çalışır ve masaüstü kilidini serbest bırakır."""
        await self.lease_lock.force_release()
        if self._proc is not None and self._proc.returncode is None:
            try:
                await self.call_tool("deskdive.session_stop", {})
            except Exception:
                pass

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        mcp_tool_name = tool_name.removeprefix("deskdive.")
        if mcp_tool_name not in DESKDIVE_ALLOWED_TOOLS:
            raise MCPProtocolError(
                f"Desteklenmeyen DeskDive MCP aracı: '{mcp_tool_name}'. "
                f"Geçerli araçlar: {sorted(DESKDIVE_ALLOWED_TOOLS)}"
            )

        response = await self._send_request(
            "tools/call",
            {"name": mcp_tool_name, "arguments": arguments},
        )

        if response.get("isError"):
            raise MCPProtocolError(f"DeskDive araç hatası ({mcp_tool_name}): {response}")

        content = response.get("content", [])
        if isinstance(content, list) and content:
            first = content[0]
            if isinstance(first, dict) and first.get("type") == "text":
                text = first.get("text", "")
                try:
                    parsed = json.loads(text)
                    return parsed if isinstance(parsed, dict) else {"value": parsed}
                except json.JSONDecodeError:
                    return {"text": text}
        return response if isinstance(response, dict) else {"raw": response}

    async def _send_notification(self, method: str, params: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise MCPProtocolError("DeskDive MCP süreci başlatılmamış.")
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._io_lock:
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

    async def _send_request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise MCPProtocolError("DeskDive MCP süreci başlatılmamış.")

        async with self._io_lock:
            self._rpc_id += 1
            req_id = self._rpc_id
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params,
            }
            line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

            while True:
                raw_line = await asyncio.wait_for(
                    self._proc.stdout.readline(),
                    timeout=self.request_timeout_sec,
                )
                if not raw_line:
                    raise MCPProtocolError("DeskDive MCP stdout beklenmedik şekilde kapandı.")

                msg = json.loads(raw_line.decode("utf-8"))
                if msg.get("id") != req_id:
                    continue
                if "error" in msg:
                    raise MCPProtocolError(f"JSON-RPC hatası: {msg['error']}")
                return msg.get("result", {})
