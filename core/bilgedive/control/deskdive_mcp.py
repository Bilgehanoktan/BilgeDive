"""Gerçek lymvista/DeskDive v0.4.2 MCP sözleşmesine tam uyumlu masaüstü yürütücüsü.

Gerçek CLI komutu: `deskdive mcp` (stdio JSON-RPC 2.0)
Gerçek 6 MCP aracı:
  - desktop_observe(max_size?, monitor_id?, roi?, since_observation_id?)
  - desktop_act(action?, envelope?, post_action?, return_observation?, update?)
  - overlay_annotate(shapes, base_revision?, envelope?)
  - session_status()
  - session_resume()
  - session_stop()
"""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import json
import math
import shutil
import sys
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from bilgedive.control.lease_lock import DesktopLeaseLock
from bilgedive.control.win32_focus import get_foreground_snapshot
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


def resolve_deskdive_binary(workspace: Path | None = None) -> str | None:
    """Önce proje içi tools/deskdive/deskdive.exe, yoksa PATH içindeki deskdive binary'sini bulur."""
    base = workspace or Path.cwd()
    local_bin = base / "tools" / "deskdive" / ("deskdive.exe" if sys.platform == "win32" else "deskdive")
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("deskdive")


def get_foreground_window_info() -> tuple[str, str]:
    """Windows'ta ekran görüntüsü çekmeden ÖNCE aktif pencere başlığı ve süreç (.exe) adını okur."""
    if sys.platform != "win32":
        return "", ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""

        length = user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(max(length + 1, 256))
        user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
        title = title_buf.value

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if hproc:
                try:
                    exe_buf = ctypes.create_unicode_buffer(512)
                    size = ctypes.c_ulong(len(exe_buf))
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, exe_buf, ctypes.byref(size)):
                        proc_name = Path(exe_buf.value).name
                    else:
                        if psapi.GetModuleBaseNameW(hproc, None, exe_buf, len(exe_buf)):
                            proc_name = exe_buf.value
                finally:
                    kernel32.CloseHandle(hproc)
        return title, proc_name
    except Exception:
        return "", ""


_DESKDIVE_KEY_ALIASES: dict[str, str] = {
    "ctrl": "Control",
    "control": "Control",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Super",
    "meta": "Super",
    "super": "Super",
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
}


def _normalize_target(obj: dict[str, Any]) -> dict[str, Any]:
    if "target" in obj and isinstance(obj["target"], dict):
        return obj
    if "at" in obj and isinstance(obj["at"], dict):
        pt = obj.pop("at")
        obj["target"] = {"point": pt}
    elif "point" in obj and isinstance(obj["point"], dict):
        pt = obj.pop("point")
        obj["target"] = {"point": pt}
    elif "query" in obj and isinstance(obj["query"], str):
        q = obj.pop("query")
        obj["target"] = {"query": q}
    return obj


def normalize_desktop_act_args(raw_args: dict[str, Any]) -> dict[str, Any]:
    """Küçük LLM'lerin eski/kısa biçimlerini gerçek DeskDive v0.4.2 JSON şemasına dönüştürür."""
    args = dict(raw_args)
    act = args.get("action")
    if not isinstance(act, dict):
        return args

    act = dict(act)
    if "click" in act and isinstance(act["click"], dict):
        click = _normalize_target(dict(act["click"]))
        click.setdefault("button", "left")
        click.setdefault("count", 1)
        act["click"] = click
    elif "move" in act and isinstance(act["move"], dict):
        act["move"] = _normalize_target(dict(act["move"]))
    elif "scroll" in act and isinstance(act["scroll"], dict):
        scroll = _normalize_target(dict(act["scroll"]))
        scroll.setdefault("delta", -3)
        act["scroll"] = scroll
    elif "text" in act and isinstance(act["text"], dict):
        val = act["text"].get("value") or act["text"].get("text") or ""
        act["text"] = str(val)
    elif "key" in act and isinstance(act["key"], dict):
        key_obj = dict(act["key"])
        if "chord" not in key_obj:
            raw_combo = key_obj.pop("combo", None) or key_obj.pop("keys", None) or key_obj.pop("key", None)
            if isinstance(raw_combo, str):
                parts = [p.strip() for p in raw_combo.split("+") if p.strip()]
                key_obj["chord"] = [_DESKDIVE_KEY_ALIASES.get(p.lower(), p) for p in parts]
            elif isinstance(raw_combo, list):
                key_obj["chord"] = [_DESKDIVE_KEY_ALIASES.get(str(p).lower(), str(p)) for p in raw_combo]
        act["key"] = key_obj

    args["action"] = act
    return args


