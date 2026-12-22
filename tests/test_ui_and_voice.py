"""PySide6 UI (offscreen), yerel .env ayarları ve RAM-only ses VAD testleri."""

import os
from pathlib import Path
import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from bilgedive.core.models import (
    AgentState,
    PolicyDecision,
    PolicyVerdict,
    ProposedAction,
    RiskTier,
    RoutingMode,
)
from bilgedive.ui.approval_ui import ApprovalCard
from bilgedive.ui.floating_pill import FloatingCommandPill
from bilgedive.ui.settings_dialog import SettingsDialog, load_local_env, save_local_env
from bilgedive.voice.voice_ptt import trim_silence_energy


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_floating_pill_mode_and_voice_does_not_clobber_active_state(qapp: QApplication) -> None:
    pill = FloatingCommandPill()
    pill.set_routing_mode(RoutingMode.HYBRID_FREE_FIRST)
    assert pill.mode_selector.currentData() == "hybrid_free_first"

    pill.set_state(AgentState.EXECUTING)
    pill.set_voice_status("idle")
    assert pill.status_badge.text() == "Yürütüyor"

    pill.set_model_route("gemini_free/gemini-2.5-flash")
    assert "Ücretsiz API" in pill.model_badge.text()
    pill.close()


def test_approval_card_approve_emits_true_and_stops_timer(qapp: QApplication) -> None:
    action = ProposedAction(tool="dev.git_push", args={"remote": "origin"}, model_route="ollama/test")
    decision = PolicyDecision(
        tier=RiskTier.HIGH,
        verdict=PolicyVerdict.REQUIRE_APPROVAL,
        reason="Push onayı",
        approval_ttl_sec=10.0,
    )
    card = ApprovalCard(action=action, decision=decision)
    results: list[bool] = []
    card.decided.connect(results.append)
    card.approve_btn.click()
    assert results == [True]
    assert not card._timer.isActive()


