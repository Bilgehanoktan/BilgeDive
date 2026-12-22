"""BilgeDive çekirdek orkestratör: anlık kill_event iptali, adım hafızası ve politika kapısı."""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Protocol, TypeVar

from bilgedive.core.models import (
    AgentState,
    Observation,
    PolicyDecision,
    PolicyVerdict,
    ProposedAction,
    StepRecord,
    TaskContext,
)
from bilgedive.core.state_machine import transition

T = TypeVar("T")


_ACTION_GOAL_HINTS: tuple[str, ...] = (
    "not defteri",
    "notepad",
    "uygulama",
    "tıkla",
    "tikla",
    "aç",
    "yaz",
    "çalıştır",
    "calistir",
    "kod",
    "powershell",
    "powersheel",
    "komut",
    "dosya",
    "excel",
    "sheet",
    "git",
    "test",
    "pytest",
    "entegre",
    "delege",
    "gemini",
    "oluştur",
    "olustur",
    "düzenle",
    "duzenle",
    "kaydet",
    "incele",
    "kontrol et",
)


def _goal_requires_tool_execution(goal: str) -> bool:
    gl = goal.replace("İ", "i").replace("I", "ı").lower().strip()
    if not gl:
        return False
    # Saf sohbet soruları araç gerektirmez
    if gl in {"nasılsın", "nasilsin", "merhaba", "selam", "kimsin", "ne yapabilirsin", "yardım", "yardim"}:
        return False
    return any(hint in gl for hint in _ACTION_GOAL_HINTS)


class KillSwitchTriggered(Exception):
    """Çalışan adım sırasında acil durdurma (kill_event) tetiklendi."""


class ExecutorPort(Protocol):
    async def observe(self) -> Observation: ...
    async def execute(self, action: ProposedAction) -> dict: ...


class RouterPort(Protocol):
    async def plan_next(self, ctx: TaskContext, obs: Observation) -> ProposedAction: ...


class PolicyPort(Protocol):
    def evaluate(self, action: ProposedAction, obs: Observation) -> PolicyDecision: ...
    async def request_approval(
        self, action: ProposedAction, decision: PolicyDecision
    ) -> bool: ...


class AuditPort(Protocol):
    def log_step(self, payload: dict) -> None: ...