def compute_glide_waypoints(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    steps: int = 18,
) -> list[tuple[int, int]]:
    """Doğal smoothstep + hafif yay eğrisi ile ara imleç koordinatları üretir."""
    steps = max(2, steps)
    dx = end_x - start_x
    dy = end_y - start_y
    dist = math.hypot(dx, dy)
    if dist < 4.0:
        return [(end_x, end_y)]

    # Uzun hareketlerde hafif doğal yay (maksimum 24px sapma)
    arc = min(24.0, dist * 0.06)
    nx = -dy / dist
    ny = dx / dist

    points: list[tuple[int, int]] = []
    for i in range(1, steps + 1):
        t = i / steps
        ease = t * t * (3.0 - 2.0 * t)
        bend = math.sin(math.pi * t) * arc
        px = round(start_x + dx * ease + nx * bend)
        py = round(start_y + dy * ease + ny * bend)
        points.append((px, py))
    points[-1] = (end_x, end_y)
    return points


def _extract_pointer_target_point(args: dict[str, Any]) -> tuple[float, float] | None:
    """DeskDive desktop_act argümanlarından normalize [0..1] fare hedef koordinatını çıkarır."""
    act = args.get("action")
    if not isinstance(act, dict):
        return None
    for key in ("click", "move", "scroll"):
        sub = act.get(key)
        if isinstance(sub, dict):
            tgt = sub.get("target")
            if isinstance(tgt, dict) and isinstance(tgt.get("point"), dict):
                pt = tgt["point"]
                if "x" in pt and "y" in pt:
                    return float(pt["x"]), float(pt["y"])
    drag = act.get("drag")
    if isinstance(drag, dict):
        frm = drag.get("from")
        if isinstance(frm, dict) and isinstance(frm.get("point"), dict):
            pt = frm["point"]
            if "x" in pt and "y" in pt:
                return float(pt["x"]), float(pt["y"])
    return None


