"""BilgeDive komut satırı (CLI) giriş noktası: doctor ve canlı smoke testi."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

from bilgedive import __version__
from bilgedive.control.deskdive_mcp import DeskDiveMCPExecutor, resolve_deskdive_binary
from bilgedive.dev_bridge.agent_delegator import AgentDelegator
from bilgedive.dev_bridge.github_bridge import GitHubBridge
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine


def _ollama_models() -> list[str]:
    if not shutil.which("ollama"):
        return []
    try:
        res = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            return []
        lines = [ln.strip() for ln in res.stdout.splitlines()[1:] if ln.strip()]
        return [ln.split()[0] for ln in lines]
    except Exception:
        return []


def cmd_doctor(workspace: Path) -> int:
    gh_status = GitHubBridge(workspace).status()
    deskdive_bin = resolve_deskdive_binary(workspace)
    delegator = AgentDelegator(workspace=workspace, policy=PolicyEngine(PolicyConfig()))

    def _has_module(mod_name: str) -> bool:
        try:
            __import__(mod_name)
            return True
        except Exception:
            return False

    report = {
        "bilgedive_version": __version__,
        "workspace": str(workspace),
        "tools": {
            "ollama": bool(shutil.which("ollama")),
            "git": bool(shutil.which("git")),
            "gh": bool(shutil.which("gh")),
            "node": bool(shutil.which("node")),
            "npx": bool(shutil.which("npx")),
            "deskdive": bool(deskdive_bin),
        },
        "runtime_modules": {
            "PySide6": _has_module("PySide6"),
            "qasync": _has_module("qasync"),
            "fastapi": _has_module("fastapi"),
            "faster_whisper": _has_module("faster_whisper"),
            "sounddevice": _has_module("sounddevice"),
        },
        "external_agents": delegator.discover_available(),
        "deskdive_path": deskdive_bin,
        "ollama_models": _ollama_models(),
        "git": {
            "is_repo": gh_status.is_git_repo,
            "branch": gh_status.branch,
            "dirty": gh_status.dirty,
            "remotes": gh_status.remotes or [],
        },
        "github_cli": {
            "installed": gh_status.gh_installed,
            "authenticated": gh_status.gh_authenticated,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


async def _run_live_smoke(workspace: Path) -> int:
    deskdive_bin = resolve_deskdive_binary(workspace)
    failures: list[str] = []
    summary: dict[str, object] = {
        "ok": False,
        "scope": "read_only_connectivity_and_observe",
        "failures": failures,
        "deskdive_binary": deskdive_bin,
        "deskdive_session": None,
        "deskdive_observe": None,
        "ollama_health": None,
        "github_repo": None,
    }

    # 1. GitHubBridge kontrolü
    gh = GitHubBridge(workspace).status()
    summary["github_repo"] = {
        "is_repo": gh.is_git_repo,
        "branch": gh.branch,
        "remotes": gh.remotes or [],
        "gh_authenticated": gh.gh_authenticated,
    }

    # 2. Ollama canlı bağlantı kontrolü
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get("http://127.0.0.1:11434/api/tags")
            resp.raise_for_status()
            names = [m.get("name") for m in resp.json().get("models", []) if m.get("name")]
            summary["ollama_health"] = {"ok": True, "models": names}
            if not names:
                failures.append("ollama_no_models")
    except Exception as exc:
        summary["ollama_health"] = {"ok": False, "error": str(exc)}
        failures.append("ollama_unreachable")

    # 3. Gerçek DeskDive MCP canlı duman testi (yalnız salt okunur)
    if not deskdive_bin:
        summary["deskdive_session"] = {"ok": False, "error": "deskdive binary bulunamadı"}
        summary["deskdive_observe"] = {"ok": False, "error": "deskdive binary bulunamadı"}
        failures.append("deskdive_binary_missing")
    else:
        policy_path = workspace / "config" / "policies.example.yaml"
        policy_cfg = PolicyConfig.from_yaml(policy_path) if policy_path.is_file() else PolicyConfig()
        executor = DeskDiveMCPExecutor(
            command=[deskdive_bin, "mcp"],
            policy_engine=PolicyEngine(policy_cfg),
            max_size=(640, 360),
        )
        try:
            await executor.start()
            st = await executor.session_status()
            summary["deskdive_session"] = {"ok": True, "state": st.get("state")}
            obs = await executor.observe()
            has_screenshot = bool(obs.screenshot_b64)
            has_envelope = bool(executor.last_envelope)
            obs_ok = obs.privacy_blocked or (has_screenshot and has_envelope)
            summary["deskdive_observe"] = {
                "ok": obs_ok,
                "privacy_blocked": obs.privacy_blocked,
                "process_name": obs.process_name,
                "has_screenshot": has_screenshot,
                "has_envelope": has_envelope,
            }
            if not obs_ok:
                failures.append("deskdive_observe_incomplete")
        except Exception as exc:
            if summary["deskdive_session"] is None:
                summary["deskdive_session"] = {"ok": False, "error": str(exc)}
            summary["deskdive_observe"] = {"ok": False, "error": str(exc)}
            failures.append("deskdive_error")
        finally:
            await executor.close()

    summary["ok"] = len(failures) == 0
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="BilgeDive CLI")
    sub = parser.add_subparsers(dest="command")

    doc = sub.add_parser("doctor", help="Ortam, Git/GitHub, Ollama ve DeskDive sağlık kontrolü")
    doc.add_argument("--workspace", type=Path, default=Path.cwd())

    smk = sub.add_parser("smoke", help="Salt-okunur canlı DeskDive + Ollama + GitHub duman testi")
    smk.add_argument("--workspace", type=Path, default=Path.cwd())

    args = parser.parse_args(argv)
    if args.command == "doctor":
        sys.exit(cmd_doctor(args.workspace))
    if args.command == "smoke":
        sys.exit(asyncio.run(_run_live_smoke(args.workspace)))
    parser.print_help()
    sys.exit(0)


if __name__ == "__main__":
    main()
