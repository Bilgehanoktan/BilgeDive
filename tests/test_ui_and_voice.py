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
