"""Standart MCP (Model Context Protocol) çoklu sunucu istemci yöneticisi.

config/mcp_servers.json dosyasındaki DeskDive, Playwright, GitHub, Filesystem vb.
stdio MCP sunucularını tek standart JSON-RPC 2.0 arayüzünden yönetir.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SAFE_BASE_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "LANG",
    "LC_ALL",
    "PYTHONIOENCODING",
    "NODE_ENV",
)


class MCPClientError(RuntimeError):
    """MCP sunucu bağlantısı veya araç çağrısı hatası."""


@dataclass(slots=True)
class MCPServerSpec:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    enabled: bool = False
    description: str = ""
    env_from_local: list[str] = field(default_factory=list)


class StdioMCPClient:
    """Genel amaçlı stdio JSON-RPC 2.0 MCP istemcisi."""

    def __init__(self, spec: MCPServerSpec, timeout_sec: float = 15.0) -> None:
        self.spec = spec
        self.timeout_sec = timeout_sec
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=50)
        self._rpc_id = 0
        self._io_lock = asyncio.Lock()
        self.server_info: dict[str, Any] = {}

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def _build_subprocess_env(self) -> dict[str, str]:
        """Alt MCP sürecine yalnızca temel sistem değişkenleri + izinli env_from_local aktarır."""
        env: dict[str, str] = {}
        for key in SAFE_BASE_ENV_KEYS:
            val = os.getenv(key)
            if val is not None:
                env[key] = val
        for key in self.spec.env_from_local:
            val = os.getenv(key)
            if val:
                env[key] = val
        return env

    async def _drain_stderr(self, stream: Any) -> None:
        try:
            while True:
                line = await stream.readline()
                if not line:
                    break
                if isinstance(line, (bytes, bytearray)):
                    self._stderr_tail.append(line.decode("utf-8", errors="replace").rstrip())
        except asyncio.CancelledError:
            raise
        except Exception:
            return

    async def start(self) -> dict[str, Any]:
        if self.is_running:
            return self.server_info

        env = self._build_subprocess_env()

        self._proc = await asyncio.create_subprocess_exec(
            self.spec.command,
            *self.spec.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=16 * 1024 * 1024,
        )
        stderr_stream = getattr(self._proc, "stderr", None)
        if stderr_stream is not None and hasattr(stderr_stream, "readline"):
            self._stderr_task = asyncio.create_task(self._drain_stderr(stderr_stream))

        res = await self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "bilgedive-mcp-manager", "version": "0.1.0"},
            },
        )
        self.server_info = res
        await self._notify("notifications/initialized", {})
        return res

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._request("tools/list", {})
        tools = res.get("tools", [])
        return tools if isinstance(tools, list) else []

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        res = await self._request(
            "tools/call",
            {"name": tool_name, "arguments": arguments or {}},
        )
        if res.get("isError"):
            raise MCPClientError(f"{self.spec.name}.{tool_name} hata döndü: {res}")
        return res

    async def close(self) -> None:
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            try:
                await self._stderr_task
            except (asyncio.CancelledError, Exception):
                pass
            self._stderr_task = None
        if self._proc is None:
            return
        if self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            except TimeoutError:
                self._proc.kill()
        self._proc = None

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise MCPClientError(f"MCP sunucusu başlatılmamış: {self.spec.name}")
        line = (json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._io_lock:
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

    async def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise MCPClientError(f"MCP sunucusu başlatılmamış: {self.spec.name}")

        async with self._io_lock:
            self._rpc_id += 1
            req_id = self._rpc_id
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

            while True:
                raw_line = await asyncio.wait_for(
                    self._proc.stdout.readline(),
                    timeout=self.timeout_sec,
                )
                if not raw_line:
                    raise MCPClientError(f"MCP stdout beklenmedik şekilde kapandı: {self.spec.name}")
                msg = json.loads(raw_line.decode("utf-8"))
                if msg.get("id") != req_id:
                    continue
                if "error" in msg:
                    raise MCPClientError(f"JSON-RPC hatası ({self.spec.name}): {msg['error']}")
                return msg.get("result", {})


class MCPManager:
    """Birden fazla MCP sunucusunu yapılandırmadan yükler ve yönetir."""

    def __init__(self, specs: dict[str, MCPServerSpec] | None = None) -> None:
        self.specs: dict[str, MCPServerSpec] = specs or {}
        self.clients: dict[str, StdioMCPClient] = {}

    @classmethod
    def from_json(cls, path: str | Path) -> MCPManager:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        servers_raw = raw.get("mcpServers", {})
        specs: dict[str, MCPServerSpec] = {}
        for name, cfg in servers_raw.items():
            specs[name] = MCPServerSpec(
                name=name,
                command=str(cfg["command"]),
                args=[str(a) for a in cfg.get("args", [])],
                enabled=bool(cfg.get("enabled", False)),
                description=str(cfg.get("description", "")),
                env_from_local=[str(e) for e in cfg.get("env_from_local", [])],
            )
        return cls(specs=specs)

    async def start_server(self, name: str) -> dict[str, Any]:
        if name not in self.specs:
            raise MCPClientError(f"Tanımsız MCP sunucusu: {name}")
        client = self.clients.get(name)
        if client is None:
            client = StdioMCPClient(self.specs[name])
            self.clients[name] = client
        return await client.start()

    async def start_enabled(self) -> dict[str, dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}
        for name, spec in self.specs.items():
            if spec.enabled:
                results[name] = await self.start_server(name)
        return results

    async def list_all_tools(self) -> dict[str, list[str]]:
        catalog: dict[str, list[str]] = {}
        for name, client in self.clients.items():
            if client.is_running:
                tools = await client.list_tools()
                catalog[name] = [str(t.get("name", "")) for t in tools]
        return catalog

    async def call(self, qualified_tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """'server.tool_name' biçimindeki çağrıyı ilgili MCP sunucusuna yönlendirir."""
        if "." not in qualified_tool:
            raise MCPClientError(f"Araç adı 'sunucu.arac' biçiminde olmalıdır: {qualified_tool}")
        server_name, tool_name = qualified_tool.split(".", 1)
        client = self.clients.get(server_name)
        if client is None or not client.is_running:
            raise MCPClientError(f"MCP sunucusu aktif değil: {server_name}")
        return await client.call_tool(tool_name, arguments)

    async def close_all(self) -> None:
        for client in list(self.clients.values()):
            await client.close()
        self.clients.clear()
