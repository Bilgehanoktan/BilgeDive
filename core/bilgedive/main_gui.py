"""BilgeDive tam PySide6 + qasync masaüstü uygulaması giriş noktası."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
from dataclasses import dataclass
import shlex
import socket
import sys
import threading
import uuid
from pathlib import Path
from typing import Callable

from PySide6.QtNetwork import QLocalServer, QLocalSocket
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
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine, PolicyProfile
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


SINGLE_INSTANCE_KEY = "BilgeDive_GUI_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183


@dataclass(slots=True)
class StartupReadiness:
    """Açılış güvenlik ve alt sistem hazırlık durumu."""

    kill_switch_ready: bool = True
    kill_switch_error: str | None = None
    deskdive_ready: bool = True
    deskdive_error: str | None = None

    def blocks_execution(self) -> bool:
        return not self.kill_switch_ready

    def startup_warning(self) -> str | None:
        parts: list[str] = []
        if not self.kill_switch_ready:
            detail = f" ({self.kill_switch_error})" if self.kill_switch_error else ""
            parts.append(
                f"Acil durdurma kısayolu (Ctrl+Alt+K) kaydedilemedi{detail}; güvenlik nedeniyle görev çalıştırma engellendi."
            )
        if not self.deskdive_ready:
            detail = f" ({self.deskdive_error})" if self.deskdive_error else ""
            parts.append(f"DeskDive başlatılamadı{detail}; masaüstü eylemleri devre dışı.")
        return " | ".join(parts) if parts else None


def resolve_initial_model_route(router_cfg: HybridRouterConfig) -> str:
    """Aktif router yapılandırmasından başlangıç model rozeti rotasını belirler."""
    if (
        router_cfg.active_mode == RoutingMode.PRO_MAX
        and router_cfg.cloud_paid_enabled
        and router_cfg.cloud_paid_providers
    ):
        spec = router_cfg.cloud_paid_providers[0]
        return f"{spec.name}/{spec.plan_model}"
    if router_cfg.ollama_enabled and router_cfg.ollama_text_model:
        return f"ollama/{router_cfg.ollama_text_model}"
    if router_cfg.cloud_free_enabled and router_cfg.cloud_free_providers:
        spec = router_cfg.cloud_free_providers[0]
        return f"{spec.name}/{spec.plan_model}"
    if router_cfg.cloud_paid_enabled and router_cfg.cloud_paid_providers:
        spec = router_cfg.cloud_paid_providers[0]
        return f"{spec.name}/{spec.plan_model}"
    return f"ollama/{router_cfg.ollama_text_model}"


def apply_routing_mode(
    router_cfg: HybridRouterConfig,
    mode_str: str,
    *,
    allow_paid_escalation: bool | None = None,
) -> RoutingMode:
    """Aktif yönlendirme modunu günceller; kullanıcı açıkça belirtmedikçe allow_paid_escalation değerini ezmez."""
    new_mode = RoutingMode(mode_str)
    router_cfg.active_mode = new_mode
    if allow_paid_escalation is not None:
        router_cfg.allow_paid_escalation = allow_paid_escalation
    return new_mode


def evaluate_goal_submission(
    *,
    readiness: StartupReadiness,
    is_busy: bool,
    source: str,
    has_input_draft: bool,
) -> tuple[str, str | None]:
    """Görev gönderimini güvenlik, taslak koruması ve meşguliyet kurallarına göre değerlendirir."""
    if readiness.blocks_execution():
        detail = f" ({readiness.kill_switch_error})" if readiness.kill_switch_error else ""
        return (
            "blocked_unsafe",
            f"Güvenli acil durdurma (Ctrl+Alt+K) aktif değil{detail}; eylem güvenlik nedeniyle engellendi.",
        )
    if source == "voice" and has_input_draft:
        return (
            "ignored_draft",
            "Giriş kutusunda taslak var; ses isteği gönderilmedi, mevcut taslak korundu.",
        )
    if is_busy:
        return ("ignored_busy", None)
    return ("accept", None)


class SingleInstanceGuard:
    """Aynı anda yalnızca tek bir BilgeDive GUI örneğinin açılmasını garanti eder."""

    def __init__(self, key: str = SINGLE_INSTANCE_KEY) -> None:
        self.key = key
        self._mutex_handle: int | None = None
        self._server: QLocalServer | None = None

    def acquire_or_notify(self) -> bool:
        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            handle = kernel32.CreateMutexW(None, False, f"Local\\{self.key}")
            if handle:
                last_err = ctypes.get_last_error()
                self._mutex_handle = int(handle)
                if last_err == ERROR_ALREADY_EXISTS:
                    self._notify_existing()
                    self.release()
                    return False
        else:
            if self._notify_existing():
                return False
        return True

    def _notify_existing(self) -> bool:
        sock = QLocalSocket()
        sock.connectToServer(self.key)
        if sock.waitForConnected(400):
            sock.write(b"RAISE")
            sock.flush()
            sock.waitForBytesWritten(300)
            sock.disconnectFromServer()
            return True
        return False

    def start_listener(self, on_raise: Callable[[], None]) -> None:
        QLocalServer.removeServer(self.key)
        server = QLocalServer()
        if not server.listen(self.key):
            return

        def _handle_conn() -> None:
            while server.hasPendingConnections():
                conn = server.nextPendingConnection()
                if conn is None:
                    continue
                conn.waitForReadyRead(200)
                conn.readAll()
                conn.disconnectFromServer()
                conn.deleteLater()
                on_raise()

        server.newConnection.connect(_handle_conn)
        self._server = server

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(self.key)
            self._server = None
        if self._mutex_handle is not None and sys.platform == "win32":
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle.restype = ctypes.c_bool
                kernel32.CloseHandle(ctypes.c_void_p(self._mutex_handle))
            except Exception:
                pass
            self._mutex_handle = None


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


async def run_gui_app(
    app: QApplication,
    args: argparse.Namespace,
    instance_guard: SingleInstanceGuard | None = None,
) -> None:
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
        deskdive_cmd = [binary, "mcp", "--headless"]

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
    pill = FloatingCommandPill(initial_model_route=resolve_initial_model_route(router_cfg))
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
    readiness = StartupReadiness()

    def apply_mode(mode_str: str) -> None:
        nonlocal current_mode
        current_mode = apply_routing_mode(base_router.config, mode_str)
        pill.set_routing_mode(current_mode)
        audit.log_step({"event": "MODE_CHANGED", "mode": current_mode.value})

    def open_settings() -> None:
        dlg = SettingsDialog(
            env_path=env_path,
            current_mode=current_mode,
            current_profile=policy.config.profile,
        )

        def _on_saved(mode_str: str) -> None:
            apply_mode(mode_str)
            prof_raw = str(dlg.profile_combo.currentData())
            if prof_raw in {p.value for p in PolicyProfile}:
                policy.config.profile = PolicyProfile(prof_raw)
                audit.log_step({"event": "POLICY_PROFILE_CHANGED", "profile": prof_raw})

        dlg.settings_saved.connect(_on_saved)
        dlg.exec()

    def trigger_stop(source: str) -> None:
        kill_event.set()
        pill.set_state(AgentState.ABORTED)
        audit.log_step({"event": "STOP_TRIGGERED", "source": source})

    async def execute_goal(goal: str) -> None:
        kill_event.clear()
        if executor.deskdive is not None and executor.is_deskdive_ready:
            await executor.deskdive.resume_session()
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
                reason = f"{res.final_message} " if res.final_message else ""
                pill.show_message(
                    f"{reason}Görev durduruldu ({res.state.value}, {res.step_index} adım). Ayrıntı: http://127.0.0.1:{audit_port}",
                    is_error=True,
                )
        except Exception as exc:
            pill.set_state(AgentState.ABORTED)
            pill.show_message(f"Hata: {exc}", is_error=True)
            audit.log_step({"task_id": ctx.task_id, "event": "UNHANDLED_ERROR", "error": str(exc)})
        finally:
            tray.set_idle_icon()

    def on_goal_submitted(goal: str, source: str = "text") -> None:
        nonlocal active_task
        is_busy = active_task is not None and not active_task.done()
        has_draft = bool(pill.input_box.text().strip())
        verdict, message = evaluate_goal_submission(
            readiness=readiness,
            is_busy=is_busy,
            source=source,
            has_input_draft=has_draft,
        )
        if verdict == "blocked_unsafe":
            audit.log_step(
                {
                    "event": "GOAL_BLOCKED_UNSAFE_STARTUP",
                    "source": source,
                    "goal": goal,
                    "error": readiness.kill_switch_error,
                }
            )
            pill.set_state(AgentState.ABORTED)
            if message:
                pill.show_message(message, is_error=True)
            return
        if verdict == "ignored_draft":
            audit.log_step({"event": "VOICE_GOAL_IGNORED_DRAFT", "goal": goal})
            if message:
                pill.show_message(message, is_error=True)
            return
        if verdict == "ignored_busy":
            audit.log_step({"event": "GOAL_IGNORED_BUSY", "source": source, "goal": goal})
            pill.notify_busy(goal)
            return
        active_task = asyncio.create_task(execute_goal(goal))

    pill.goal_submitted.connect(lambda text: on_goal_submitted(text, source="text"))
    pill.mode_changed.connect(apply_mode)
    pill.settings_requested.connect(open_settings)
    pill.stop_requested.connect(lambda: trigger_stop("floating_pill"))
    pill.quit_requested.connect(app.quit)
    tray.settings_requested.connect(open_settings)
    tray.stop_requested.connect(lambda: trigger_stop("system_tray"))
    tray.quit_requested.connect(app.quit)

    def run_on_ui(fn: Callable[..., None], *cb_args) -> None:
        if not loop.is_closed():
            loop.call_soon_threadsafe(fn, *cb_args)

    voice = None
    if args.enable_voice:
        from bilgedive.voice.voice_ptt import VoiceConfig, VoicePushToTalkController

        def _on_voice_error(msg: str) -> None:
            audit.log_step({"event": "VOICE_ERROR", "error": msg})
            pill.show_message(f"Ses: {msg}", is_error=True)

        voice = VoicePushToTalkController(config=VoiceConfig(model_size=args.whisper_model, language="tr"))
        voice.transcript_ready.connect(lambda text: run_on_ui(on_goal_submitted, text, "voice"))
        voice.listening_changed.connect(
            lambda active: run_on_ui(pill.set_voice_status, "listening" if active else "idle")
        )
        voice.transcribing_changed.connect(
            lambda active: run_on_ui(pill.set_voice_status, "transcribing" if active else "idle")
        )
        voice.voice_error.connect(lambda msg: run_on_ui(_on_voice_error, msg))
        pill.mic_btn.pressed.connect(lambda: voice.set_ui_pressed(True))
        pill.mic_btn.released.connect(lambda: voice.set_ui_pressed(False))
        # voice.start() kill_switch.start() başarılı olduktan sonra başlatılır

    def on_privacy_changed(enabled: bool) -> None:
        policy.global_privacy_mode = enabled
        if voice is not None:
            if enabled or readiness.blocks_execution():
                voice.stop()
                pill.mic_btn.setEnabled(False)
            else:
                voice.start()
                pill.mic_btn.setEnabled(True)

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
        on_trigger=lambda: trigger_stop("global_hotkey"),
    )
    try:
        kill_switch.start()
        readiness.kill_switch_ready = kill_switch.is_active
    except RuntimeError as exc:
        readiness.kill_switch_ready = False
        readiness.kill_switch_error = str(exc)
        audit.log_step({"event": "KILL_SWITCH_REGISTER_FAILED", "error": str(exc)})

    if voice is not None and not readiness.blocks_execution() and not policy.global_privacy_mode:
        pill.mic_btn.setEnabled(True)
        voice.start()

    try:
        await executor.start()
        readiness.deskdive_ready = executor.is_deskdive_ready
        readiness.deskdive_error = executor.deskdive_error
        if not readiness.deskdive_ready:
            audit.log_step(
                {
                    "event": "DESKDIVE_START_FAILED",
                    "error": readiness.deskdive_error or "DeskDive hazır değil",
                }
            )
    except Exception as exc:
        readiness.deskdive_ready = False
        readiness.deskdive_error = str(exc)
        audit.log_step({"event": "DESKDIVE_START_FAILED", "error": str(exc)})

    if readiness.blocks_execution():
        if voice is not None:
            voice.stop()
            pill.mic_btn.setEnabled(False)
        pill.set_state(AgentState.ABORTED)

    if instance_guard is not None:
        def _bring_to_front() -> None:
            pill.show()
            pill.raise_()
            pill.update()

        instance_guard.start_listener(_bring_to_front)

    pill.show()
    startup_warning = readiness.startup_warning()
    if startup_warning:
        pill.show_message(startup_warning, is_error=True)

    audit.log_step(
        {
            "event": "BILGEDIVE_GUI_STARTED",
            "mode": current_mode.value,
            "deskdive_cmd": deskdive_cmd,
            "kill_switch_ready": readiness.kill_switch_ready,
            "deskdive_ready": readiness.deskdive_ready,
        }
    )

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

    guard = SingleInstanceGuard()
    if not guard.acquire_or_notify():
        return

    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    try:
        with loop:
            loop.run_until_complete(run_gui_app(app, args, instance_guard=guard))
    finally:
        guard.release()


if __name__ == "__main__":
    main()