class HybridOrchestrator:
    def __init__(
        self,
        executor: ExecutorPort,
        router: RouterPort,
        policy: PolicyPort,
        audit: AuditPort,
        kill_event: asyncio.Event,
        escalate_after_failures: int = 2,
    ) -> None:
        self.executor = executor
        self.router = router
        self.policy = policy
        self.audit = audit
        self.kill_event = kill_event
        self.escalate_after_failures = escalate_after_failures

    def _set_state(self, ctx: TaskContext, target: AgentState) -> None:
        ctx.state = transition(ctx.state, target)

    async def _await_cancellable(self, coro: Awaitable[T]) -> T:
        """Bekleyen adımı kill_event set edildiği anda iptal eder."""
        if self.kill_event.is_set():
            raise KillSwitchTriggered()

        work_task = asyncio.ensure_future(coro)
        kill_task = asyncio.create_task(self.kill_event.wait())
        try:
            done, _ = await asyncio.wait(
                {work_task, kill_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if kill_task in done:
                work_task.cancel()
                try:
                    await work_task
                except (asyncio.CancelledError, Exception):
                    pass
                raise KillSwitchTriggered()
            return work_task.result()
        finally:
            if not kill_task.done():
                kill_task.cancel()
                try:
                    await kill_task
                except asyncio.CancelledError:
                    pass

    async def run_task(self, ctx: TaskContext) -> TaskContext:
        self._set_state(ctx, AgentState.OBSERVING)
        premature_final_retries = 0

        try:
            while ctx.state not in (AgentState.DONE, AgentState.ABORTED):
                if self.kill_event.is_set():
                    raise KillSwitchTriggered()

                if ctx.step_index >= ctx.max_steps:
                    ctx.final_message = f"Maksimum adım sınırına ({ctx.max_steps}) ulaşıldı; görev durduruldu."
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {"task_id": ctx.task_id, "step": ctx.step_index, "event": "MAX_STEPS_EXCEEDED"}
                    )
                    break

                ctx.step_index += 1
                t0 = time.perf_counter()

                # 1. OBSERVING
                obs = await self._await_cancellable(self.executor.observe())
                if obs.privacy_blocked:
                    target = obs.process_name or obs.active_window or "Gizlilik Modu"
                    ctx.final_message = f"Gizlilik kalkanı aktif ({target}): gözlem ve eylem engellendi."
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "event": "PRIVACY_BLOCKED",
                            "process": obs.process_name,
                        }
                    )
                    break

                # 2. PLANNING
                self._set_state(ctx, AgentState.PLANNING)
                action = await self._await_cancellable(self.router.plan_next(ctx, obs))
                if action.is_final:
                    has_real_tool_step = any(not h.tool.startswith("_system.") for h in ctx.history)
                    if not has_real_tool_step and _goal_requires_tool_execution(ctx.goal):
                        if premature_final_retries < 1:
                            premature_final_retries += 1
                            ctx.history.append(
                                StepRecord(
                                    step=ctx.step_index,
                                    tool="_system.validator",
                                    args={},
                                    model_route=action.model_route,
                                    ok=False,
                                    ui_changed=False,
                                    error=(
                                        "HİÇBİR ARAÇ ÇALIŞTIRILMADAN is_final=true REDDEDİLDİ! "
                                        "Kullanıcının isteğini gerçekten yerine getirmek için uygun bir araç çağır "
                                        "(deskdive.desktop_act, dev.write_file, dev.run_command, dev.delegate_agent, "
                                        "desktop.inspect_active_excel, dev.git_status vb.)."
                                    ),
                                )
                            )
                            action = await self._await_cancellable(self.router.plan_next(ctx, obs))
                        if action.is_final:
                            ctx.final_message = (
                                "Model hiçbir eylem/araç çalıştırmadan görevi bitirmeye çalıştı; görev tamamlanmadı."
                            )
                            self._set_state(ctx, AgentState.ABORTED)
                            self.audit.log_step(
                                {
                                    "task_id": ctx.task_id,
                                    "step": ctx.step_index,
                                    "route": action.model_route,
                                    "event": "PREMATURE_FINAL_REJECTED",
                                    "rationale": action.rationale,
                                }
                            )
                            break

                if action.is_final:
                    ctx.final_message = action.rationale
                    self._set_state(ctx, AgentState.DONE)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "route": action.model_route,
                            "tier_name": action.tier_name,
                            "event": "TASK_DONE",
                            "rationale": action.rationale,
                        }
                    )
                    break

                # 2.5 Tekrarlayan başarısız veya ilerlemesiz aksiyon devre kesicisi
                readonly_tools = {
                    "desktop.inspect_active_excel",
                    "dev.git_status",
                    "dev.read_file",
                    "github.repo_info",
                    "github.list_issues",
                    "github.list_prs",
                }
                repeated_readonly = (
                    next(
                        (
                            rec
                            for rec in reversed(ctx.history)
                            if rec.ok and rec.tool == action.tool and rec.args == action.args
                        ),
                        None,
                    )
                    if action.tool in readonly_tools
                    else None
                )
                if repeated_readonly is not None:
                    preview = (repeated_readonly.result_preview or action.rationale or "Bilgi alındı.")[:320]
                    ctx.final_message = action.rationale if action.rationale else preview
                    self._set_state(ctx, AgentState.DONE)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "tool": action.tool,
                            "event": "READONLY_REPEAT_FINALIZED",
                        }
                    )
                    break

                if (
                    ctx.history
                    and ctx.history[-1].ok
                    and not ctx.history[-1].ui_changed
                    and ctx.history[-1].tool == action.tool
                    and ctx.history[-1].args == action.args
                ):
                    ctx.final_message = (
                        f"Aynı aksiyon ({action.tool}) ekranı değiştirmediği için döngü durduruldu."
                    )
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "tool": action.tool,
                            "event": "REPEATED_NOOP_ABORTED",
                        }
                    )
                    break

                repeated_failure = next(
                    (
                        rec
                        for rec in reversed(ctx.history[-4:])
                        if not rec.ok
                        and rec.tool == action.tool
                        and rec.args == action.args
                    ),
                    None,
                )
                if repeated_failure is not None:
                    err_hint = f" Son hata: {repeated_failure.error}" if repeated_failure.error else ""
                    ctx.final_message = (
                        f"Aynı başarısız aksiyon tekrarlandı ({action.tool}); tekrar onay istenmeden durduruldu.{err_hint}"
                    )
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "tool": action.tool,
                            "event": "REPEATED_FAILURE_ABORTED",
                            "error": repeated_failure.error,
                        }
                    )
                    break

                # Aynı araç argümanı az değişse bile üst üste 2 kez başarısız olduysa 3. kez onay istemeden durdur
                real_hist = [h for h in ctx.history if not h.tool.startswith("_system.")]
                if (
                    len(real_hist) >= 2
                    and all((not h.ok and h.tool == action.tool) for h in real_hist[-2:])
                ):
                    last_err = real_hist[-1].error or "bilinmeyen hata"
                    ctx.final_message = (
                        f"'{action.tool}' üst üste 2 kez başarısız oldu; tekrar onay istenmeden durduruldu. Son hata: {last_err}"
                    )
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "tool": action.tool,
                            "event": "CONSECUTIVE_TOOL_FAILURE_ABORTED",
                            "error": last_err,
                        }
                    )
                    break

                # 3. POLICY_CHECK (atlanamaz)
                self._set_state(ctx, AgentState.POLICY_CHECK)
                decision = self.policy.evaluate(action, obs)

                if decision.verdict == PolicyVerdict.DENY:
                    ctx.final_message = f"Politika engeli ({action.tool}): {decision.reason}"
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "tool": action.tool,
                            "event": "POLICY_DENIED",
                            "reason": decision.reason,
                        }
                    )
                    break

                approval_status = "AUTO_ALLOWED"
                if decision.verdict == PolicyVerdict.REQUIRE_APPROVAL:
                    self._set_state(ctx, AgentState.AWAITING_APPROVAL)
                    approved = await self._await_cancellable(
                        self.policy.request_approval(action, decision)
                    )
                    if not approved:
                        ctx.final_message = f"Onay reddedildi veya zaman aşımına uğradı ({action.tool}); eylem yapılmadı."
                        self._set_state(ctx, AgentState.ABORTED)
                        self.audit.log_step(
                            {
                                "task_id": ctx.task_id,
                                "step": ctx.step_index,
                                "tool": action.tool,
                                "event": "APPROVAL_REJECTED_OR_TIMEOUT",
                            }
                        )
                        break
                    approval_status = "APPROVED_BY_USER"

                # 4. EXECUTING (Orkestratör zaten POLICY_CHECK + onaydan geçirdiği için çift onay engellenir)
                self._set_state(ctx, AgentState.EXECUTING)
                if getattr(self.executor, "supports_pre_approved", False):
                    exec_coro = self.executor.execute(action, pre_approved=True)  # type: ignore[call-arg]
                else:
                    exec_coro = self.executor.execute(action)
                exec_result = await self._await_cancellable(exec_coro)

                # 5. VERIFYING
                self._set_state(ctx, AgentState.VERIFYING)
                post_obs = await self._await_cancellable(self.executor.observe())
                ui_changed = (
                    post_obs.uia_tree != obs.uia_tree
                    or post_obs.active_window != obs.active_window
                    or post_obs.process_name != obs.process_name
                    or (
                        bool(post_obs.screenshot_b64)
                        and bool(obs.screenshot_b64)
                        and post_obs.screenshot_b64 != obs.screenshot_b64
                    )
                )
                ok = bool(exec_result.get("ok", False))
                error_msg = exec_result.get("error")

                # Akıllı başarısızlık izleme: gerçek yürütme hatası veya aynı aksiyonun UI değiştirmeden tekrarı
                repeated_no_effect = (
                    not ui_changed
                    and bool(ctx.history)
                    and ctx.history[-1].tool == action.tool
                    and ctx.history[-1].args == action.args
                )
                if (not ok or repeated_no_effect) and not ctx.escalate_tier:
                    ctx.consecutive_local_failures += 1
                    if ctx.consecutive_local_failures >= self.escalate_after_failures:
                        ctx.escalate_tier = True
                elif ok and not repeated_no_effect:
                    ctx.consecutive_local_failures = 0

                raw_result = exec_result.get("result")
                result_preview = str(raw_result)[:1500] if raw_result is not None else None
                ctx.history.append(
                    StepRecord(
                        step=ctx.step_index,
                        tool=action.tool,
                        args=action.args,
                        model_route=action.model_route,
                        ok=ok,
                        ui_changed=ui_changed,
                        result_preview=result_preview,
                        error=str(error_msg) if error_msg else None,
                    )
                )

                duration_ms = int((time.perf_counter() - t0) * 1000)
                self.audit.log_step(
                    {
                        "task_id": ctx.task_id,
                        "step": ctx.step_index,
                        "route": action.model_route,
                        "tier_name": action.tier_name,
                        "tool": action.tool,
                        "tier": int(decision.tier),
                        "approval": approval_status,
                        "ok": ok,
                        "ui_changed": ui_changed,
                        "duration_ms": duration_ms,
                        "error": error_msg,
                    }
                )

                self._set_state(ctx, AgentState.OBSERVING)
        except KillSwitchTriggered:
            if not ctx.final_message:
                ctx.final_message = "Acil durdurma ile görev iptal edildi."
            if ctx.state not in (AgentState.DONE, AgentState.ABORTED):
                self._set_state(ctx, AgentState.ABORTED)
            self.audit.log_step(
                {"task_id": ctx.task_id, "step": ctx.step_index, "event": "KILL_SWITCH"}
            )

        return ctx
