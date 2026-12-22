"""BilgeDive çekirdek orkestratör: anlık kill_event iptali, adım hafızası ve politika kapısı."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Awaitable, Protocol, TypeVar

from bilgedive.control.win32_focus import (
    get_foreground_snapshot,
    is_named_file_title,
)
from bilgedive.core.models import (
    AgentState,
    Observation,
    PolicyDecision,
    PolicyVerdict,
    ProposedAction,
    RiskTier,
    StepRecord,
    TaskContext,
)
from bilgedive.core.state_machine import transition
from bilgedive.safety.redaction import redact_sensitive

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


_QUOTED_TEXT_RE = re.compile(r'[“"«]([^”"»]{2,200})[”"»]')
_CALC_EXPR_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*([×xX*/+\-÷])\s*(\d+(?:[.,]\d+)?)")


def _goal_requires_blank_document(goal: str) -> bool:
    gl = goal.replace("İ", "i").replace("I", "ı").lower()
    return any(k in gl for k in ("boş belge", "bos belge", "yeni boş", "yeni bos", "boş not", "bos not", "blank", "adsız", "adsiz"))


def _goal_forbids_save(goal: str) -> bool:
    gl = goal.replace("İ", "i").replace("I", "ı").lower()
    return any(k in gl for k in ("kaydetme", "don't save", "do not save"))


def _desktop_action_kind(action: ProposedAction) -> str:
    if action.tool != "deskdive.desktop_act":
        return action.tool
    act = action.args.get("action")
    if isinstance(act, dict) and act:
        return str(next(iter(act.keys())))
    upd = action.args.get("update")
    if isinstance(upd, dict):
        sem = upd.get("semantic_action")
        if isinstance(sem, dict) and sem.get("intent"):
            return str(sem["intent"])
    return "desktop_act"


def _is_input_injection_action(action: ProposedAction) -> bool:
    return action.tool == "deskdive.desktop_act" and _desktop_action_kind(action) in {"text", "key", "click"}


def _expected_calc_result(goal: str) -> str | None:
    gl = goal.replace("İ", "i").replace("I", "ı").lower()
    if not any(k in gl for k in ("hesap", "calc", "çarp", "carp", "topla", "böl", "bol", "çıkar", "cikar", "×", "*")):
        return None
    m = _CALC_EXPR_RE.search(goal)
    if not m:
        return None
    a = float(m.group(1).replace(",", "."))
    op = m.group(2)
    b = float(m.group(3).replace(",", "."))
    if op in {"×", "x", "X", "*"}:
        val = a * b
    elif op == "+":
        val = a + b
    elif op == "-":
        val = a - b
    elif op in {"/", "÷"} and b != 0:
        val = a / b
    else:
        return None
    if val == int(val):
        return str(int(val))
    return f"{val:.4f}".rstrip("0").rstrip(".")


def _normalize_calc_display_digits(display: str) -> str:
    """'Ekran değeri 9.386' -> '9386'."""
    nums = re.findall(r"[\d.,\-]+", display)
    if not nums:
        return ""
    raw = nums[-1]
    # Türkçe binlik ayracı noktayı temizle (örn. 9.386 -> 9386)
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", raw):
        raw = raw.replace(".", "")
    return raw.replace(",", ".")


def verify_goal_completion(goal: str, obs: Observation) -> tuple[bool, str]:
    """Gerçek UIA verisiyle hedefin tamamlandığını doğrular; kanıt yoksa (False, gerekçe) döner."""
    uia = obs.uia_tree if isinstance(obs.uia_tree, dict) else {}
    gl = goal.replace("İ", "i").replace("I", "ı").lower()

    # 1. Hesap Makinesi doğrulaması
    expected_calc = _expected_calc_result(goal)
    if expected_calc is not None and (
        "calc" in (obs.real_app_name or obs.process_name).lower() or "calculator_result" in uia
    ):
        disp = str(uia.get("calculator_result") or "").strip()
        got = _normalize_calc_display_digits(disp)
        if not got or got != expected_calc:
            return (
                False,
                f"Doğrulanamadı: Hesap Makinesi ekranı '{disp or 'okunamadı'}' (beklenen sonuç: {expected_calc}).",
            )
        return True, f"Hesap Makinesi sonucu doğrulandı: {disp}"

    # 2. Tırnak içi metin yazma doğrulaması (Not Defteri vb.)
    quoted = _QUOTED_TEXT_RE.search(goal)
    if quoted and any(k in gl for k in ("yaz", "ekle", "type")):
        expected_text = quoted.group(1).strip()
        if "editor_text" in uia:
            editor_val = str(uia.get("editor_text") or "")
            if expected_text not in editor_val:
                return (
                    False,
                    f"Doğrulanamadı: Beklenen metin ('{expected_text}') aktif belgede bulunamadı (okunan: '{editor_val[:80]}').",
                )
            return True, f"Aktif belgede metin doğrulandı ('{expected_text}')."

    # 3. Dosya Gezgini klasör doğrulaması
    if any(k in gl for k in ("gezgin", "explorer", "klasör", "klasor")) and any(
        k in gl for k in ("indirilenler", "downloads", "masaüstü", "masaustu", "belgeler", "documents")
    ):
        loc = str(uia.get("explorer_location") or obs.active_window or "").replace("İ", "i").replace("I", "ı").lower()
        for target_pair in (("indirilenler", "downloads"), ("masaüstü", "masaustu", "desktop"), ("belgeler", "documents")):
            if any(k in gl for k in target_pair):
                if not any(k in loc for k in target_pair):
                    return (
                        False,
                        f"Doğrulanamadı: Dosya Gezgini beklenen klasörde değil (aktif konum: '{obs.active_window or loc}').",
                    )
                return True, f"Dosya Gezgini konumu doğrulandı: {uia.get('explorer_location') or obs.active_window}"

    return True, ""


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
        verify_final_retries = 0
        # P1: Yalnızca bu görev ve bu (uygulama, hwnd, araç, eylem_türü) kapsamı için Tier 2 onay önbelleği
        approved_tier2_scopes: set[tuple[str, int, str, str]] = set()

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
                t_step_start = time.perf_counter()

                # 1. OBSERVING
                t_obs0 = time.perf_counter()
                obs = await self._await_cancellable(self.executor.observe())
                observe_ms = int((time.perf_counter() - t_obs0) * 1000)
                if obs.privacy_blocked:
                    target = obs.real_app_name or obs.process_name or obs.active_window or "Gizlilik Modu"
                    ctx.final_message = f"Gizlilik kalkanı aktif ({target}): gözlem ve eylem engellendi."
                    self._set_state(ctx, AgentState.ABORTED)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "event": "PRIVACY_BLOCKED",
                            "process": obs.process_name,
                            "real_app": obs.real_app_name,
                            "timings_ms": {"observe": observe_ms},
                        }
                    )
                    break

                # 2. PLANNING
                self._set_state(ctx, AgentState.PLANNING)
                t_plan0 = time.perf_counter()
                action = await self._await_cancellable(self.router.plan_next(ctx, obs))
                plan_ms = int((time.perf_counter() - t_plan0) * 1000)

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
                                        "Kullanıcının isteğini gerçekten yerine getirmek için uygun bir araç çağır."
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
                                    "rationale": redact_sensitive(action.rationale),
                                }
                            )
                            break

                # P0-2: Gerçek UIA sonuç doğrulama kapısı (kanıt yoksa sahte 'Tamamlandı' yasak!)
                if action.is_final:
                    verified_ok, verify_note = verify_goal_completion(ctx.goal, obs)
                    if not verified_ok:
                        if verify_final_retries < 1:
                            verify_final_retries += 1
                            ctx.history.append(
                                StepRecord(
                                    step=ctx.step_index,
                                    tool="_system.verifier",
                                    args={},
                                    model_route=action.model_route,
                                    ok=False,
                                    ui_changed=False,
                                    error=f"{verify_note} Önce eksik adımı tamamla, sonra tekrar kontrol et.",
                                )
                            )
                            action = await self._await_cancellable(self.router.plan_next(ctx, obs))
                        if action.is_final:
                            ctx.final_message = verify_note
                            self._set_state(ctx, AgentState.ABORTED)
                            self.audit.log_step(
                                {
                                    "task_id": ctx.task_id,
                                    "step": ctx.step_index,
                                    "route": action.model_route,
                                    "event": "VERIFICATION_FAILED",
                                    "verification": redact_sensitive({"ok": False, "evidence": verify_note}),
                                }
                            )
                            break

                if action.is_final:
                    real_steps = [h for h in ctx.history if not h.tool.startswith("_system.")]
                    if real_steps and not any(h.ok for h in real_steps):
                        last_err = next((h.error for h in reversed(real_steps) if h.error), "")
                        ctx.final_message = action.rationale or last_err or "Görev başarısız oldu."
                        self._set_state(ctx, AgentState.ABORTED)
                        self.audit.log_step(
                            {
                                "task_id": ctx.task_id,
                                "step": ctx.step_index,
                                "route": action.model_route,
                                "tier_name": action.tier_name,
                                "event": "TASK_FAILED_NO_SUCCESSFUL_STEP",
                                "rationale": redact_sensitive(ctx.final_message),
                                "timings_ms": {
                                    "observe": observe_ms,
                                    "plan": plan_ms,
                                    "total": int((time.perf_counter() - t_step_start) * 1000),
                                },
                            }
                        )
                        break

                    _, evidence = verify_goal_completion(ctx.goal, obs)
                    ctx.final_message = action.rationale or evidence or "Tamamlandı."
                    self._set_state(ctx, AgentState.DONE)
                    self.audit.log_step(
                        {
                            "task_id": ctx.task_id,
                            "step": ctx.step_index,
                            "route": action.model_route,
                            "tier_name": action.tier_name,
                            "event": "TASK_DONE",
                            "rationale": redact_sensitive(action.rationale),
                            "verification": redact_sensitive({"ok": True, "evidence": evidence}),
                            "timings_ms": {
                                "observe": observe_ms,
                                "plan": plan_ms,
                                "total": int((time.perf_counter() - t_step_start) * 1000),
                            },
                        }
                    )
                    break

                # P0-1: Hedef ve güvenlik ön-kontrolleri (boş belge koruması + kaydetme yasağı)
                act_kind = _desktop_action_kind(action)
                if act_kind == "text" and _goal_requires_blank_document(ctx.goal):
                    if is_named_file_title(obs.active_window, obs.active_tab):
                        ctx.final_message = (
                            f"Hedef pencere boş belge değil ('{obs.active_window}'); "
                            "mevcut dosyaya yazma güvenlik nedeniyle engellendi."
                        )
                        self._set_state(ctx, AgentState.ABORTED)
                        self.audit.log_step(
                            {
                                "task_id": ctx.task_id,
                                "step": ctx.step_index,
                                "event": "FOCUS_TARGET_MISMATCH",
                                "focus": redact_sensitive(
                                    {
                                        "hwnd": obs.hwnd,
                                        "title": obs.active_window,
                                        "active_tab": obs.active_tab,
                                        "real_app": obs.real_app_name or obs.process_name,
                                    }
                                ),
                            }
                        )
                        break

                if (
                    action.tool == "deskdive.desktop_act"
                    and act_kind == "key"
                    and _goal_forbids_save(ctx.goal)
                ):
                    raw_key = action.args.get("action", {}).get("key", {})
                    chord_l = [str(k).lower() for k in (raw_key.get("chord") or [])]
                    if set(chord_l) in ({"control", "s"}, {"ctrl", "s"}):
                        ctx.final_message = "Kullanıcı 'kaydetme' dediği için Ctrl+S engellendi."
                        self._set_state(ctx, AgentState.ABORTED)
                        self.audit.log_step(
                            {
                                "task_id": ctx.task_id,
                                "step": ctx.step_index,
                                "event": "FORBIDDEN_SAVE_BLOCKED",
                            }
                        )
                        break

                # 2.5 Tekrarlayan başarısız veya ilerlemesiz aksiyon devre kesicisi
                readonly_tools = {
                    "desktop.inspect_active_excel",
                    "desktop.inspect_foreground_ui",
                    "desktop.describe_screen",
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
                t_pol0 = time.perf_counter()
                decision = self.policy.evaluate(action, obs)
                policy_ms = int((time.perf_counter() - t_pol0) * 1000)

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

                effective_app = (obs.real_app_name or obs.process_name).strip().lower()
                scope_key = (effective_app, obs.hwnd, action.tool, act_kind)
                can_use_scoped_approval = (
                    decision.tier == RiskTier.MEDIUM
                    and obs.hwnd != 0
                    and bool(effective_app)
                    and effective_app != "applicationframehost.exe"
                )

                approval_status = "AUTO_ALLOWED"
                if decision.verdict == PolicyVerdict.REQUIRE_APPROVAL:
                    if can_use_scoped_approval and scope_key in approved_tier2_scopes:
                        approval_status = "APPROVED_SCOPED_TASK"
                    else:
                        self._set_state(ctx, AgentState.AWAITING_APPROVAL)
                        approved = await self._await_cancellable(
                            self.policy.request_approval(action, decision)
                        )
                        if not approved:
                            ctx.final_message = (
                                f"Onay reddedildi veya zaman aşımına uğradı ({action.tool}); eylem yapılmadı."
                            )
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
                        if can_use_scoped_approval:
                            approved_tier2_scopes.add(scope_key)

                        # P0-1: Onaydan hemen sonra aktif pencere/odak kaydı değişti mi yeniden doğrula
                        if _is_input_injection_action(action) and obs.hwnd != 0:
                            post_app_snap = get_foreground_snapshot()
                            if post_app_snap.hwnd and (
                                post_app_snap.hwnd != obs.hwnd
                                or (
                                    obs.active_window
                                    and post_app_snap.title
                                    and post_app_snap.title != obs.active_window
                                )
                            ):
                                ctx.final_message = (
                                    f"Onay sonrası odaklanan pencere değişti ('{obs.active_window}' → "
                                    f"'{post_app_snap.title}'); güvenlik nedeniyle yazma/tıklama durduruldu."
                                )
                                self._set_state(ctx, AgentState.ABORTED)
                                self.audit.log_step(
                                    {
                                        "task_id": ctx.task_id,
                                        "step": ctx.step_index,
                                        "event": "POST_APPROVAL_FOCUS_DRIFT",
                                        "before_hwnd": obs.hwnd,
                                        "after_hwnd": post_app_snap.hwnd,
                                        "before_title": redact_sensitive(obs.active_window),
                                        "after_title": redact_sensitive(post_app_snap.title),
                                    }
                                )
                                break

                # 4. EXECUTING (Orkestratör zaten POLICY_CHECK + onaydan geçirdiği için çift onay engellenir)
                self._set_state(ctx, AgentState.EXECUTING)
                t_exec0 = time.perf_counter()
                if getattr(self.executor, "supports_pre_approved", False):
                    exec_coro = self.executor.execute(action, pre_approved=True)  # type: ignore[call-arg]
                else:
                    exec_coro = self.executor.execute(action)
                exec_result = await self._await_cancellable(exec_coro)
                execute_ms = int((time.perf_counter() - t_exec0) * 1000)

                # 5. VERIFYING
                self._set_state(ctx, AgentState.VERIFYING)
                t_ver0 = time.perf_counter()
                post_obs = await self._await_cancellable(self.executor.observe())
                verify_ms = int((time.perf_counter() - t_ver0) * 1000)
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

                total_ms = int((time.perf_counter() - t_step_start) * 1000)
                timings = {
                    "observe": observe_ms,
                    "plan": plan_ms,
                    "policy": policy_ms,
                    "execute": execute_ms,
                    "verify": verify_ms,
                    "total": total_ms,
                }

                raw_result = exec_result.get("result")
                result_preview = str(raw_result)[:1500] if raw_result is not None else None
                post_uia = post_obs.uia_tree if isinstance(post_obs.uia_tree, dict) else {}
                evidence_bits = [
                    f"{k}={post_uia[k]}"
                    for k in ("calculator_result", "active_tab", "explorer_location")
                    if post_uia.get(k)
                ]
                verified_evidence = "; ".join(evidence_bits) if evidence_bits else None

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
                        timings_ms=timings,
                        target_hwnd=obs.hwnd,
                        target_app=obs.real_app_name or obs.process_name,
                        verified_evidence=verified_evidence,
                    )
                )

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
                        "duration_ms": total_ms,
                        "timings_ms": timings,
                        "focus": redact_sensitive(
                            {
                                "hwnd": obs.hwnd,
                                "title": obs.active_window,
                                "process": obs.process_name,
                                "real_app": obs.real_app_name or obs.process_name,
                                "control": obs.focused_control,
                                "tab": obs.active_tab,
                            }
                        ),
                        "action": redact_sensitive({"tool": action.tool, "kind": act_kind}),
                        "verification": redact_sensitive(
                            {
                                "ok": ok,
                                "ui_changed": ui_changed,
                                "post_hwnd": post_obs.hwnd,
                                "post_title": post_obs.active_window,
                                "post_real_app": post_obs.real_app_name or post_obs.process_name,
                                "evidence": verified_evidence,
                            }
                        ),
                        "error": redact_sensitive(error_msg) if error_msg else None,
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
