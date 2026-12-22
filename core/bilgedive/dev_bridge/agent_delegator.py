"""Dış CLI kodlama ajanlarına (Codex, Claude Code, Gemini CLI, Aider) görev delegasyon köprüsü."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bilgedive.core.models import Observation, PolicyVerdict, ProposedAction
from bilgedive.safety.policy_engine import PolicyEngine

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass(slots=True)
class WorkerSpec:
    name: str
    command: str
    args_template: tuple[str, ...]
    enabled: bool = True


DEFAULT_WORKERS: dict[str, WorkerSpec] = {
    "codex": WorkerSpec("codex", "codex", ("exec", "{prompt}")),
    "claude_code": WorkerSpec("claude_code", "claude", ("-p", "{prompt}")),
    "gemini_cli": WorkerSpec("gemini_cli", "gemini", ("-p", "{prompt}")),
    "aider": WorkerSpec("aider", "aider", ("--message", "{prompt}")),
}


class AgentDelegator:
    """Sistemde kurulu dış kodlama ajanlarını keşfeder ve PolicyEngine onaylı görev devreder."""

    def __init__(
        self,
        workspace: str | Path,
        policy: PolicyEngine,
        workers: dict[str, WorkerSpec] | None = None,
    ) -> None:
        self.workspace = Path(workspace).resolve()
        self.policy = policy
        self.workers = workers or dict(DEFAULT_WORKERS)

    def discover_available(self) -> dict[str, str | None]:
        """Hangi dış CLI ajanlarının bu bilgisayarda kurulu olduğunu döndürür."""
        return {
            name: shutil.which(spec.command)
            for name, spec in self.workers.items()
            if spec.enabled
        }

    async def delegate(
        self,
        worker_name: str,
        prompt: str,
        timeout_sec: float = 180.0,
        actor_obs: Observation | None = None,
        *,
        pre_approved: bool = False,
    ) -> dict[str, Any]:
        if worker_name not in self.workers:
            return {"ok": False, "error": f"Tanımsız dış ajan: {worker_name}"}

        spec = self.workers[worker_name]
        if not spec.enabled:
            return {"ok": False, "error": f"Dış ajan pasif: {worker_name}"}

        binary = shutil.which(spec.command)
        if not binary:
            return {"ok": False, "error": f"Kurulu değil: {spec.command}"}

        if not pre_approved:
            obs = actor_obs or Observation(active_window="BilgeDive Delegator", process_name="windowsterminal.exe")
            action = ProposedAction(
                tool="dev.delegate_agent",
                args={"worker": worker_name, "command": spec.command, "prompt": prompt},
                model_route="dev_bridge",
            )
            decision = self.policy.evaluate(action, obs)
            if decision.verdict == PolicyVerdict.DENY:
                return {"ok": False, "error": f"POLICY_DENIED: {decision.reason}"}
            if decision.verdict == PolicyVerdict.REQUIRE_APPROVAL:
                if not await self.policy.request_approval(action, decision):
                    return {"ok": False, "error": "APPROVAL_REJECTED"}

        cmd = [binary] + [arg.format(prompt=prompt) for arg in spec.args_template]
        env = dict(os.environ)
        if worker_name == "gemini_cli":
            env.setdefault("GEMINI_CLI_TRUST_WORKSPACE", "true")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(self.workspace),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except TimeoutError:
            proc.kill()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except TimeoutError:
                pass
            err_msg = f"TIMEOUT: Dış ajan {timeout_sec:.1f}s içinde tamamlanmadı."
            return {
                "ok": False,
                "worker": worker_name,
                "returncode": -3,
                "stdout": "",
                "stderr": err_msg,
                "result": None,
                "error": err_msg,
            }

        returncode = proc.returncode if proc.returncode is not None else -1
        clean_out = _ANSI_RE.sub("", stdout_b.decode("utf-8", errors="replace")).strip()
        clean_err = _ANSI_RE.sub("", stderr_b.decode("utf-8", errors="replace")).strip()
        ok = returncode == 0
        err_text = None if ok else (clean_err[:1000] or clean_out[:500] or f"Dış ajan hata kodu: {returncode}")
        return {
            "ok": ok,
            "worker": worker_name,
            "returncode": returncode,
            "stdout": clean_out,
            "stderr": clean_err,
            "result": {"worker": worker_name, "returncode": returncode, "stdout": clean_out[:4000]} if ok else None,
            "error": err_text,
        }
