"""PolicyEngine risk, gizlilik, profil ve onay zaman aşımı testleri."""

import asyncio
import pytest

from bilgedive.core.models import (
    Observation,
    PolicyDecision,
    PolicyVerdict,
    ProposedAction,
    RiskTier,
)
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine, PolicyProfile


@pytest.fixture
def engine() -> PolicyEngine:
    cfg = PolicyConfig(
        profile=PolicyProfile.CONFIRM_DESTRUCTIVE,
        approval_ttl_sec=1.0,
        blocked_processes={"keepass.exe"},
        blocked_window_keywords=("internet bankacılığı", "şifre", "incognito"),
        trusted_processes_for_tier2={"notepad.exe", "code.exe"},
        tool_tiers={
            "deskdive.desktop_observe": RiskTier.READ_ONLY,
            "deskdive.overlay_annotate": RiskTier.LOW,
            "deskdive.desktop_act": RiskTier.MEDIUM,
            "dev.git_push": RiskTier.HIGH,
        },
        high_risk_keywords=("sil", "delete", "gönder", "--force"),
        high_risk_hotkeys={"alt+f4"},
    )
    return PolicyEngine(config=cfg)


def test_blocked_process_is_denied(engine: PolicyEngine) -> None:
    obs = Observation(active_window="Kasa", process_name="KeePass.exe")
    action = ProposedAction(tool="deskdive.desktop_observe", args={}, model_route="ollama/test")
    decision = engine.evaluate(action, obs)
    assert decision.verdict == PolicyVerdict.DENY
    assert decision.tier == RiskTier.HIGH


def test_sensitive_window_title_is_denied(engine: PolicyEngine) -> None:
    obs_tr = Observation(active_window="X Bankası - İnternet Bankacılığı", process_name="chrome.exe")
    obs_en = Observation(active_window="Chrome - INCOGNITO", process_name="chrome.exe")
    action = ProposedAction(tool="deskdive.desktop_act", args={"action": "click", "target": "Devam"}, model_route="ollama/test")
    assert engine.evaluate(action, obs_tr).verdict == PolicyVerdict.DENY
    assert engine.evaluate(action, obs_en).verdict == PolicyVerdict.DENY


def test_tier2_trusted_vs_untrusted_process(engine: PolicyEngine) -> None:
    action = ProposedAction(tool="deskdive.desktop_act", args={"action": "click", "target": "Kaydet"}, model_route="ollama/test")
    trusted = Observation(active_window="Notlar", process_name="notepad.exe")
    untrusted = Observation(active_window="Bilinmeyen", process_name="other.exe")
    assert engine.evaluate(action, trusted).verdict == PolicyVerdict.ALLOW
    assert engine.evaluate(action, untrusted).verdict == PolicyVerdict.REQUIRE_APPROVAL


def test_high_risk_keyword_and_hotkey_inside_desktop_act(engine: PolicyEngine) -> None:
    obs = Observation(active_window="Notlar", process_name="notepad.exe")
    act_del = ProposedAction(tool="deskdive.desktop_act", args={"action": "click", "target": "Dosyayı Sil"}, model_route="ollama/test")
    dec_del = engine.evaluate(act_del, obs)
    assert dec_del.tier == RiskTier.HIGH
    assert dec_del.verdict == PolicyVerdict.REQUIRE_APPROVAL

    act_hk = ProposedAction(tool="deskdive.desktop_act", args={"action": "hotkey", "keys": "F4 + Alt"}, model_route="ollama/test")
    assert engine.evaluate(act_hk, obs).verdict == PolicyVerdict.REQUIRE_APPROVAL


def test_git_push_and_unknown_tool_require_approval(engine: PolicyEngine) -> None:
    obs = Observation(active_window="VS Code", process_name="code.exe")
    push = ProposedAction(tool="dev.git_push", args={"remote": "origin"}, model_route="ollama/test")
    unknown = ProposedAction(tool="custom.unknown_tool", args={}, model_route="ollama/test")
    assert engine.evaluate(push, obs).verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert engine.evaluate(unknown, obs).verdict == PolicyVerdict.REQUIRE_APPROVAL


def test_step_by_step_profile_requires_approval_for_low_tier() -> None:
    cfg = PolicyConfig(
        profile=PolicyProfile.STEP_BY_STEP,
        tool_tiers={"deskdive.overlay_annotate": RiskTier.LOW},
    )
    eng = PolicyEngine(cfg)
    obs = Observation(active_window="Notlar", process_name="notepad.exe")
    act = ProposedAction(tool="deskdive.overlay_annotate", args={"message": "Merhaba"}, model_route="ollama/test")
    assert eng.evaluate(act, obs).verdict == PolicyVerdict.REQUIRE_APPROVAL


@pytest.mark.asyncio
async def test_request_approval_timeout_returns_false() -> None:
    async def slow_handler(_action: ProposedAction, _decision: PolicyDecision) -> bool:
        await asyncio.sleep(2.0)
        return True

    eng = PolicyEngine(config=PolicyConfig(approval_ttl_sec=0.05), approval_handler=slow_handler)
    action = ProposedAction(tool="dev.git_push", args={}, model_route="ollama/test")
    decision = PolicyDecision(
        tier=RiskTier.HIGH,
        verdict=PolicyVerdict.REQUIRE_APPROVAL,
        reason="Test",
        approval_ttl_sec=0.05,
    )
    assert await eng.request_approval(action, decision) is False
