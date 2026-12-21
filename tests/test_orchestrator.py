"""Orkestratör testleri: tam döngü, final audit logu, adım hafızası ve anlık kill_event iptali."""

import asyncio
import pytest

from bilgedive.core.models import (
    AgentState,
    Observation,
    ProposedAction,
    RiskTier,
    TaskContext,
)
from bilgedive.core.orchestrator import HybridOrchestrator
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine


class MemoryAudit:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def log_step(self, payload: dict) -> None:
        self.events.append(payload)


class FakeExecutor:
    def __init__(self, delay_sec: float = 0.0) -> None:
        self.delay_sec = delay_sec
        self.counter = 0

    async def observe(self) -> Observation:
        self.counter += 1
        return Observation(
            active_window="Notlar",
            process_name="notepad.exe",
            uia_tree={"tick": self.counter},
        )

    async def execute(self, action: ProposedAction) -> dict:
        if self.delay_sec:
            await asyncio.sleep(self.delay_sec)
        return {"ok": True, "result": {"tool": action.tool}, "error": None}


class TwoStepRouter:
    async def plan_next(self, ctx: TaskContext, _obs: Observation) -> ProposedAction:
        if not ctx.history:
            return ProposedAction(
                tool="deskdive.desktop_act",
                args={"action": "click", "target": "Kaydet"},
                model_route="ollama/qwen2.5-coder:7b",
            )
        return ProposedAction(
            tool="",
            args={},
            model_route="ollama/qwen2.5-coder:7b",
            rationale="Tamamlandı",
            is_final=True,
        )


@pytest.mark.asyncio
async def test_orchestrator_records_history_and_logs_task_done() -> None:
    policy = PolicyEngine(
        PolicyConfig(
            trusted_processes_for_tier2={"notepad.exe"},
            tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        )
    )
    audit = MemoryAudit()
    orch = HybridOrchestrator(
        executor=FakeExecutor(),
        router=TwoStepRouter(),
        policy=policy,
        audit=audit,
        kill_event=asyncio.Event(),
    )
    ctx = TaskContext(task_id="tsk_ok", goal="Notu kaydet")
    result = await orch.run_task(ctx)

    assert result.state == AgentState.DONE
    assert len(result.history) == 1
    assert result.history[0].ok is True
    assert any(e.get("event") == "TASK_DONE" for e in audit.events)


@pytest.mark.asyncio
async def test_orchestrator_cancels_inflight_step_immediately_on_kill_event() -> None:
    policy = PolicyEngine(
        PolicyConfig(
            trusted_processes_for_tier2={"notepad.exe"},
            tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        )
    )
    audit = MemoryAudit()
    kill_event = asyncio.Event()
    orch = HybridOrchestrator(
        executor=FakeExecutor(delay_sec=5.0),
        router=TwoStepRouter(),
        policy=policy,
        audit=audit,
        kill_event=kill_event,
    )

    async def trigger_kill() -> None:
        await asyncio.sleep(0.05)
        kill_event.set()

    killer = asyncio.create_task(trigger_kill())
    ctx = TaskContext(task_id="tsk_kill", goal="Uzun işlem")
    result = await asyncio.wait_for(orch.run_task(ctx), timeout=1.0)
    await killer

    assert result.state == AgentState.ABORTED
    assert any(e.get("event") == "KILL_SWITCH" for e in audit.events)