async def smooth_glide_cursor_normalized(
    norm_x: float,
    norm_y: float,
    duration_sec: float = 0.28,
    steps: int = 18,
) -> bool:
    """Windows'ta fare imlecini hedef [0..1] noktasına yumuşak ve görünür biçimde kaydırır."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        screen_w = int(user32.GetSystemMetrics(0))
        screen_h = int(user32.GetSystemMetrics(1))
        if screen_w <= 0 or screen_h <= 0:
            return False

        clamped_x = max(0.0, min(1.0, float(norm_x)))
        clamped_y = max(0.0, min(1.0, float(norm_y)))
        target_x = int(round(clamped_x * (screen_w - 1)))
        target_y = int(round(clamped_y * (screen_h - 1)))

        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return False

        waypoints = compute_glide_waypoints(int(pt.x), int(pt.y), target_x, target_y, steps=steps)
        step_delay = max(0.008, duration_sec / max(1, len(waypoints)))
        expected_x, expected_y = int(pt.x), int(pt.y)

        for wx, wy in waypoints:
            cur = wintypes.POINT()
            if user32.GetCursorPos(ctypes.byref(cur)):
                # Kullanıcı fiziksel fareyi alıp saptırdıysa kaydırmayı hemen bırak
                if math.hypot(int(cur.x) - expected_x, int(cur.y) - expected_y) > 45.0:
                    return False
            user32.SetCursorPos(wx, wy)
            expected_x, expected_y = wx, wy
            await asyncio.sleep(step_delay)
        return True
    except Exception:
        return False


class MCPProtocolError(RuntimeError):
    """MCP JSON-RPC 2.0 iletişim veya araç hatası."""


class DeskDiveMCPExecutor:
    """DeskDive v0.4.2 MCP sunucusu için gizlilik-öncelikli ve TTL kilitli yürütücü."""

    def __init__(
        self,
        command: list[str] | None = None,
        lease_lock: DesktopLeaseLock | None = None,
        policy_engine: PolicyEngine | None = None,
        request_timeout_sec: float = 15.0,
        max_size: tuple[int, int] | None = (800, 450),
        precheck_foreground: bool = True,
        animate_cursor: bool | None = None,
    ) -> None:
        if command is None:
            binary = resolve_deskdive_binary() or "deskdive"
            command = [binary, "mcp"]
        self.command = command
        self.lease_lock = lease_lock or DesktopLeaseLock(default_ttl_sec=10.0)
        self.policy_engine = policy_engine
        self.request_timeout_sec = request_timeout_sec
        self.max_size = max_size
        self.precheck_foreground = precheck_foreground
        self.animate_cursor = precheck_foreground if animate_cursor is None else animate_cursor

        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=50)
        self._rpc_id = 0
        self._io_lock = asyncio.Lock()
        self.last_envelope: dict[str, Any] | None = None
        self.last_observation_id: int | None = None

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

    async def start(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return

        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,  # 16 MB: yüksek çözünürlüklü JPEG JSON-RPC satırları için
        )
        stderr_stream = getattr(self._proc, "stderr", None)
        if stderr_stream is not None and hasattr(stderr_stream, "readline"):
            self._stderr_task = asyncio.create_task(self._drain_stderr(stderr_stream))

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

    async def observe(self) -> Observation:
        # 1. Ekran görüntüsü çekmeden ÖNCE yerel gizlilik kontrolü (Win32)
        if self.policy_engine is not None:
            if self.policy_engine.global_privacy_mode:
                return Observation(active_window="", process_name="", privacy_blocked=True)
            if self.precheck_foreground:
                fg_title, fg_proc = get_foreground_window_info()
                if fg_title or fg_proc:
                    pre_obs = Observation(active_window=fg_title, process_name=fg_proc)
                    blocked, _ = self.policy_engine.is_privacy_blocked(pre_obs)
                    if blocked:
                        pre_obs.privacy_blocked = True
                        return pre_obs

        args: dict[str, Any] = {}
        if self.max_size is not None:
            args["max_size"] = [int(self.max_size[0]), int(self.max_size[1])]

        raw = await self.call_tool("deskdive.desktop_observe", args)

        active_info = raw.get("active_window")
        if isinstance(active_info, dict):
            active_window = str(active_info.get("title") or "")
            process_name = str(active_info.get("process_name") or active_info.get("app") or "")
        else:
            active_window = str(active_info or raw.get("title") or "")
            process_name = str(raw.get("process_name") or raw.get("app") or "")

        if self.precheck_foreground and not process_name.lower().endswith(".exe"):
            _, fg_proc = get_foreground_window_info()
            if fg_proc:
                process_name = fg_proc

        if isinstance(raw.get("envelope"), dict):
            self.last_envelope = raw["envelope"]
            obs_id = raw["envelope"].get("observation_id")
            if isinstance(obs_id, int):
                self.last_observation_id = obs_id

        obs = Observation(active_window=active_window, process_name=process_name)

        # 2. DeskDive dönüşü sonrası ikinci gizlilik kontrolü ve maskeleme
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

    async def _execute_calculator_expression(
        self,
        expr: str,
        holder_id: str | None = None,
    ) -> dict[str, Any]:
        """UWP CalculatorApp.exe Unicode metin enjeksiyonunu yoksaydığı için fiziksel tuş dizisi gönderir."""
        cleaned = (
            expr.replace("×", "*")
            .replace("x", "*")
            .replace("X", "*")
            .replace("÷", "/")
            .replace(",", ".")
            .replace(" ", "")
            .strip()
        )
        allowed = set("0123456789+-*/.=()%")
        keys = [ch for ch in cleaned if ch in allowed]
        if not keys:
            return {"ok": False, "result": None, "error": f"Geçerli hesap ifadesi bulunamadı: {expr!r}"}
        if any(op in keys for op in "+-*/") and keys[-1] != "=":
            keys.append("=")

        last_res: dict[str, Any] = {}
        sent_keys: list[str] = []
        for ch in keys:
            # Her tuş öncesi taze envelope ve gizlilik kontrolü al
            obs = await self.observe()
            if obs.privacy_blocked:
                return {
                    "ok": False,
                    "result": None,
                    "error": "privacy_blocked: Gizlilik korumalı pencere/mod tespit edildi; hesap makinesi girişi iptal edildi.",
                    "cancelled": True,
                    "reason": "privacy_blocked",
                }
            if holder_id:
                await self.lease_lock.renew(holder_id)
            step_args: dict[str, Any] = {"action": {"key": {"chord": [ch]}}}
            if self.last_envelope:
                step_args["envelope"] = self.last_envelope
            last_res = await self.call_tool("deskdive.desktop_act", step_args)
            sent_keys.append(ch)
        return {"ok": True, "result": {"sent_keys": sent_keys, "last": last_res}, "error": None}

    async def execute(self, action: ProposedAction) -> dict[str, Any]:
        holder_id = f"exec-{uuid.uuid4().hex[:8]}"
        args = dict(action.args)
        mcp_name = action.tool.removeprefix("deskdive.")
        if mcp_name == "desktop_act":
            args = normalize_desktop_act_args(args)
            fg = get_foreground_snapshot() if self.precheck_foreground else None
            is_calc = bool(fg and "calc" in fg.effective_app.lower())
            if is_calc and isinstance(args.get("action"), dict):
                act = args["action"]
                if isinstance(act.get("text"), str) and act["text"].strip():
                    async with self.lease_lock.hold(holder_id=holder_id, wait_timeout_sec=2.0):
                        try:
                            return await self._execute_calculator_expression(act["text"], holder_id=holder_id)
                        except Exception as exc:
                            return {"ok": False, "result": None, "error": str(exc)}
                if isinstance(act.get("key"), dict) and act["key"].get("chord") == ["Return"]:
                    act["key"] = {"chord": ["="]}
        if mcp_name in {"desktop_act", "overlay_annotate"} and "envelope" not in args and self.last_envelope:
            args["envelope"] = self.last_envelope

        async with self.lease_lock.hold(holder_id=holder_id, wait_timeout_sec=2.0):
            try:
                if mcp_name == "desktop_act" and self.animate_cursor:
                    pt = _extract_pointer_target_point(args)
                    if pt is not None:
                        moved = await smooth_glide_cursor_normalized(pt[0], pt[1])
                        if not moved:
                            return {
                                "ok": False,
                                "result": None,
                                "error": "user_takeover: Kullanıcı fare kontrolünü devraldı; tıklama iptal edildi.",
                                "cancelled": True,
                                "reason": "user_takeover",
                            }
                result = await self.call_tool(action.tool, args)
                return {"ok": True, "result": result, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}

    async def session_status(self) -> dict[str, Any]:
        return await self.call_tool("deskdive.session_status", {})

    async def resume_session(self) -> dict[str, Any] | None:
        if self._proc is not None and self._proc.returncode is None:
            try:
                return await asyncio.wait_for(self.call_tool("deskdive.session_resume", {}), timeout=2.0)
            except Exception:
                return None
        return None

    async def _force_terminate_process(self) -> None:
        """Askıda kalan DeskDive alt sürecini kilide takılmadan güvenli biçimde sonlandırır."""
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            try:
                await self._stderr_task
            except (asyncio.CancelledError, Exception):
                pass
            self._stderr_task = None
        proc = self._proc
        self._proc = None
        self.last_envelope = None
        self.last_observation_id = None
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=0.5)
            except (TimeoutError, Exception):
                try:
                    proc.kill()
                except Exception:
                    pass

    async def emergency_stop_session(self) -> None:
        await self.lease_lock.force_release()
        if self._proc is None or self._proc.returncode is not None:
            return
        # _io_lock askıda bir readline tarafından tutuluyorsa uzun beklemeden fallback'e geç
        stop_timeout = 0.35 if self._io_lock.locked() else 1.0
        try:
            await asyncio.wait_for(self.call_tool("deskdive.session_stop", {}), timeout=stop_timeout)
        except Exception:
            await self._force_terminate_process()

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

        merged: dict[str, Any] = {}
        content = response.get("content", [])
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type == "text":
                    text = item.get("text", "")
                    try:
                        parsed = json.loads(text)
                        if isinstance(parsed, dict):
                            merged.update(parsed)
                        else:
                            merged["value"] = parsed
                    except json.JSONDecodeError:
                        merged["text"] = text
                elif item_type == "image" and item.get("data"):
                    merged["screenshot_b64"] = item["data"]
                    merged["mime_type"] = item.get("mimeType", "image/jpeg")

        if merged:
            return merged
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
