"""Dış CLI kodlama ajanlarına (Codex, Claude Code, Gemini CLI, Aider) görev delegasyon köprüsü."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bilgedive.core.models import Observation, PolicyVerdict, ProposedAction
from bilgedive.safety.policy_engine import PolicyEngine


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
    "aider": WorkerSpec("aider", "aider", ("--message", "{prompt}", "--yes-always")),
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
    ) -> dict[str, Any]:
        if worker_name not in self.workers:
            return {"ok": False, "error": f"Tanımsız dış ajan: {worker_name}"}

        spec = self.workers[worker_name]
        if not spec.enabled:
            return {"ok": False, "error": f"Dış ajan pasif: {worker_name}"}

        binary = shutil.which(spec.command)
        if not binary:
            return {"ok": False, "error": f"Kurulu değil: {spec.command}"}

        obs = actor_obs or Observation(active_window="BilgeDive Delegator", process_name="windowsterminal.exe")
        action = ProposedAction(
            tool="dev.delegate_agent",
            args={"worker": worker_name, "command": spec.command, "prompt_preview": prompt[:160]},
            model_route="dev_bridge",
        )
        decision = self.policy.evaluate(action, obs)
        if decision.verdict == PolicyVerdict.DENY:
            return {"ok": False, "error": f"POLICY_DENIED: {decision.reason}"}
        if decision.verdict == PolicyVerdict.REQUIRE_APPROVAL:
            if not await self.policy.request_approval(action, decision):
                return {"ok": False, "error": "APPROVAL_REJECTED"}

        cmd = [binary] + [arg.format(prompt=prompt) for arg in spec.args_template]
        proc = subprocess.run(
            cmd,
            cwd=str(self.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "worker": worker_name,
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
