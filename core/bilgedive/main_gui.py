"""BilgeDive tam PySide6 + qasync masaüstü uygulaması giriş noktası."""

from __future__ import annotations

import argparse
import asyncio
import shlex
import socket
import sys
import threading
import uuid
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from bilgedive.control.deskdive_mcp import DeskDiveMCPExecutor, resolve_deskdive_binary
from bilgedive.control.lease_lock import DesktopLeaseLock
from bilgedive.core.composite_executor import CompositeExecutor
from bilgedive.core.models import AgentState, Observation, ProposedAction, RoutingMode, TaskContext
from bilgedive.core.orchestrator import HybridOrchestrator
from bilgedive.observability.audit_logger import JSONLAuditLogger
from bilgedive.observability.kill_switch import WindowsKillSwitch
from bilgedive.router.hybrid_router import HybridModelRouter, HybridRouterConfig
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine
from bilgedive.ui.approval_ui import PySideApprovalHandler
from bilgedive.ui.floating_pill import FloatingCommandPill
from bilgedive.ui.settings_dialog import SettingsDialog, load_local_env
from bilgedive.ui.system_tray import AgentSystemTray


class GUIAwareOrchestrator(HybridOrchestrator):
    def __init__(self, *args, on_state_change: Callable[[AgentState], None], **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._on_state_change = on_state_change

    def _set_state(self, ctx: TaskContext, target: AgentState) -> None:
        super()._set_state(ctx, target)
        self._on_state_change(target)


class GUIAwareRouter:
    def __init__(self, inner: HybridModelRouter, on_route_selected: Callable[[str], None]) -> None:
        self._inner = inner
        self._on_route_selected = on_route_selected

    async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
        action = await self._inner.plan_next(ctx, obs)
        self._on_route_selected(action.model_route)
        return action

    async def close(self) -> None:
        await self._inner.close()


def _resolve_config_file(workspace: Path, primary: str, fallback: str) -> Path:
    p = workspace / "config" / primary
    return p if p.is_file() else (workspace / "config" / fallback)


def _pick_available_port(preferred: int, max_tries: int = 20) -> int:
    for port in range(preferred, preferred + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="BilgeDive — PySide6 Masaüstü Kontrol Ajanı")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--deskdive-cmd", type=str, default=None)
    parser.add_argument("--log-dir", type=Path, default=None)
    parser.add_argument("--enable-voice", action="store_true", help="Bas-Konuş (Ctrl+Alt+Space) ses girişini aç")
    parser.add_argument("--whisper-model", type=str, default="small")
    parser.add_argument("--audit-port", type=int, default=8765)
    parser.add_argument("--no-audit-web", action="store_true")
    parser.add_argument("--max-steps", type=int, default=15)
    return parser.parse_args(argv)


async def run_gui_app(app: QApplication, args: argparse.Namespace) -> None:
    workspace = args.workspace.resolve()
    env_path = workspace / ".env"
    load_local_env(env_path)

    log_dir = args.log_dir or (workspace / "logs")
    policy_path = _resolve_config_file(workspace, "policies.yaml", "policies.example.yaml")
    models_path = _resolve_config_file(workspace, "models.yaml", "models.example.yaml")

    loop = asyncio.get_running_loop()
    kill_event = asyncio.Event()
    close_event = asyncio.Event()
    app.aboutToQuit.connect(close_event.set)

    audit = JSONLAuditLogger(log_dir=log_dir)
    policy = PolicyEngine(
        config=PolicyConfig.from_yaml(policy_path),
        approval_handler=PySideApprovalHandler(),
    )
    router_cfg = HybridRouterConfig.from_yaml(models_path)
    base_router = HybridModelRouter(config=router_cfg)
    lease_lock = DesktopLeaseLock(default_ttl_sec=10.0)

    if args.deskdive_cmd:
        deskdive_cmd = shlex.split(args.deskdive_cmd, posix=(sys.platform != "win32"))
    else:
        binary = resolve_deskdive_binary(workspace) or "deskdive"
        deskdive_cmd = [binary, "mcp"]

    deskdive_exec = DeskDiveMCPExecutor(
        command=deskdive_cmd,
        lease_lock=lease_lock,
        policy_engine=policy,
    )
    executor = CompositeExecutor(
        workspace=workspace,
        policy=policy,
        deskdive=deskdive_exec,
    )

    audit_port = _pick_available_port(args.audit_port)
    pill = FloatingCommandPill()
    pill.set_routing_mode(router_cfg.active_mode)
    tray = AgentSystemTray(
        pill=pill,
        log_dir=log_dir,
        audit_url=f"http://127.0.0.1:{audit_port}",
    )

    router = GUIAwareRouter(inner=base_router, on_route_selected=pill.set_model_route)
    orchestrator = GUIAwareOrchestrator(
        executor=executor,
        router=router,
        policy=policy,
        audit=audit,
        kill_event=kill_event,
        on_state_change=pill.set_state,
    )

    active_task: asyncio.Task[None] | None = None
    current_mode = router_cfg.active_mode

    def apply_mode(mode_str: str) -> None:
        nonlocal current_mode
        current_mode = RoutingMode(mode_str)
        base_router.config.active_mode = current_mode
        base_router.config.allow_paid_escalation = current_mode != RoutingMode.FREE_ONLY
        pill.set_routing_mode(current_mode)
        audit.log_step({"event": "MODE_CHANGED", "mode": current_mode.value})

    def open_settings() -> None:
        dlg = SettingsDialog(env_path=env_path, current_mode=current_mode)
        dlg.settings_saved.connect(apply_mode)
        dlg.exec()

    def trigger_stop(source: str) -> None:
        kill_event.set()
        pill.set_state(AgentState.ABORTED)
        audit.log_step({"event": "STOP_TRIGGERED", "source": source})

    async def execute_goal(goal: str) -> None:
        kill_event.clear()
        tray.set_active_icon()
        pill.show_message(f"Çalıştırılıyor: {goal}", is_error=False)
        ctx = TaskContext(
            task_id=f"tsk_{uuid.uuid4().hex[:8]}",
            goal=goal,
            actor="user_gui",
            mode=current_mode,
            max_steps=args.max_steps,
        )
        try:
            res = await orchestrator.run_task(ctx)
            if res.state == AgentState.DONE:
                summary = res.final_message or f"Tamamlandı ({res.step_index} adım)."
                pill.show_message(summary, is_error=False)
            else:
                pill.show_message(f"Görev durduruldu ({res.state.value}, {res.step_index} adım). Ayrıntı: http://127.0.0.1:{args.audit_port}", is_error=True)
        except Exception as exc:
            pill.set_state(AgentState.ABORTED)
            pill.show_message(f"Hata: {exc}", is_error=True)
            audit.log_step({"task_id": ctx.task_id, "event": "UNHANDLED_ERROR", "error": str(exc)})

    def on_goal_submitted(goal: str) -> None:
        nonlocal active_task
        if active_task is not None and not active_task.done():
            audit.log_step({"event": "GOAL_IGNORED_BUSY", "goal": goal})
            pill.notify_busy(goal)
            return
        active_task = asyncio.create_task(execute_goal(goal))

    pill.goal_submitted.connect(on_goal_submitted)
    pill.mode_changed.connect(apply_mode)
    pill.settings_requested.connect(open_settings)
    pill.stop_requested.connect(lambda: trigger_stop("floating_pill"))
    tray.settings_requested.connect(open_settings)
    tray.stop_requested.connect(lambda: trigger_stop("system_tray"))
    tray.quit_requested.connect(app.quit)

    voice = None
    if args.enable_voice:
        from bilgedive.voice.voice_ptt import VoiceConfig, VoicePushToTalkController

        voice = VoicePushToTalkController(config=VoiceConfig(model_size=args.whisper_model, language="tr"))
        voice.transcript_ready.connect(on_goal_submitted)
        voice.listening_changed.connect(lambda active: pill.set_voice_status("listening" if active else "idle"))
        voice.transcribing_changed.connect(lambda active: pill.set_voice_status("transcribing" if active else "idle"))
        voice.voice_error.connect(lambda msg: audit.log_step({"event": "VOICE_ERROR", "error": msg}))
        pill.mic_btn.pressed.connect(lambda: voice.set_ui_pressed(True))
        pill.mic_btn.released.connect(lambda: voice.set_ui_pressed(False))
        pill.mic_btn.setEnabled(True)
        voice.voice_error.connect(lambda msg: pill.show_message(f"Ses: {msg}", is_error=True))
        voice.start()

    def on_privacy_changed(enabled: bool) -> None:
        policy.global_privacy_mode = enabled
        if voice is not None:
            voice.stop() if enabled else voice.start()
            pill.mic_btn.setEnabled(not enabled)

    tray.privacy_mode_changed.connect(on_privacy_changed)

    if not args.no_audit_web:
        from bilgedive.observability.audit_web import run_audit_server

        threading.Thread(
            target=run_audit_server,
            kwargs={"log_dir": log_dir, "port": audit_port},
            name="bilgedive-audit-web",
            daemon=True,
        ).start()

    kill_switch = WindowsKillSwitch(
        loop=loop,
        kill_event=kill_event,
        on_trigger=lambda: loop.call_soon_threadsafe(lambda: trigger_stop("global_hotkey")),
    )
    try:
        kill_switch.start()
    except RuntimeError as exc:
        audit.log_step({"event": "KILL_SWITCH_REGISTER_FAILED", "error": str(exc)})

    try:
        await executor.start()
    except Exception as exc:
        audit.log_step({"event": "DESKDIVE_START_FAILED", "error": str(exc)})

    pill.show()
    audit.log_step({"event": "BILGEDIVE_GUI_STARTED", "mode": current_mode.value, "deskdive_cmd": deskdive_cmd})

    try:
        await close_event.wait()
    finally:
        kill_event.set()
        if active_task is not None and not active_task.done():
            active_task.cancel()
            try:
                await active_task
            except asyncio.CancelledError:
                pass
        if voice is not None:
            voice.stop()
        kill_switch.stop()
        tray.hide()
        pill.close()
        await executor.close()
        await router.close()
        audit.log_step({"event": "BILGEDIVE_GUI_STOPPED"})


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    with loop:
        loop.run_until_complete(run_gui_app(app, args))


if __name__ == "__main__":
    main()
