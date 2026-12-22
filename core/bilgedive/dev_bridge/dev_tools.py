"""BilgeDive kontrollü geliştirme araçları (dosya, test, PowerShell, Git) — workspace sınırı korumalı."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bilgedive.core.models import Observation, PolicyVerdict, ProposedAction
from bilgedive.safety.policy_engine import PolicyEngine


class WorkspaceBoundaryError(PermissionError):
    """Yetkili çalışma alanı dışına erişim denemesi."""


@dataclass(slots=True)
class CommandResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str


class DevBridge:
    """BilgeDive'ın kendi geliştirme işlerini güvenle yürütmesini sağlayan köprü."""

    def __init__(self, workspace: str | Path, policy: PolicyEngine) -> None:
        self.workspace = Path(workspace).resolve()
        self.policy = policy

    def _safe_path(self, rel_or_abs: str | Path) -> Path:
        candidate = Path(rel_or_abs)
        target = (self.workspace / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
        try:
            target.relative_to(self.workspace)
        except ValueError as exc:
            raise WorkspaceBoundaryError(
                f"Çalışma alanı dışına erişim engellendi: {target}"
            ) from exc
        return target

    def read_file(self, path: str | Path, max_chars: int = 32000) -> str:
        target = self._safe_path(path)
        text = target.read_text(encoding="utf-8", errors="replace")
        return text[:max_chars]

    async def write_file(
        self,
        path: str | Path,
        content: str,
        actor_obs: Observation | None = None,
        *,
        pre_approved: bool = False,
    ) -> dict[str, Any]:
        target = self._safe_path(path)
        if not pre_approved:
            obs = actor_obs or Observation(active_window="BilgeDive DevBridge", process_name="code.exe")
            action = ProposedAction(
                tool="dev.write_file",
                args={"path": str(target), "bytes": len(content.encode("utf-8"))},
                model_route="dev_bridge",
            )
            decision = self.policy.evaluate(action, obs)
            if decision.verdict == PolicyVerdict.DENY:
                return {"ok": False, "error": f"POLICY_DENIED: {decision.reason}"}
            if decision.verdict == PolicyVerdict.REQUIRE_APPROVAL:
                if not await self.policy.request_approval(action, decision):
                    return {"ok": False, "error": "APPROVAL_REJECTED"}

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(target), "bytes": len(content.encode("utf-8"))}

    def _build_subprocess_env(self) -> dict[str, str]:
        env = dict(os.environ)
        extra_dirs: list[Path] = [
            self.workspace / ".venv" / ("Scripts" if sys.platform == "win32" else "bin"),
            Path(sys.executable).resolve().parent,
        ]
        current_path = env.get("PATH", "")
        existing = {p.lower() for p in current_path.split(os.pathsep) if p}
        prefix: list[str] = []
        for d in extra_dirs:
            if d.is_dir():
                d_str = str(d)
                if d_str.lower() not in existing:
                    prefix.append(d_str)
                    existing.add(d_str.lower())
        if prefix:
            env["PATH"] = os.pathsep.join(prefix) + (os.pathsep + current_path if current_path else "")
        return env

    async def run_command(
        self,
        command: str,
        tool_name: str = "dev.run_command",
        timeout_sec: float = 60.0,
        actor_obs: Observation | None = None,
        *,
        pre_approved: bool = False,
    ) -> CommandResult:
        if not pre_approved:
            obs = actor_obs or Observation(active_window="BilgeDive DevBridge", process_name="windowsterminal.exe")
            action = ProposedAction(tool=tool_name, args={"command": command}, model_route="dev_bridge")
            decision = self.policy.evaluate(action, obs)

            if decision.verdict == PolicyVerdict.DENY:
                return CommandResult(ok=False, returncode=-1, stdout="", stderr=f"POLICY_DENIED: {decision.reason}")
            if decision.verdict == PolicyVerdict.REQUIRE_APPROVAL:
                if not await self.policy.request_approval(action, decision):
                    return CommandResult(ok=False, returncode=-2, stdout="", stderr="APPROVAL_REJECTED")

        shell_exe = "powershell"
        if sys.platform != "win32":
            shell_exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"

        ps_command = command
        if sys.platform == "win32":
            ps_command = (
                "$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
                + command
            )

        try:
            proc = await asyncio.create_subprocess_exec(
                shell_exe,
                "-NoProfile",
                "-Command",
                ps_command,
                cwd=str(self.workspace),
                env=self._build_subprocess_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            return CommandResult(ok=False, returncode=-4, stdout="", stderr=f"SHELL_NOT_FOUND: {exc}")

        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except TimeoutError:
            proc.kill()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except TimeoutError:
                pass
            return CommandResult(
                ok=False,
                returncode=-3,
                stdout="",
                stderr=f"TIMEOUT: Komut {timeout_sec:.1f}s içinde tamamlanmadı.",
            )

        returncode = proc.returncode if proc.returncode is not None else -1
        return CommandResult(
            ok=returncode == 0,
            returncode=returncode,
            stdout=stdout_b.decode("utf-8", errors="replace"),
            stderr=stderr_b.decode("utf-8", errors="replace"),
        )
