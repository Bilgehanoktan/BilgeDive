"""P0 (odak/hedef güvenliği, sonuç doğrulama) ve P1 (süre/izleme, UWP kapsamlı onay) testleri."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from bilgedive.control.win32_focus import ForegroundSnapshot
from bilgedive.core.models import (
    AgentState,
    Observation,
    PolicyVerdict,
    ProposedAction,
    RiskTier,
    TaskContext,
)
from bilgedive.core.orchestrator import HybridOrchestrator, verify_goal_completion
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine, PolicyProfile


class MemAudit:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def log_step(self, payload: dict) -> None:
        self.events.append(payload)


def test_p0_verify_goal_completion_rejects_false_positives_and_accepts_verified() -> None:
    # 1. Hesap Makinesi: 0 iken reddet, 9.386 iken kabul et
    obs_calc_zero = Observation(
        active_window="Hesap Makinesi",
        process_name="ApplicationFrameHost.exe",
        real_app_name="CalculatorApp.exe",
        uia_tree={"calculator_result": "Ekran değeri 0"},
    )
    ok0, msg0 = verify_goal_completion("Hesap Makinesi ile 247 × 38 hesapla", obs_calc_zero)
    assert ok0 is False
    assert "Doğrulanamadı" in msg0 and "9386" in msg0

    obs_calc_ok = Observation(
        active_window="Hesap Makinesi",
        process_name="ApplicationFrameHost.exe",
        real_app_name="CalculatorApp.exe",
        uia_tree={"calculator_result": "Ekran değeri 9.386"},
    )
    ok1, _ = verify_goal_completion("Hesap Makinesi ile 247 × 38 hesapla", obs_calc_ok)
    assert ok1 is True

    # 2. Not Defteri Türkçe metin doğrulaması
    obs_np_wrong = Observation(
        active_window="Adsız, Not Defteri",
        process_name="Notepad.exe",
        real_app_name="Notepad.exe",
        uia_tree={"editor_text": "BILGEDIVE TEST"},
    )
    ok_np0, msg_np0 = verify_goal_completion(
        'Yeni boş belgeye "BilgeDive test: çığ şükrü 123" yaz; kaydetme', obs_np_wrong
    )
    assert ok_np0 is False
    assert "Doğrulanamadı" in msg_np0

    obs_np_ok = Observation(
        active_window="Adsız, Not Defteri",
        process_name="Notepad.exe",
        real_app_name="Notepad.exe",
        uia_tree={"editor_text": "BilgeDive test: çığ şükrü 123"},
    )
    ok_np1, _ = verify_goal_completion(
        'Yeni boş belgeye "BilgeDive test: çığ şükrü 123" yaz; kaydetme', obs_np_ok
    )
    assert ok_np1 is True

    # 3. Dosya Gezgini İndirilenler doğrulaması
    obs_exp_home = Observation(
        active_window="Giriş - Dosya Gezgini",
        process_name="explorer.exe",
        real_app_name="explorer.exe",
        uia_tree={"explorer_location": "Giriş"},
    )
    ok_e0, msg_e0 = verify_goal_completion("Dosya Gezgini'nde İndirilenler klasörünü aç", obs_exp_home)
    assert ok_e0 is False
    assert "Doğrulanamadı" in msg_e0

    obs_exp_dl = Observation(
        active_window="İndirilenler - Dosya Gezgini",
        process_name="explorer.exe",
        real_app_name="explorer.exe",
        uia_tree={"explorer_location": "İndirilenler"},
    )
    ok_e1, _ = verify_goal_completion("Dosya Gezgini'nde İndirilenler klasörünü aç", obs_exp_dl)
    assert ok_e1 is True


@pytest.mark.asyncio
async def test_p0_blank_document_guard_blocks_writing_into_named_file() -> None:
    executed: list[str] = []

    class NamedFileExec:
        async def observe(self) -> Observation:
            return Observation(
                active_window="BilgeDive-Canli-Test-Plani.txt, Not Defteri",
                process_name="Notepad.exe",
                real_app_name="Notepad.exe",
                active_tab="BilgeDive-Canli-Test-Plani.txt",
                hwnd=999,
            )

        async def execute(self, action: ProposedAction) -> dict:
            executed.append(action.tool)
            return {"ok": True, "result": {}, "error": None}

    class WriteRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": {"text": "BilgeDive test: çığ şükrü 123"}},
                model_route="ollama/test",
            )

    audit = MemAudit()
    policy = PolicyEngine(
        PolicyConfig(
            profile=PolicyProfile.AUTONOMOUS,
            tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        )
    )
    orch = HybridOrchestrator(
        executor=NamedFileExec(),
        router=WriteRouter(),
        policy=policy,
        audit=audit,
        kill_event=asyncio.Event(),
    )
    res = await orch.run_task(
        TaskContext(task_id="t_blank", goal='Yeni boş belgeye "BilgeDive test: çığ şükrü 123" yaz', max_steps=4)
    )
    assert res.state == AgentState.ABORTED
    assert executed == []
    assert any(e.get("event") == "FOCUS_TARGET_MISMATCH" for e in audit.events)


@pytest.mark.asyncio
async def test_p0_post_approval_focus_drift_blocks_execution() -> None:
    executed: list[str] = []

    async def approve(_a: ProposedAction, _d) -> bool:
        return True

    class FocusExec:
        async def observe(self) -> Observation:
            return Observation(
                active_window="Hesap Makinesi",
                process_name="ApplicationFrameHost.exe",
                real_app_name="CalculatorApp.exe",
                hwnd=1001,
            )

        async def execute(self, action: ProposedAction) -> dict:
            executed.append(action.tool)
            return {"ok": True, "result": {}, "error": None}

    class TypeRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": {"text": "247*38="}},
                model_route="ollama/test",
            )

    audit = MemAudit()
    policy = PolicyEngine(
        PolicyConfig(
            profile=PolicyProfile.CONFIRM_DESTRUCTIVE,
            tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        ),
        approval_handler=approve,
    )
    orch = HybridOrchestrator(
        executor=FocusExec(),
        router=TypeRouter(),
        policy=policy,
        audit=audit,
        kill_event=asyncio.Event(),
    )
    drifted = ForegroundSnapshot(hwnd=2002, title="Başka Pencere", process_name="other.exe", real_app_name="other.exe")
    with patch("bilgedive.core.orchestrator.get_foreground_snapshot", return_value=drifted):
        res = await orch.run_task(TaskContext(task_id="t_drift", goal="247 * 38 hesapla", max_steps=4))

    assert res.state == AgentState.ABORTED
    assert executed == []
    assert any(e.get("event") == "POST_APPROVAL_FOCUS_DRIFT" for e in audit.events)


def test_p1_applicationframehost_never_blindly_trusted_and_shows_real_app() -> None:
    cfg = PolicyConfig(
        profile=PolicyProfile.CONFIRM_DESTRUCTIVE,
        trusted_processes_for_tier2={"applicationframehost.exe", "notepad.exe"},
        tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
    )
    eng = PolicyEngine(cfg)
    obs_uwp = Observation(
        active_window="Hesap Makinesi",
        process_name="ApplicationFrameHost.exe",
        real_app_name="CalculatorApp.exe",
    )
    dec = eng.evaluate(ProposedAction(tool="deskdive.desktop_act", args={"action": {"text": "5"}}, model_route="t"), obs_uwp)
    assert dec.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert "CalculatorApp.exe" in dec.reason


@pytest.mark.asyncio
async def test_p1_scoped_tier2_approval_reuses_same_hwnd_and_logs_timings() -> None:
    approvals: list[str] = []

    async def approve(action: ProposedAction, _d) -> bool:
        approvals.append(action.tool)
        return True

    class CalcExec:
        def __init__(self) -> None:
            self.step = 0

        async def observe(self) -> Observation:
            self.step += 1
            disp = "Ekran değeri 9.386" if self.step >= 4 else "Ekran değeri 247"
            return Observation(
                active_window="Hesap Makinesi",
                process_name="ApplicationFrameHost.exe",
                real_app_name="CalculatorApp.exe",
                hwnd=5555,
                uia_tree={"calculator_result": disp},
            )

        async def execute(self, action: ProposedAction) -> dict:
            return {"ok": True, "result": {"sent": True}, "error": None}

    actions = iter(
        [
            ProposedAction(tool="deskdive.desktop_act", args={"action": {"text": "247"}}, model_route="t"),
            ProposedAction(tool="deskdive.desktop_act", args={"action": {"text": "*38="}}, model_route="t"),
            ProposedAction(tool="", args={}, is_final=True, rationale="9386 hesaplandı.", model_route="t"),
        ]
    )

    class CalcRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return next(actions)

    audit = MemAudit()
    policy = PolicyEngine(
        PolicyConfig(
            profile=PolicyProfile.CONFIRM_DESTRUCTIVE,
            tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        ),
        approval_handler=approve,
    )
    orch = HybridOrchestrator(
        executor=CalcExec(),
        router=CalcRouter(),
        policy=policy,
        audit=audit,
        kill_event=asyncio.Event(),
    )
    same_snap = ForegroundSnapshot(
        hwnd=5555,
        title="Hesap Makinesi",
        process_name="ApplicationFrameHost.exe",
        real_app_name="CalculatorApp.exe",
    )
    with patch("bilgedive.core.orchestrator.get_foreground_snapshot", return_value=same_snap):
        res = await orch.run_task(TaskContext(task_id="t_scope", goal="Hesap Makinesi 247 × 38", max_steps=5))

    assert res.state == AgentState.DONE
    # Aynı hwnd + gerçek uygulama (CalculatorApp.exe) + text eylemi için yalnız 1 onay!
    assert len(approvals) == 1
    step_logs = [e for e in audit.events if "timings_ms" in e and e.get("tool") == "deskdive.desktop_act"]
    assert len(step_logs) == 2
    assert step_logs[0]["approval"] == "APPROVED_BY_USER"
    assert step_logs[1]["approval"] == "APPROVED_SCOPED_TASK"
    assert set(step_logs[0]["timings_ms"].keys()) == {"observe", "plan", "policy", "execute", "verify", "total"}
    assert "focus" in step_logs[0] and "action" in step_logs[0] and "verification" in step_logs[0]


def test_router_normalizes_short_launch_app_to_deskdive_desktop_act() -> None:
    from bilgedive.router.hybrid_router import HybridModelRouter

    act = HybridModelRouter._parse_action(
        {"is_final": False, "tool": "launch_app", "args": {"target": "calc"}, "rationale": "Aç"},
        route="ollama/test",
        tier_name="local_free",
    )
    assert act.tool == "deskdive.desktop_act"
    assert act.args["update"]["semantic_action"]["intent"] == "launch_app"
    assert act.args["update"]["semantic_action"]["target"] == "calc"


@pytest.mark.asyncio
async def test_orchestrator_aborts_instead_of_done_when_all_tools_failed() -> None:
    """Tüm gerçek araç adımları başarısız olduysa model is_final=true dönse bile DONE (Tamamlandı) yerine ABORTED olmalı."""

    class FailExec:
        async def observe(self) -> Observation:
            return Observation(active_window="Excel", process_name="EXCEL.EXE", hwnd=111)

        async def execute(self, action: ProposedAction) -> dict:
            return {"ok": False, "result": None, "error": "Açık bir yerel Excel (.xlsx/.xlsm) dosyası bulunamadı."}

    actions = iter(
        [
            ProposedAction(tool="desktop.inspect_active_excel", args={}, model_route="t"),
            ProposedAction(
                tool="",
                args={},
                is_final=True,
                rationale="Açık bir Excel dosyası bulunamadığı için işlem tamamlanamadı.",
                model_route="t",
            ),
        ]
    )

    class GiveUpRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return next(actions)

    audit = MemAudit()
    policy = PolicyEngine(
        PolicyConfig(
            profile=PolicyProfile.CONFIRM_DESTRUCTIVE,
            tool_tiers={"desktop.inspect_active_excel": RiskTier.READ_ONLY},
        )
    )
    orch = HybridOrchestrator(
        executor=FailExec(),
        router=GiveUpRouter(),
        policy=policy,
        audit=audit,
        kill_event=asyncio.Event(),
    )
    res = await orch.run_task(TaskContext(task_id="t_fail_done", goal="ekrandaki exceli incele", max_steps=4))
    assert res.state == AgentState.ABORTED
    assert any(e.get("event") == "TASK_FAILED_NO_SUCCESSFUL_STEP" for e in audit.events)
