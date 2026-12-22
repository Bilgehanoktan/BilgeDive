"""BilgeDive kural, risk (Tier 0–3), gizlilik ve zaman aşımlı onay motoru."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

import yaml

from bilgedive.core.models import (
    Observation,
    PolicyDecision,
    PolicyVerdict,
    ProposedAction,
    RiskTier,
)

ApprovalHandler = Callable[[ProposedAction, PolicyDecision], Awaitable[bool]]

_HOTKEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "windows": "win",
    "super": "win",
    "meta": "win",
    "cmd": "win",
    "escape": "esc",
    "del": "delete",
    "return": "enter",
    "menu": "alt",
}


class PolicyProfile(str, Enum):
    STEP_BY_STEP = "step_by_step"
    CONFIRM_DESTRUCTIVE = "confirm_destructive"
    AUTONOMOUS = "autonomous"


def _normalize_tr(text: str) -> str:
    """Türkçe büyük İ (i+combining dot) ve İngilizce büyük I ile güvenli küçük harf dönüşümü."""
    return text.replace("İ", "i").lower().replace("\u0307", "")


def _iter_strings(obj: Any):
    """İç içe dict/list/tuple yapılarındaki tüm değerleri özyinelemeli metin olarak üretir."""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_strings(v)
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            yield from _iter_strings(item)
    elif obj is not None:
        yield str(obj)


@dataclass(slots=True)
class PolicyConfig:
    profile: PolicyProfile = PolicyProfile.CONFIRM_DESTRUCTIVE
    approval_ttl_sec: float = 30.0
    blocked_processes: set[str] = field(default_factory=set)
    blocked_window_keywords: tuple[str, ...] = ()
    trusted_processes_for_tier2: set[str] = field(default_factory=set)
    tool_tiers: dict[str, RiskTier] = field(default_factory=dict)
    high_risk_keywords: tuple[str, ...] = ()
    high_risk_hotkeys: set[str] = field(default_factory=set)

    @classmethod
    def from_yaml(cls, path: str | Path) -> PolicyConfig:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        profile_raw = os.getenv(
            "BILGEDIVE_POLICY_PROFILE",
            str(raw.get("profile", PolicyProfile.CONFIRM_DESTRUCTIVE.value)),
        ).strip()
        if profile_raw not in {p.value for p in PolicyProfile}:
            profile_raw = PolicyProfile.CONFIRM_DESTRUCTIVE.value
        return cls(
            profile=PolicyProfile(profile_raw),
            approval_ttl_sec=float(raw.get("approval_ttl_sec", 30.0)),
            blocked_processes={p.lower() for p in raw.get("blocked_processes", [])},
            blocked_window_keywords=tuple(
                _normalize_tr(k) for k in raw.get("blocked_window_keywords", [])
            ),
            trusted_processes_for_tier2={
                p.lower() for p in raw.get("trusted_processes_for_tier2", [])
            },
            tool_tiers={
                tool: RiskTier(int(tier))
                for tool, tier in raw.get("tool_tiers", {}).items()
            },
            high_risk_keywords=tuple(
                _normalize_tr(k) for k in raw.get("high_risk_keywords", [])
            ),
            high_risk_hotkeys={
                cls._normalize_hotkey(h) for h in raw.get("high_risk_hotkeys", [])
            },
        )

    @staticmethod
    def _normalize_hotkey(hotkey: str) -> str:
        parts = [
            _HOTKEY_ALIASES.get(p.strip().lower(), p.strip().lower())
            for p in hotkey.split("+")
            if p.strip()
        ]
        return "+".join(sorted(parts))


class PolicyEngine:
    """Orchestrator için zorunlu güvenlik, gizlilik ve onay değerlendiricisi."""

    def __init__(
        self,
        config: PolicyConfig,
        approval_handler: ApprovalHandler | None = None,
    ) -> None:
        self.config = config
        self.global_privacy_mode: bool = False
        self._approval_handler = approval_handler or self._default_cli_approval

    def is_privacy_blocked(self, obs: Observation) -> tuple[bool, str]:
        if self.global_privacy_mode:
            return True, "Kullanıcı Gizlilik Modunu etkinleştirdi."

        if obs.privacy_blocked:
            return True, "Gözlem katmanı gizlilik engeli işaretledi."

        proc = obs.process_name.strip().lower()
        if proc and proc in self.config.blocked_processes:
            return True, f"Kara listedeki süreç odakta: {obs.process_name}"

        title = _normalize_tr(obs.active_window.strip())
        for kw in self.config.blocked_window_keywords:
            if _normalize_tr(kw) in title:
                return True, f"Hassas pencere başlığı algılandı ('{kw}')."

        return False, ""

    def evaluate(self, action: ProposedAction, obs: Observation) -> PolicyDecision:
        blocked, reason = self.is_privacy_blocked(obs)
        if blocked:
            return PolicyDecision(
                tier=RiskTier.HIGH,
                verdict=PolicyVerdict.DENY,
                reason=reason,
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        base_tier = self.config.tool_tiers.get(action.tool, RiskTier.HIGH)

        # Hem doğrudan hotkey aracını hem DeskDive desktop_act(action="hotkey", keys=...) çağrısını yakala
        raw_hotkey = self._extract_hotkey(action)
        if raw_hotkey and PolicyConfig._normalize_hotkey(raw_hotkey) in self.config.high_risk_hotkeys:
            return PolicyDecision(
                tier=RiskTier.HIGH,
                verdict=PolicyVerdict.REQUIRE_APPROVAL,
                reason=f"Yüksek riskli kısayol algılandı: {raw_hotkey}",
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        matched_kw = self._find_high_risk_keyword(action.args)
        if matched_kw and base_tier >= RiskTier.MEDIUM:
            return PolicyDecision(
                tier=RiskTier.HIGH,
                verdict=PolicyVerdict.REQUIRE_APPROVAL,
                reason=f"Aksiyon argümanında yüksek riskli ifade algılandı: '{matched_kw}'",
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        if base_tier == RiskTier.READ_ONLY:
            return PolicyDecision(
                tier=base_tier,
                verdict=PolicyVerdict.ALLOW,
                reason="Tier 0 salt okunur işlem.",
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        if self.config.profile == PolicyProfile.STEP_BY_STEP:
            return PolicyDecision(
                tier=base_tier,
                verdict=PolicyVerdict.REQUIRE_APPROVAL,
                reason=f"step_by_step profili nedeniyle Tier {int(base_tier)} onay gerektiriyor.",
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        if base_tier == RiskTier.LOW:
            return PolicyDecision(
                tier=base_tier,
                verdict=PolicyVerdict.ALLOW,
                reason="Tier 1 düşük riskli işlem.",
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        if base_tier == RiskTier.MEDIUM:
            if self.config.profile == PolicyProfile.AUTONOMOUS:
                return PolicyDecision(
                    tier=RiskTier.MEDIUM,
                    verdict=PolicyVerdict.ALLOW,
                    reason="autonomous profili: Tier 2 işlem otomatik onaylandı.",
                    approval_ttl_sec=self.config.approval_ttl_sec,
                )
            host_proc = obs.process_name.strip().lower()
            real_app = (obs.real_app_name or obs.process_name).strip().lower()
            # ApplicationFrameHost.exe çatı süreci asla topyekûn güvenilir sayılmaz; yalnız gerçek uygulama kontrol edilir
            if real_app and real_app != "applicationframehost.exe" and real_app in self.config.trusted_processes_for_tier2:
                return PolicyDecision(
                    tier=RiskTier.MEDIUM,
                    verdict=PolicyVerdict.ALLOW,
                    reason=f"Güvenilir uygulama ({obs.real_app_name or obs.process_name}) içinde Tier 2 işlem.",
                    approval_ttl_sec=self.config.approval_ttl_sec,
                )
            app_label = (
                f"{obs.real_app_name} ({obs.process_name})"
                if obs.real_app_name and obs.real_app_name.lower() != host_proc
                else (obs.real_app_name or obs.process_name or "bilinmeyen süreç")
            )
            win_label = f" | Pencere: {obs.active_window[:80]}" if obs.active_window else ""
            return PolicyDecision(
                tier=RiskTier.MEDIUM,
                verdict=PolicyVerdict.REQUIRE_APPROVAL,
                reason=f"Hedef onay gerekli — Uygulama: {app_label}{win_label}",
                approval_ttl_sec=self.config.approval_ttl_sec,
            )

        return PolicyDecision(
            tier=RiskTier.HIGH,
            verdict=PolicyVerdict.REQUIRE_APPROVAL,
            reason=f"Tier 3 yüksek riskli araç çağrısı: {action.tool}",
            approval_ttl_sec=self.config.approval_ttl_sec,
        )

    async def request_approval(
        self, action: ProposedAction, decision: PolicyDecision
    ) -> bool:
        try:
            return await asyncio.wait_for(
                self._approval_handler(action, decision),
                timeout=decision.approval_ttl_sec,
            )
        except TimeoutError:
            return False

    @staticmethod
    def _extract_hotkey(action: ProposedAction) -> str:
        if action.tool in {"deskdive.hotkey", "hotkey"}:
            return str(action.args.get("keys", ""))
        if action.tool in {"deskdive.desktop_act", "desktop_act"}:
            raw_act = action.args.get("action")
            if isinstance(raw_act, dict) and isinstance(raw_act.get("key"), dict):
                key_obj = raw_act["key"]
                chord = key_obj.get("chord") or key_obj.get("combo") or key_obj.get("keys")
                if isinstance(chord, list):
                    return "+".join(str(k) for k in chord)
                if isinstance(chord, str):
                    return chord
            act_type = str(action.args.get("action", action.args.get("kind", ""))).lower()
            if act_type in {"hotkey", "shortcut", "key_combo"} or "keys" in action.args:
                keys = action.args.get("keys", "")
                if isinstance(keys, list):
                    return "+".join(str(k) for k in keys)
                return str(keys)
        return ""

    def _find_high_risk_keyword(self, args: dict[str, Any]) -> str | None:
        searchable = _normalize_tr(" ".join(_iter_strings(args)))
        for kw in self.config.high_risk_keywords:
            if _normalize_tr(kw) in searchable:
                return kw
        return None

    @staticmethod
    async def _default_cli_approval(
        action: ProposedAction, decision: PolicyDecision
    ) -> bool:
        prompt = (
            f"\n[ONAY GEREKLİ | Tier {int(decision.tier)} | {decision.approval_ttl_sec:.0f}sn]\n"
            f"  Araç  : {action.tool}\n"
            f"  Args  : {action.args}\n"
            f"  Neden : {decision.reason}\n"
            f"Onaylıyor musun? (e/H): "
        )
        try:
            answer = await asyncio.to_thread(input, prompt)
        except (EOFError, RuntimeError, OSError):
            return False
        return answer.strip().lower() in {"e", "evet", "y", "yes"}