def test_settings_dialog_and_env_roundtrip(qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    save_local_env(env_file, {"BILGEDIVE_MODE": "hybrid_free_first", "GEMINI_API_KEY": "demo-key-123"})
    loaded = load_local_env(env_file)
    assert loaded["BILGEDIVE_MODE"] == "hybrid_free_first"
    assert os.environ["GEMINI_API_KEY"] == "demo-key-123"

    dlg = SettingsDialog(env_path=env_file, current_mode=RoutingMode.HYBRID_FREE_FIRST)
    assert dlg.mode_combo.currentData() == "hybrid_free_first"
    dlg.close()


def test_ram_only_energy_vad_trims_silence() -> None:
    sr = 16000
    silence = np.zeros(sr // 2, dtype=np.float32)
    speech = (0.15 * np.sin(np.linspace(0, 40 * np.pi, sr // 2))).astype(np.float32)
    combined = np.concatenate([silence, speech, silence])

    trimmed = trim_silence_energy(combined, sample_rate=sr, rms_threshold=0.01)
    assert 0 < len(trimmed) < len(combined)

    only_silence = trim_silence_energy(silence, sample_rate=sr, rms_threshold=0.01)
    assert only_silence.size == 0

def test_mic_button_press_and_release(qapp: QApplication) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from bilgedive.voice.voice_ptt import VoicePushToTalkController

    pill = FloatingCommandPill()
    voice = VoicePushToTalkController()
    assert not pill.mic_btn.isEnabled()
    pill.mic_btn.pressed.connect(lambda: voice.set_ui_pressed(True))
    pill.mic_btn.released.connect(lambda: voice.set_ui_pressed(False))
    pill.mic_btn.setEnabled(True)
    QTest.mousePress(pill.mic_btn, Qt.MouseButton.LeftButton)
    assert voice._ui_pressed.is_set()
    QTest.mouseRelease(pill.mic_btn, Qt.MouseButton.LeftButton)
    assert not voice._ui_pressed.is_set()
    voice.set_ui_pressed(True)
    voice.stop()
    assert not voice._ui_pressed.is_set()
    pill.close()

def test_busy_goal_preserves_requests(qapp: QApplication) -> None:
    pill = FloatingCommandPill()
    seen = []
    pill.goal_submitted.connect(seen.append)
    pill.goal_submitted.connect(pill.notify_busy)
    pill.input_box.setText("next")
    pill._on_submit()
    assert seen == ["next"]
    assert pill.input_box.text() == "next"
    assert "gönderilmedi" in pill.result_label.text()
    pill.input_box.setText("draft")
    pill.notify_busy("voice")
    assert pill.input_box.text() == "draft"
    assert seen == ["next"]
    pill.close()


def test_result_bar_close_button_hides_and_shrinks_pill(qapp: QApplication) -> None:
    pill = FloatingCommandPill()
    pill.show()
    qapp.processEvents()
    collapsed_height = pill.height()
    pill_y_before = pill.pill.y()

    pill.show_message("Ses: Library cublas64_12.dll is not found", is_error=True)
    qapp.processEvents()
    assert pill.result_bar.isVisible()
    assert pill.height() > collapsed_height

    pill.close_result_btn.click()
    qapp.processEvents()
    assert not pill.result_bar.isVisible()
    assert pill.result_label.text() == ""
    assert pill.height() <= collapsed_height + 2
    assert pill.pill.y() == pill_y_before
    pill.close()


def test_result_bar_does_not_truncate_long_messages(qapp: QApplication) -> None:
    pill = FloatingCommandPill()
    pill.show()
    qapp.processEvents()

    long_msg = "\n".join(f"{i}. Madde: Excel satır ve sütun tutarlılık raporu detayı." for i in range(1, 25))
    assert len(long_msg) > 1000
    pill.show_message(long_msg, is_error=False)
    qapp.processEvents()

    assert pill.result_label.text() == long_msg
    assert pill.result_scroll.height() <= 260
    pill.close()


def test_pill_quit_button_and_drag_handle_move(qapp: QApplication) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    pill = FloatingCommandPill()
    pill.show()
    pill.move(100, 100)
    qapp.processEvents()

    quits: list[bool] = []
    pill.quit_requested.connect(lambda: quits.append(True))
    pill.quit_btn.click()
    assert quits == [True]

    start_pos = pill.pos()
    center = pill.drag_handle.rect().center()
    QTest.mousePress(pill.drag_handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    QTest.mouseMove(pill.drag_handle, center + QPoint(45, -30))
    QTest.mouseRelease(pill.drag_handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center + QPoint(45, -30))
    qapp.processEvents()
    assert pill.pos() != start_pos
    pill.close()


def test_voice_cuda_runtime_error_falls_back_to_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    import bilgedive.voice.voice_ptt as voice_mod

    calls: list[tuple[str, str]] = []

    class FakeWhisperModel:
        def __init__(self, model_size: str, device: str, compute_type: str) -> None:
            calls.append((device, compute_type))
            self.device = device

        def transcribe(self, audio, language: str, vad_filter: bool):
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return [SimpleNamespace(text="merhaba bilgedive")], SimpleNamespace(language="tr")

    monkeypatch.setattr(voice_mod, "_can_load_cuda12_runtime", lambda: True)
    monkeypatch.setitem(
        __import__("sys").modules,
        "faster_whisper",
        SimpleNamespace(WhisperModel=FakeWhisperModel),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "ctranslate2",
        SimpleNamespace(get_cuda_device_count=lambda: 1),
    )

    ctrl = voice_mod.VoicePushToTalkController(config=voice_mod.VoiceConfig(device="auto"))
    audio = (0.1 * np.sin(np.linspace(0, 40 * np.pi, 8000))).astype(np.float32)
    text = ctrl._transcribe_speech(audio)
    assert text == "merhaba bilgedive"
    assert calls == [("cuda", "float16"), ("cpu", "int8")]
    assert ctrl._active_device == "cpu"
    assert ctrl._cuda_failed is True


def test_apply_routing_mode_preserves_allow_paid_escalation_false() -> None:
    from bilgedive.main_gui import apply_routing_mode
    from bilgedive.router.hybrid_router import HybridRouterConfig

    cfg = HybridRouterConfig(active_mode=RoutingMode.FREE_ONLY, allow_paid_escalation=False)
    new_mode = apply_routing_mode(cfg, RoutingMode.HYBRID_FREE_FIRST.value)
    assert new_mode == RoutingMode.HYBRID_FREE_FIRST
    assert cfg.active_mode == RoutingMode.HYBRID_FREE_FIRST
    assert cfg.allow_paid_escalation is False

    # Yalnızca açık kullanıcı onayı/ayarı verildiğinde değişmeli
    apply_routing_mode(cfg, RoutingMode.PRO_MAX.value, allow_paid_escalation=True)
    assert cfg.active_mode == RoutingMode.PRO_MAX
    assert cfg.allow_paid_escalation is True


def test_result_label_selection_and_scrollbar_do_not_drag_pill(qapp: QApplication) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    pill = FloatingCommandPill()
    pill.show()
    pill.move(100, 100)
    long_msg = "\n".join(f"Satır {i}: Seçilebilir uzun çıktı metni." for i in range(1, 30))
    pill.show_message(long_msg, is_error=False)
    qapp.processEvents()

    start_pos = pill.pos()

    # result_label üzerinde etkileşimli alt öğe olarak tanınmalı ve sürükleme pencereyi taşımamalı
    label_global = pill.result_label.mapToGlobal(pill.result_label.rect().center())
    assert pill._is_interactive_child(label_global) is True

    center = pill.result_label.rect().center()
    QTest.mousePress(pill.result_label, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    QTest.mouseMove(pill.result_label, center + QPoint(50, 20))
    QTest.mouseRelease(pill.result_label, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center + QPoint(50, 20))
    qapp.processEvents()
    assert pill.pos() == start_pos

    # QScrollBar üzerinde de etkileşimli alt öğe olarak tanınmalı
    vbar = pill.result_scroll.verticalScrollBar()
    if vbar.isVisible():
        vbar_global = vbar.mapToGlobal(vbar.rect().center())
        assert pill._is_interactive_child(vbar_global) is True

    pill.close()


def test_clamp_to_screen_keeps_second_monitor_and_initial_model_badge(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from PySide6.QtCore import QRect
    from bilgedive.main_gui import resolve_initial_model_route
    from bilgedive.router.hybrid_router import CloudProviderSpec, HybridRouterConfig

    cfg_local = HybridRouterConfig(ollama_text_model="qwen2.5-coder:3b")
    initial_route = resolve_initial_model_route(cfg_local)
    assert initial_route == "ollama/qwen2.5-coder:3b"

    cfg_pro = HybridRouterConfig(
        active_mode=RoutingMode.PRO_MAX,
        cloud_paid_enabled=True,
        cloud_paid_providers=[
            CloudProviderSpec(
                name="anthropic_paid",
                tier="cloud_paid",
                base_url="",
                api_key_env="ANTHROPIC_API_KEY",
                plan_model="claude-sonnet-4-6",
                provider_type="anthropic",
            )
        ],
    )
    assert resolve_initial_model_route(cfg_pro) == "anthropic_paid/claude-sonnet-4-6"

    pill = FloatingCommandPill(initial_model_route=initial_route)
    assert "qwen2.5-coder:3b" in pill.model_badge.text()

    # İkinci monitör (1920..3840) simülasyonu: _clamp_to_screen birincil ekrana (0..1920) zıplatmamalı
    second_screen = SimpleNamespace(availableGeometry=lambda: QRect(1920, 0, 1920, 1040))
    monkeypatch.setattr(pill, "screen", lambda: second_screen)
    pill.resize(800, 70)
    pill.move(3500, 1020)  # İkinci ekranın sağ/alt sınırını biraz aşsın
    pill._clamp_to_screen()

    assert pill.x() >= 1920
    assert pill.x() + pill.width() <= 1920 + 1920
    assert pill.y() >= 0
    assert pill.y() + pill.height() <= 1040
    pill.close()


def test_cuda_dll_registration_deduplicates_path_and_handles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import bilgedive.voice.voice_ptt as voice_mod

    cuda_bin = tmp_path / "cuda" / "bin"
    cuda_bin.mkdir(parents=True)

    monkeypatch.setattr(voice_mod.sys, "platform", "win32")
    monkeypatch.setenv("CUDA_PATH", str(tmp_path / "cuda"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty_local"))
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")
    monkeypatch.setattr(voice_mod, "_REGISTERED_CUDA_DLL_DIRS", set())
    monkeypatch.setattr(voice_mod, "_CUDA_DLL_HANDLES", [])
    monkeypatch.setattr(voice_mod.importlib.util, "find_spec", lambda _name: None)

    add_calls: list[str] = []
    monkeypatch.setattr(voice_mod.os, "add_dll_directory", lambda p: add_calls.append(p) or object(), raising=False)

    first = voice_mod._register_windows_cuda_dll_dirs()
    path_after_first = os.environ["PATH"]
    second = voice_mod._register_windows_cuda_dll_dirs()
    path_after_second = os.environ["PATH"]

    assert first == [str(cuda_bin)]
    assert second == []
    assert add_calls == [str(cuda_bin)]
    assert path_after_second == path_after_first
    assert path_after_second.lower().count(str(cuda_bin).lower()) == 1


def test_voice_is_transcribing_event_and_rate_limited_status_log(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import logging
    import threading
    import bilgedive.voice.voice_ptt as voice_mod

    ctrl = voice_mod.VoicePushToTalkController()
    assert isinstance(ctrl._is_transcribing, threading.Event)
    assert not ctrl._is_transcribing.is_set()

    fake_now = 100.0
    monkeypatch.setattr(voice_mod.time, "monotonic", lambda: fake_now)
    indata = np.zeros((16, 1), dtype=np.float32)

    with caplog.at_level(logging.WARNING, logger="bilgedive.voice.voice_ptt"):
        ctrl._audio_callback(indata, 16, None, "input overflow")
        fake_now += 1.0
        ctrl._audio_callback(indata, 16, None, "input overflow")
        fake_now += 1.0
        ctrl._audio_callback(indata, 16, None, "input overflow")
        # 5 sn dolmadan yalnızca 1 kez loglanmalı
        assert len(caplog.records) == 1

        fake_now += 5.0
        ctrl._audio_callback(indata, 16, None, "input overflow")
        assert len(caplog.records) == 2
        assert "+2 bastırıldı" in caplog.records[-1].getMessage()


@pytest.mark.asyncio
async def test_kill_switch_wraps_on_trigger_with_call_soon_threadsafe() -> None:
    import asyncio
    from bilgedive.observability.kill_switch import WindowsKillSwitch

    loop = asyncio.get_running_loop()
    kill_event = asyncio.Event()
    triggered: list[bool] = []
    scheduled_callbacks: list[object] = []

    orig_call_soon = loop.call_soon_threadsafe

    def spy_call_soon(cb, *args):
        scheduled_callbacks.append(cb)
        return orig_call_soon(cb, *args)

    loop.call_soon_threadsafe = spy_call_soon  # type: ignore[method-assign]
    try:
        ks = WindowsKillSwitch(
            loop=loop,
            kill_event=kill_event,
            on_trigger=lambda: triggered.append(True),
        )
        ks._dispatch_trigger()
        await asyncio.sleep(0.02)
    finally:
        loop.call_soon_threadsafe = orig_call_soon  # type: ignore[method-assign]

    assert kill_event.is_set()
    assert triggered == [True]
    assert len(scheduled_callbacks) == 2


def test_system_tray_set_idle_icon_resets_after_stop(qapp: QApplication, tmp_path: Path) -> None:
    from bilgedive.ui.system_tray import AgentSystemTray

    pill = FloatingCommandPill()
    tray = AgentSystemTray(pill=pill, log_dir=tmp_path)
    tray._on_stop_clicked()
    tray.set_idle_icon()
    assert tray.tray.toolTip() == "BilgeDive — Hazır"
    tray.hide()
    pill.close()


@pytest.mark.asyncio
async def test_run_gui_app_voice_waits_for_kill_switch_and_resets_tray_on_goal_error(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import argparse
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    import bilgedive.main_gui as main_gui_mod
    import bilgedive.voice.voice_ptt as voice_mod

    # 1. Kill switch başarısız olursa voice.start() hiç çağrılmamalı
    start_order: list[str] = []

    class FakeVoice:
        def __init__(self, **_kw) -> None:
            self.transcript_ready = MagicMock()
            self.listening_changed = MagicMock()
            self.transcribing_changed = MagicMock()
            self.voice_error = MagicMock()

        def start(self) -> None:
            start_order.append("voice.start")

        def stop(self) -> None:
            start_order.append("voice.stop")

        def set_ui_pressed(self, _v: bool) -> None:
            pass

    class FailingKillSwitch:
        def __init__(self, **_kw) -> None:
            self.is_active = False

        def start(self) -> None:
            start_order.append("kill_switch.start")
            raise RuntimeError("hotkey conflict")

        def stop(self) -> None:
            pass

    class FakeExecutor:
        def __init__(self, **_kw) -> None:
            self.deskdive = None
            self.is_deskdive_ready = False
            self.deskdive_error = None

        async def start(self) -> None:
            pass

        async def close(self) -> None:
            pass

    monkeypatch.setattr(voice_mod, "VoicePushToTalkController", FakeVoice)
    monkeypatch.setattr(main_gui_mod, "WindowsKillSwitch", FailingKillSwitch)
    monkeypatch.setattr(main_gui_mod, "CompositeExecutor", FakeExecutor)

    # config dosyaları için workspace'i hazırla
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "policies.example.yaml").write_text("profile: balanced\n", encoding="utf-8")
    (tmp_path / "config" / "models.example.yaml").write_text("active_mode: free_only\n", encoding="utf-8")

    args = argparse.Namespace(
        workspace=tmp_path,
        deskdive_cmd=None,
        log_dir=tmp_path / "logs",
        enable_voice=True,
        whisper_model="small",
        audit_port=18765,
        no_audit_web=True,
        max_steps=5,
    )

    async def _quit_soon() -> None:
        await asyncio.sleep(0.05)
        qapp.aboutToQuit.emit()

    quitter = asyncio.create_task(_quit_soon())
    await main_gui_mod.run_gui_app(qapp, args)
    await quitter

    assert "kill_switch.start" in start_order
    assert "voice.start" not in start_order

    # 2. Görev hata fırlatsa bile tray.set_idle_icon() finally bloğunda çağrılmalı
    tray_events: list[str] = []

    class OKKillSwitch:
        def __init__(self, **_kw) -> None:
            self.is_active = True

        def start(self) -> None:
            start_order.append("ok_kill_switch.start")

        def stop(self) -> None:
            pass

    class SpyTray:
        def __init__(self, **_kw) -> None:
            self.settings_requested = MagicMock()
            self.stop_requested = MagicMock()
            self.quit_requested = MagicMock()
            self.privacy_mode_changed = MagicMock()

        def set_active_icon(self) -> None:
            tray_events.append("active")

        def set_idle_icon(self) -> None:
            tray_events.append("idle")

        def hide(self) -> None:
            pass

    class ExplodingOrchestrator(main_gui_mod.GUIAwareOrchestrator):
        async def run_task(self, ctx):
            raise RuntimeError("boom")

    created_pills: list[FloatingCommandPill] = []
    orig_pill = main_gui_mod.FloatingCommandPill

    def _capture_pill(*p_args, **p_kwargs):
        p = orig_pill(*p_args, **p_kwargs)
        created_pills.append(p)
        return p

    monkeypatch.setattr(main_gui_mod, "WindowsKillSwitch", OKKillSwitch)
    monkeypatch.setattr(main_gui_mod, "AgentSystemTray", SpyTray)
    monkeypatch.setattr(main_gui_mod, "GUIAwareOrchestrator", ExplodingOrchestrator)
    monkeypatch.setattr(main_gui_mod, "FloatingCommandPill", _capture_pill)

    async def _trigger_goal_and_quit() -> None:
        await asyncio.sleep(0.05)
        created_pills[-1].goal_submitted.emit("hata veren görev")
        await asyncio.sleep(0.08)
        qapp.aboutToQuit.emit()

    start_order.clear()
    driver = asyncio.create_task(_trigger_goal_and_quit())
    await main_gui_mod.run_gui_app(qapp, args)
    await driver

    assert start_order.index("ok_kill_switch.start") < start_order.index("voice.start")
    assert tray_events == ["active", "idle"]
