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
