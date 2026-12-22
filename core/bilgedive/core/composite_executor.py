"""DeskDive (masaüstü) + DevBridge (kod/terminal) + GitHubBridge + AgentDelegator birleşik yürütücüsü."""

from __future__ import annotations

from dataclasses import asdict
import asyncio
import os
from pathlib import Path
from typing import Any

import httpx

from bilgedive.control.deskdive_mcp import DeskDiveMCPExecutor, get_foreground_window_info
from bilgedive.core.models import Observation, ProposedAction
from bilgedive.dev_bridge.agent_delegator import AgentDelegator
from bilgedive.dev_bridge.dev_tools import DevBridge
from bilgedive.dev_bridge.excel_inspector import inspect_active_excel
from bilgedive.dev_bridge.github_bridge import GitHubBridge
from bilgedive.safety.policy_engine import PolicyEngine


class CompositeExecutor:
    """Orkestratörün tüm masaüstü, geliştirme, GitHub ve dış ajan araçlarını tek kapıdan çalıştırır."""

    supports_pre_approved: bool = True

    def __init__(
        self,
        workspace: str | Path,
        policy: PolicyEngine,
        deskdive: DeskDiveMCPExecutor | None = None,
    ) -> None:
        self.workspace = Path(workspace).resolve()
        self.policy = policy
        self.deskdive = deskdive
        self.dev = DevBridge(workspace=self.workspace, policy=policy)
        self.github = GitHubBridge(repo_path=self.workspace)
        self.delegator = AgentDelegator(workspace=self.workspace, policy=policy)
        self._deskdive_ready = False
        self.deskdive_error: str | None = None
        self._last_screenshot_b64: str | None = None

    @property
    def is_deskdive_ready(self) -> bool:
        return self._deskdive_ready

    async def start(self) -> None:
        self.deskdive_error = None
        if self.deskdive is not None:
            try:
                await self.deskdive.start()
                self._deskdive_ready = True
            except Exception as exc:
                self._deskdive_ready = False
                self.deskdive_error = str(exc)

    async def close(self) -> None:
        if self.deskdive is not None:
            await self.deskdive.close()
        self._deskdive_ready = False

    async def observe(self) -> Observation:
        # 1. Önce gizlilik modunu ve Win32 aktif pencereyi kontrol et
        if self.policy.global_privacy_mode:
            return Observation(active_window="", process_name="", privacy_blocked=True)

        fg_title, fg_proc = get_foreground_window_info()
        pre_obs = Observation(active_window=fg_title, process_name=fg_proc)
        blocked, _ = self.policy.is_privacy_blocked(pre_obs)
        if blocked:
            pre_obs.privacy_blocked = True
            return pre_obs

        # 2. DeskDive hazırsa canlı gözlem al; paused/hatalıysa Win32 yedeğiyle devam et (çökme yok)
        if self.deskdive is not None and self._deskdive_ready:
            try:
                obs = await self.deskdive.observe()
                if obs.screenshot_b64:
                    self._last_screenshot_b64 = obs.screenshot_b64
                # Ekran görüntüsü varsa ve gerçek UIA ağacı yoksa obs.uia_tree alanını boş bırak;
                # böylece HybridModelRouter saf görsel sorularda yerel Vision'ı, eylem/kodda 7B'yi seçer.
                if obs.uia_tree is None and not obs.screenshot_b64:
                    obs.uia_tree = {
                        "active_window": obs.active_window,
                        "process_name": obs.process_name,
                        "workspace": str(self.workspace),
                        "deskdive_ready": True,
                    }
                return obs
            except Exception as exc:
                return Observation(
                    active_window=fg_title,
                    process_name=fg_proc,
                    uia_tree={
                        "active_window": fg_title,
                        "process_name": fg_proc,
                        "workspace": str(self.workspace),
                        "deskdive_note": str(exc),
                    },
                )

        return Observation(
            active_window=fg_title,
            process_name=fg_proc,
            uia_tree={
                "active_window": fg_title,
                "process_name": fg_proc,
                "workspace": str(self.workspace),
                "deskdive_ready": False,
            },
        )

    async def execute(self, action: ProposedAction, *, pre_approved: bool = False) -> dict[str, Any]:
        tool = action.tool
        args = action.args

        # Masaüstü araçları (DeskDive MCP)
        if tool.startswith("deskdive."):
            if self.deskdive is None or not self._deskdive_ready:
                detail = f" ({self.deskdive_error})" if self.deskdive_error else ""
                return {"ok": False, "result": None, "error": f"DeskDive MCP aktif değil{detail}."}
            return await self.deskdive.execute(action)

        # GitHub araçları
        if tool in {"dev.git_status", "github.repo_info"}:
            st = self.github.status()
            return {"ok": True, "result": asdict(st), "error": None}
        if tool == "github.list_issues":
            try:
                items = self.github.list_issues(limit=int(args.get("limit", 10)))
                return {"ok": True, "result": items, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}
        if tool == "github.list_prs":
            try:
                items = self.github.list_prs(limit=int(args.get("limit", 10)))
                return {"ok": True, "result": items, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}

        # Ekran görüntüsünü yerel Vision modeliyle salt-okunur analiz et
        if tool == "desktop.describe_screen":
            question = str(args.get("question") or "Bu ekranda ne görünüyor? Kısa ve net Türkçe özetle.")
            shot = self._last_screenshot_b64
            if not shot and self.deskdive is not None and self._deskdive_ready:
                try:
                    fresh = await self.deskdive.observe()
                    shot = fresh.screenshot_b64
                except Exception:
                    shot = None
            if not shot:
                return {"ok": False, "result": None, "error": "Ekran görüntüsü alınamadı."}
            ollama_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
            try:
                async with httpx.AsyncClient(timeout=45.0) as client:
                    resp = await client.post(
                        f"{ollama_url}/api/chat",
                        json={
                            "model": "qwen2.5vl:3b",
                            "stream": False,
                            "options": {"num_ctx": 2048, "temperature": 0.0},
                            "messages": [
                                {"role": "user", "content": question, "images": [shot]},
                            ],
                        },
                    )
                    resp.raise_for_status()
                    desc = str(resp.json().get("message", {}).get("content", "")).strip()
                    return {"ok": True, "result": {"description": desc}, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": f"Vision okuma hatası: {exc}"}

        # Açık Excel çalışma kitabı salt-okunur denetleyicisi
        if tool == "desktop.inspect_active_excel":
            try:
                title = str(args.get("active_window", "")) or get_foreground_window_info()[0]
                report = await asyncio.to_thread(inspect_active_excel, title)
                if not report.get("ok"):
                    return {"ok": False, "result": None, "error": report.get("error")}
                compact = {
                    "workbook_name": report["workbook_name"],
                    "sheet_names": report["sheet_names"],
                    "formula_errors": report["formula_errors"],
                    "cross_sheet_mismatches": report["cross_sheet_mismatches"],
                    "sheets_summary": report["sheets_summary"],
                    "cross_references_count": report["cross_references_count"],
                }
                return {"ok": True, "result": compact, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}

        # Geliştirme araçları (DevBridge)
        if tool == "dev.read_file":
            try:
                if "path" not in args or not str(args["path"]).strip():
                    return {"ok": False, "result": None, "error": "Eksik parametre: path"}
                content = self.dev.read_file(str(args["path"]))
                return {"ok": True, "result": {"content": content}, "error": None}
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}
        if tool == "dev.write_file":
            if "path" not in args or not str(args["path"]).strip():
                return {"ok": False, "result": None, "error": "Eksik parametre: path"}
            try:
                return await self.dev.write_file(
                    str(args["path"]),
                    str(args.get("content", "")),
                    pre_approved=pre_approved,
                )
            except Exception as exc:
                return {"ok": False, "result": None, "error": str(exc)}
        if tool in {"dev.run_command", "dev.run_tests"}:
            res = await self.dev.run_command(
                str(args.get("command", "")),
                tool_name=tool,
                pre_approved=pre_approved,
            )
            return {
                "ok": res.ok,
                "result": {"returncode": res.returncode, "stdout": res.stdout[:4000]},
                "error": res.stderr[:1000] if not res.ok else None,
            }

        # Dış ajan delegasyonu
        if tool == "dev.delegate_agent":
            return await self.delegator.delegate(
                worker_name=str(args.get("worker", "gemini_cli")),
                prompt=str(args.get("prompt", "")),
                pre_approved=pre_approved,
            )

        return {"ok": False, "result": None, "error": f"Bilinmeyen araç: {tool}"}
