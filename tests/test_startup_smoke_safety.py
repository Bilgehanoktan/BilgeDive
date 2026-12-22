"""Açılış güvenlik kapısı, smoke çıkış kodları ve taslak/meşguliyet koruması testleri."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bilgedive import cli
from bilgedive.core.composite_executor import CompositeExecutor
from bilgedive.core.models import Observation, ProposedAction
from bilgedive.main_gui import StartupReadiness, evaluate_goal_submission
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine


def test_startup_readiness_blocks_execution_when_kill_switch_missing() -> None:
    readiness = StartupReadiness(
        kill_switch_ready=False,
        kill_switch_error="RegisterHotKey başarısız (Win32 hata: 1409).",
        deskdive_ready=True,
    )
    assert readiness.blocks_execution() is True
    warning = readiness.startup_warning()
    assert warning is not None
    assert "Ctrl+Alt+K" in warning
    assert "engellendi" in warning

    verdict, msg = evaluate_goal_submission(
        readiness=readiness,
        is_busy=False,
        source="text",
        has_input_draft=False,
    )
    assert verdict == "blocked_unsafe"
    assert msg is not None and "engellendi" in msg


def test_startup_readiness_warns_when_deskdive_failed_but_allows_non_desktop() -> None:
    readiness = StartupReadiness(
        kill_switch_ready=True,
        deskdive_ready=False,
        deskdive_error="deskdive.exe bulunamadı",
    )
    assert readiness.blocks_execution() is False
    warning = readiness.startup_warning()
    assert warning is not None
    assert "DeskDive" in warning
    assert "deskdive.exe bulunamadı" in warning


def test_voice_goal_ignored_when_input_draft_exists_even_if_idle() -> None:
    ready = StartupReadiness(kill_switch_ready=True, deskdive_ready=True)

    verdict_idle, msg_idle = evaluate_goal_submission(
        readiness=ready,
        is_busy=False,
        source="voice",
        has_input_draft=True,
    )
    assert verdict_idle == "ignored_draft"
    assert msg_idle is not None and "taslak" in msg_idle.lower()

    verdict_busy_text, _ = evaluate_goal_submission(
        readiness=ready,
        is_busy=True,
        source="text",
        has_input_draft=False,
    )
    assert verdict_busy_text == "ignored_busy"

    verdict_ok, msg_ok = evaluate_goal_submission(
        readiness=ready,
        is_busy=False,
        source="voice",
        has_input_draft=False,
    )
    assert verdict_ok == "accept"
    assert msg_ok is None


@pytest.mark.asyncio
async def test_composite_executor_records_deskdive_start_error(tmp_path: Path) -> None:
    fake_deskdive = MagicMock()
    fake_deskdive.start = AsyncMock(side_effect=RuntimeError("spawn failed"))
    policy = PolicyEngine(PolicyConfig())
    executor = CompositeExecutor(workspace=tmp_path, policy=policy, deskdive=fake_deskdive)

    await executor.start()
    assert executor.is_deskdive_ready is False
    assert executor.deskdive_error == "spawn failed"

    res = await executor.execute(ProposedAction(tool="deskdive.desktop_act", args={}, model_route="test"))
    assert res["ok"] is False
    assert "spawn failed" in str(res["error"])


@pytest.mark.asyncio
async def test_smoke_returns_nonzero_on_ollama_or_deskdive_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class FailingAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str):
            raise RuntimeError("connection refused")

    with (
        patch.object(cli, "resolve_deskdive_binary", return_value=None),
        patch.object(cli.httpx, "AsyncClient", FailingAsyncClient),
    ):
        rc = await cli._run_live_smoke(tmp_path)

    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    assert "ollama_unreachable" in out["failures"]
    assert "deskdive_binary_missing" in out["failures"]
    assert out["ollama_health"]["ok"] is False
    assert out["deskdive_observe"]["ok"] is False


@pytest.mark.asyncio
async def test_smoke_returns_zero_when_all_checks_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class OkResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"models": [{"name": "qwen2.5-coder:3b"}]}

    class OkAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str):
            return OkResp()

    fake_exec = MagicMock()
    fake_exec.start = AsyncMock()
    fake_exec.close = AsyncMock()
    fake_exec.session_status = AsyncMock(return_value={"state": "ready"})
    fake_exec.observe = AsyncMock(
        return_value=Observation(
            active_window="Test",
            process_name="notepad.exe",
            screenshot_b64="AAA",
            privacy_blocked=False,
        )
    )
    fake_exec.last_envelope = {"observation_id": 1}

    with (
        patch.object(cli, "resolve_deskdive_binary", return_value="deskdive.exe"),
        patch.object(cli.httpx, "AsyncClient", OkAsyncClient),
        patch.object(cli, "DeskDiveMCPExecutor", return_value=fake_exec),
    ):
        rc = await cli._run_live_smoke(tmp_path)

    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["failures"] == []
    assert out["ollama_health"]["ok"] is True
    assert out["deskdive_observe"]["ok"] is True


@pytest.mark.asyncio
async def test_orchestrator_plus_composite_executor_asks_approval_only_once(tmp_path: Path) -> None:
    import asyncio
    from bilgedive.core.models import AgentState, RiskTier, TaskContext
    from bilgedive.core.orchestrator import HybridOrchestrator

    approvals: list[str] = []

    async def fake_approve(action: ProposedAction, decision) -> bool:
        approvals.append(action.tool)
        return True

    cfg = PolicyConfig(tool_tiers={"dev.write_file": RiskTier.HIGH})
    policy = PolicyEngine(cfg, approval_handler=fake_approve)
    executor = CompositeExecutor(workspace=tmp_path, policy=policy, deskdive=None)

    actions = iter(
        [
            ProposedAction(
                tool="dev.write_file",
                args={"path": "hello.txt", "content": "ok"},
                model_route="ollama/test",
            ),
            ProposedAction(tool="", args={}, is_final=True, rationale="Tamamlandı", model_route="ollama/test"),
        ]
    )

    class TwoStepRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return next(actions)

    events: list[dict] = []

    class MemAudit:
        def log_step(self, payload: dict) -> None:
            events.append(payload)

    orch = HybridOrchestrator(
        executor=executor,
        router=TwoStepRouter(),
        policy=policy,
        audit=MemAudit(),
        kill_event=asyncio.Event(),
    )
    ctx = TaskContext(task_id="t_once", goal="hello.txt yaz", max_steps=5)
    res = await orch.run_task(ctx)
    assert res.state == AgentState.DONE
    # Orchestrator onay istedikten sonra DevBridge ikinci kez onay istememeli!
    assert approvals == ["dev.write_file"]
    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "ok"


@pytest.mark.asyncio
async def test_repeated_identical_failure_aborts_without_second_approval() -> None:
    import asyncio
    from bilgedive.core.models import AgentState, RiskTier, TaskContext
    from bilgedive.core.orchestrator import HybridOrchestrator

    approvals: list[str] = []

    async def fake_approve(action: ProposedAction, decision) -> bool:
        approvals.append(action.tool)
        return True

    cfg = PolicyConfig(tool_tiers={"deskdive.desktop_act": RiskTier.HIGH})
    policy = PolicyEngine(cfg, approval_handler=fake_approve)

    class AlwaysFailExec:
        async def observe(self) -> Observation:
            return Observation(active_window="Test", process_name="notepad.exe", uia_tree={"s": 1})

        async def execute(self, action: ProposedAction) -> dict:
            return {"ok": False, "result": None, "error": "missing field target"}

    class LoopRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": {"click": {"at": {"x": 0.5, "y": 0.5}}}},
                model_route="ollama/test",
            )

    events: list[dict] = []

    class MemAudit:
        def log_step(self, payload: dict) -> None:
            events.append(payload)

    orch = HybridOrchestrator(
        executor=AlwaysFailExec(),
        router=LoopRouter(),
        policy=policy,
        audit=MemAudit(),
        kill_event=asyncio.Event(),
    )
    ctx = TaskContext(task_id="t_loop", goal="Tıkla", max_steps=10)
    res = await orch.run_task(ctx)
    assert res.state == AgentState.ABORTED
    assert len(approvals) == 1
    assert res.final_message is not None and "tekrar onay istenmeden durduruldu" in res.final_message
    assert any(e.get("event") == "REPEATED_FAILURE_ABORTED" for e in events)


def test_normalize_desktop_act_args_converts_legacy_formats() -> None:
    from bilgedive.control.deskdive_mcp import normalize_desktop_act_args

    click_norm = normalize_desktop_act_args({"action": {"click": {"at": {"x": 0.4, "y": 0.6}}}})
    assert click_norm["action"]["click"] == {
        "target": {"point": {"x": 0.4, "y": 0.6}},
        "button": "left",
        "count": 1,
    }

    text_norm = normalize_desktop_act_args({"action": {"text": {"value": "BILGEDIVE TEST"}}})
    assert text_norm["action"]["text"] == "BILGEDIVE TEST"

    key_norm = normalize_desktop_act_args({"action": {"key": {"combo": "ctrl+s"}}})
    assert key_norm["action"]["key"] == {"chord": ["Control", "s"]}


@pytest.mark.asyncio
async def test_readonly_tool_repeat_finalizes_cleanly_without_15_step_loop(tmp_path: Path) -> None:
    import asyncio
    from bilgedive.core.models import AgentState, RiskTier, TaskContext
    from bilgedive.core.orchestrator import HybridOrchestrator

    cfg = PolicyConfig(tool_tiers={"dev.git_status": RiskTier.READ_ONLY})
    policy = PolicyEngine(cfg)
    executor = CompositeExecutor(workspace=tmp_path, policy=policy, deskdive=None)

    class StuckGitRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return ProposedAction(
                tool="dev.git_status",
                args={},
                rationale="Git durumu alındı.",
                model_route="ollama/test",
            )

    events: list[dict] = []

    class MemAudit:
        def log_step(self, payload: dict) -> None:
            events.append(payload)

    orch = HybridOrchestrator(
        executor=executor,
        router=StuckGitRouter(),
        policy=policy,
        audit=MemAudit(),
        kill_event=asyncio.Event(),
    )
    ctx = TaskContext(task_id="t_ro", goal="git durumu", max_steps=15)
    res = await orch.run_task(ctx)
    assert res.state == AgentState.DONE
    assert res.step_index == 2
    assert any(e.get("event") == "READONLY_REPEAT_FINALIZED" for e in events)


def test_policy_engine_catches_v042_key_chord_high_risk_hotkey() -> None:
    from bilgedive.core.models import PolicyVerdict, RiskTier

    cfg = PolicyConfig(
        trusted_processes_for_tier2={"notepad.exe"},
        tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        high_risk_hotkeys={"alt+f4"},
    )
    eng = PolicyEngine(cfg)
    obs = Observation(active_window="Notlar", process_name="notepad.exe")
    act = ProposedAction(
        tool="deskdive.desktop_act",
        args={"action": {"key": {"chord": ["Alt", "F4"]}}},
        model_route="ollama/test",
    )
    dec = eng.evaluate(act, obs)
    assert dec.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert dec.tier == RiskTier.HIGH


@pytest.mark.asyncio
async def test_composite_executor_leaves_uia_tree_none_when_screenshot_present(tmp_path: Path) -> None:
    from bilgedive.control.win32_focus import ForegroundSnapshot

    fake_deskdive = MagicMock()
    fake_deskdive.start = AsyncMock()
    fake_deskdive.observe = AsyncMock(
        return_value=Observation(
            active_window="Excel - test.xlsx",
            process_name="EXCEL.EXE",
            uia_tree=None,
            screenshot_b64="JPEG_DATA",
        )
    )
    policy = PolicyEngine(PolicyConfig())
    executor = CompositeExecutor(workspace=tmp_path, policy=policy, deskdive=fake_deskdive)
    await executor.start()
    fake_fg = ForegroundSnapshot(hwnd=123, title="Excel - test.xlsx", process_name="EXCEL.EXE", real_app_name="EXCEL.EXE")
    with patch("bilgedive.core.composite_executor.get_foreground_snapshot", return_value=fake_fg):
        obs = await executor.observe()
    assert obs.screenshot_b64 == "JPEG_DATA"
    assert obs.uia_tree is None


def test_router_needs_vision_for_screen_inspection_goal_and_no_prompt_placeholder() -> None:
    from bilgedive.router.hybrid_router import HybridModelRouter, HybridRouterConfig, SYSTEM_PROMPT

    assert "Kullanıcıya gösterilecek doğrudan Türkçe yanıt veya sonuç özeti." not in SYSTEM_PROMPT
    router = HybridModelRouter(HybridRouterConfig())
    obs_with_meta = Observation(
        active_window="Notepad",
        process_name="notepad.exe",
        uia_tree=None,
        screenshot_b64="IMG",
    )
    # Saf görsel okuma sorusu -> Vision (True)
    assert router._needs_vision(obs_with_meta, "bu pencerede ne yazıyor") is True
    # Eylem, kod, PowerShell, Excel veya sohbet -> 7B planlayıcı (False)
    assert router._needs_vision(obs_with_meta, "ekrandaki exceli incele diğer sheetler ile uyuşmayan yapı var mı") is False
    assert router._needs_vision(obs_with_meta, "Not Defteri'ni aç ve BILGEDIVE TEST yaz") is False
    assert router._needs_vision(obs_with_meta, "Gemini kod yazsın powershell ile entegre et") is False
    assert router._needs_vision(obs_with_meta, "nasılsın") is False


@pytest.mark.asyncio
async def test_orchestrator_rejects_premature_step1_final_for_action_goal() -> None:
    import asyncio
    from bilgedive.core.models import AgentState, TaskContext
    from bilgedive.core.orchestrator import HybridOrchestrator

    class LazyRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return ProposedAction(
                tool="",
                args={},
                is_final=True,
                rationale="Not Defteri'ni açtım (sahte).",
                model_route="ollama/test",
            )

    class DummyExec:
        async def observe(self) -> Observation:
            return Observation(active_window="Desktop", process_name="explorer.exe")

        async def execute(self, action: ProposedAction) -> dict:
            return {"ok": True, "result": {}, "error": None}

    events: list[dict] = []

    class MemAudit:
        def log_step(self, payload: dict) -> None:
            events.append(payload)

    orch = HybridOrchestrator(
        executor=DummyExec(),
        router=LazyRouter(),
        policy=PolicyEngine(PolicyConfig()),
        audit=MemAudit(),
        kill_event=asyncio.Event(),
    )
    ctx = TaskContext(task_id="t_lazy", goal="Not Defteri'ni aç ve BILGEDIVE TEST yaz", max_steps=5)
    res = await orch.run_task(ctx)
    assert res.state == AgentState.ABORTED
    assert any(e.get("event") == "PREMATURE_FINAL_REJECTED" for e in events)
    assert res.final_message is not None and "tamamlanmadı" in res.final_message


@pytest.mark.asyncio
async def test_repeated_failure_stops_even_when_ui_changed_and_args_vary() -> None:
    import asyncio
    from bilgedive.core.models import AgentState, RiskTier, TaskContext
    from bilgedive.core.orchestrator import HybridOrchestrator

    approvals: list[str] = []

    async def fake_approve(action: ProposedAction, decision) -> bool:
        approvals.append(action.tool)
        return True

    policy = PolicyEngine(
        PolicyConfig(tool_tiers={"dev.delegate_agent": RiskTier.HIGH}),
        approval_handler=fake_approve,
    )

    class ChangingScreenFailExec:
        def __init__(self) -> None:
            self.tick = 0

        async def observe(self) -> Observation:
            self.tick += 1
            return Observation(
                active_window="Test",
                process_name="code.exe",
                screenshot_b64=f"FRAME_{self.tick}",
            )

        async def execute(self, action: ProposedAction) -> dict:
            return {"ok": False, "result": None, "error": "worker exit 55"}

    class SameArgsRouter:
        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            return ProposedAction(
                tool="dev.delegate_agent",
                args={"worker": "gemini_cli", "prompt": "aynı"},
                model_route="ollama/test",
            )

    class VaryingArgsRouter:
        def __init__(self) -> None:
            self.n = 0

        async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction:
            self.n += 1
            return ProposedAction(
                tool="dev.delegate_agent",
                args={"worker": "gemini_cli", "prompt": f"deneme {self.n}"},
                model_route="ollama/test",
            )

    events1: list[dict] = []
    orch1 = HybridOrchestrator(
        executor=ChangingScreenFailExec(),
        router=SameArgsRouter(),
        policy=policy,
        audit=type("A", (), {"log_step": lambda self, p: events1.append(p)})(),
        kill_event=asyncio.Event(),
    )
    r1 = await orch1.run_task(TaskContext(task_id="t_ui1", goal="gemini ile kod yaz", max_steps=8))
    assert r1.state == AgentState.ABORTED
    assert len(approvals) == 1
    assert any(e.get("event") == "REPEATED_FAILURE_ABORTED" for e in events1)

    approvals.clear()
    events2: list[dict] = []
    orch2 = HybridOrchestrator(
        executor=ChangingScreenFailExec(),
        router=VaryingArgsRouter(),
        policy=policy,
        audit=type("A", (), {"log_step": lambda self, p: events2.append(p)})(),
        kill_event=asyncio.Event(),
    )
    r2 = await orch2.run_task(TaskContext(task_id="t_ui2", goal="gemini ile kod yaz", max_steps=8))
    assert r2.state == AgentState.ABORTED
    assert len(approvals) == 2
    assert any(e.get("event") == "CONSECUTIVE_TOOL_FAILURE_ABORTED" for e in events2)


def test_excel_inspector_detects_missing_sheet_and_missing_primary_key(tmp_path: Path) -> None:
    import zipfile
    from bilgedive.dev_bridge.excel_inspector import inspect_xlsx_file

    xlsx_path = tmp_path / "demo.xlsx"
    with zipfile.ZipFile(xlsx_path, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Matris" sheetId="1" r:id="rId1"/>'
            '<sheet name="Personel" sheetId="2" r:id="rId2"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '</Relationships>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Sicil</t></is></c></row>'
            '<row r="2"><c r="A2"><f>COUNTIF(\'OlmayanSayfa\'!A2:A10, "X")</f><v>0</v></c></row>'
            '</sheetData></worksheet>',
        )
        z.writestr(
            "xl/worksheets/sheet2.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Sicil</t></is></c><c r="B1" t="inlineStr"><is><t>Adi Soyadi</t></is></c></row>'
            '<row r="2"><c r="B2" t="inlineStr"><is><t>MUSA</t></is></c></row>'
            '</sheetData></worksheet>',
        )

    rep = inspect_xlsx_file(xlsx_path)
    assert rep["ok"] is True
    assert rep["sheet_names"] == ["Matris", "Personel"]
    types = {m["type"] for m in rep["cross_sheet_mismatches"]}
    assert "missing_target_sheet" in types
    assert "missing_primary_key" in types


@pytest.mark.asyncio
async def test_composite_executor_runs_inspect_active_excel(tmp_path: Path) -> None:
    from bilgedive.core.models import RiskTier

    policy = PolicyEngine(PolicyConfig(tool_tiers={"desktop.inspect_active_excel": RiskTier.READ_ONLY}))
    executor = CompositeExecutor(workspace=tmp_path, policy=policy, deskdive=None)
    fake_report = {
        "ok": True,
        "workbook_name": "test.xlsx",
        "sheet_names": ["Özet", "Matris"],
        "formula_errors": [],
        "cross_sheet_mismatches": [],
        "sheets_summary": {"Özet": {"rows": 10, "formulas": 2, "errors": 0}},
        "cross_references_count": 1,
    }
    with patch("bilgedive.core.composite_executor.inspect_active_excel", return_value=fake_report):
        res = await executor.execute(ProposedAction(tool="desktop.inspect_active_excel", args={}, model_route="test"))
    assert res["ok"] is True
    assert res["result"]["workbook_name"] == "test.xlsx"
