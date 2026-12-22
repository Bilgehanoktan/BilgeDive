"""DeskDive (masaüstü) + DevBridge (kod/terminal) + GitHubBridge + AgentDelegator birleşik yürütücüsü."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx

from bilgedive.control.deskdive_mcp import DeskDiveMCPExecutor, get_foreground_window_info
from bilgedive.control.win32_focus import (
    ForegroundSnapshot,
    focus_window_by_hwnd,
    get_foreground_snapshot,
    is_blank_document_title,
    list_visible_windows,
    read_foreground_uia,
)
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

    async def verify_foreground_state(self, hwnd: int | None = None) -> ForegroundSnapshot:
        return await asyncio.to_thread(read_foreground_uia, hwnd)

    async def observe(self) -> Observation:
        # 1. Önce gizlilik modunu ve Win32 aktif pencere + gerçek UWP uygulamasını kontrol et
        if self.policy.global_privacy_mode:
            return Observation(active_window="", process_name="", privacy_blocked=True)

        snap = get_foreground_snapshot()
        fg_title = snap.title
        fg_proc = snap.process_name
        if not fg_title and not fg_proc:
            fg_title, fg_proc = get_foreground_window_info()
        real_app = snap.real_app_name or fg_proc

        pre_obs = Observation(
            active_window=fg_title,
            process_name=fg_proc,
            hwnd=snap.hwnd,
            real_app_name=real_app,
        )
        blocked, _ = self.policy.is_privacy_blocked(pre_obs)
        if blocked:
            pre_obs.privacy_blocked = True
            return pre_obs

        # 2. DeskDive hazırsa canlı gözlem al; paused/hatalıysa Win32 yedeğiyle devam et (çökme yok)
        if self.deskdive is not None and self._deskdive_ready:
            try:
                obs = await self.deskdive.observe()
                obs.hwnd = snap.hwnd
                obs.real_app_name = real_app or obs.process_name
                if obs.screenshot_b64:
                    self._last_screenshot_b64 = obs.screenshot_b64

                # Hesap Makinesi, Not Defteri veya Dosya Gezgini odaktaysa gerçek UIA durumunu ekle
                app_l = (obs.real_app_name or obs.process_name).lower()
                if snap.hwnd and any(k in app_l for k in ("calc", "notepad", "explorer")):
                    uia_snap = await asyncio.to_thread(read_foreground_uia, snap.hwnd)
                    obs.focused_control = uia_snap.focused_control
                    obs.active_tab = uia_snap.active_tab
                    obs.uia_tree = {
                        "hwnd": uia_snap.hwnd,
                        "title": uia_snap.title,
                        "real_app_name": uia_snap.effective_app,
                        "focused_control": uia_snap.focused_control,
                        "focused_control_type": uia_snap.focused_control_type,
                        "active_tab": uia_snap.active_tab,
                        "calculator_result": uia_snap.calculator_result,
                        "editor_text": uia_snap.editor_text[:400],
                        "explorer_location": uia_snap.explorer_location,
                    }
                elif obs.uia_tree is None and not obs.screenshot_b64:
                    obs.uia_tree = {
                        "active_window": obs.active_window,
                        "process_name": obs.process_name,
                        "real_app_name": obs.real_app_name,
                        "workspace": str(self.workspace),
                        "deskdive_ready": True,
                    }
                return obs
            except Exception as exc:
                return Observation(
                    active_window=fg_title,
                    process_name=fg_proc,
                    hwnd=snap.hwnd,
                    real_app_name=real_app,
                    uia_tree={
                        "active_window": fg_title,
                        "process_name": fg_proc,
                        "real_app_name": real_app,
                        "workspace": str(self.workspace),
                        "deskdive_note": str(exc),
                    },
                )

        return Observation(
            active_window=fg_title,
            process_name=fg_proc,
            hwnd=snap.hwnd,
            real_app_name=real_app,
            uia_tree={
                "active_window": fg_title,
                "process_name": fg_proc,
                "real_app_name": real_app,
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

        # Odaklanan pencere ve UIA durumunu salt-okunur denetle
        if tool == "desktop.inspect_foreground_ui":
            snap = await asyncio.to_thread(read_foreground_uia)
            query = str(args.get("window_filter", "")).strip()
            wins = list_visible_windows(query) if query else list_visible_windows()[:12]
            return {
                "ok": True,
                "result": {"foreground": snap.to_safe_dict(), "visible_windows": wins},
                "error": None,
            }

        # Dosya Gezgini'nde doğrudan doğrulanmış klasör aç (İndirilenler, Masaüstü, Belgeler veya tam yol)
        if tool == "desktop.open_folder":
            raw_folder = str(args.get("folder") or args.get("path") or "").strip()
            home = Path.home()
            known = {
                "downloads": home / "Downloads",
                "indirilenler": home / "Downloads",
                "desktop": home / "Desktop",
                "masaüstü": home / "Desktop",
                "masaustu": home / "Desktop",
                "documents": home / "Documents",
                "belgeler": home / "Documents",
            }
            key = raw_folder.replace("İ", "i").replace("I", "ı").lower()
            target_dir = known.get(key) or (Path(raw_folder) if raw_folder else home / "Downloads")
            if not target_dir.is_dir():
                return {"ok": False, "result": None, "error": f"Klasör bulunamadı: {target_dir}"}
            if sys.platform == "win32":
                subprocess.Popen(["explorer.exe", str(target_dir)])
                await asyncio.sleep(1.0)
                snap = await asyncio.to_thread(read_foreground_uia)
                loc = (
                    (snap.explorer_location or snap.title)
                    .replace("İ", "i")
                    .replace("I", "ı")
                    .lower()
                    .replace("\u0307", "")
                )
                key_norm = key.replace("\u0307", "")
                matched = any(
                    tok in loc
                    for tok in (
                        target_dir.name.lower(),
                        key_norm,
                        "indirilenler" if target_dir.name.lower() == "downloads" else "",
                    )
                    if tok
                )
                return {
                    "ok": matched,
                    "result": {
                        "path": str(target_dir),
                        "hwnd": snap.hwnd,
                        "title": snap.title,
                        "explorer_location": snap.explorer_location,
                        "verified": matched,
                    },
                    "error": None if matched else f"Dosya Gezgini hedef konumda doğrulanamadı (aktif: {snap.title!r}).",
                }
            return {"ok": True, "result": {"path": str(target_dir), "verified": True}, "error": None}

        # Yeni ve gerçekten BOŞ bir Not Defteri penceresi/sekmesi aç ve doğrula (mevcut dosyaya yazmayı önler)
        if tool == "desktop.open_blank_notepad":
            if sys.platform != "win32":
                return {"ok": True, "result": {"title": "Adsız", "verified_blank": True}, "error": None}
            before_hwnds = {w["hwnd"] for w in list_visible_windows("not defteri") + list_visible_windows("notepad")}
            # Windows 11 Notepad'de yeni boş pencere veya sekme açmak için doğrudan notepad.exe başlat
            subprocess.Popen(["notepad.exe"])
            await asyncio.sleep(1.0)
            snap = await asyncio.to_thread(read_foreground_uia)
            if not ("notepad" in snap.effective_app.lower() and is_blank_document_title(snap.title, snap.active_tab)):
                # Eğer mevcut Notepad penceresi öne geldiyse yeni boş sekme aç (Ctrl+N) ve yeniden doğrula
                np_wins = [w for w in list_visible_windows() if "notepad" in w["real_app_name"].lower()]
                target_hwnd = next((w["hwnd"] for w in np_wins if w["hwnd"] not in before_hwnds), None)
                if target_hwnd is None and np_wins:
                    target_hwnd = np_wins[0]["hwnd"]
                if target_hwnd:
                    focus_window_by_hwnd(target_hwnd)
                    await asyncio.sleep(0.2)
                    if self.deskdive is not None and self._deskdive_ready:
                        await self.deskdive.observe()
                        await self.deskdive.execute(
                            ProposedAction(
                                tool="deskdive.desktop_act",
                                args={"action": {"key": {"chord": ["Control", "n"]}}},
                                model_route="composite_helper",
                            )
                        )
                        await asyncio.sleep(0.4)
                    snap = await asyncio.to_thread(read_foreground_uia)
            is_blank = (
                "notepad" in snap.effective_app.lower()
                and is_blank_document_title(snap.title, snap.active_tab)
                and not snap.editor_text.strip()
            )
            return {
                "ok": is_blank,
                "result": {
                    "hwnd": snap.hwnd,
                    "title": snap.title,
                    "active_tab": snap.active_tab,
                    "real_app_name": snap.effective_app,
                    "verified_blank": is_blank,
                },
                "error": None
                if is_blank
                else f"Boş Not Defteri belgesi doğrulanamadı (aktif pencere: {snap.title!r}, sekme: {snap.active_tab!r}).",
            }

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
