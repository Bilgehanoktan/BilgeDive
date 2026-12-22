"""BilgeDive çekirdek veri modelleri."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum, IntEnum
from typing import Any


class AgentState(str, Enum):
    IDLE = "IDLE"
    OBSERVING = "OBSERVING"
    PLANNING = "PLANNING"
    POLICY_CHECK = "POLICY_CHECK"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    PAUSED = "PAUSED"
    DONE = "DONE"
    ABORTED = "ABORTED"


class RiskTier(IntEnum):
    READ_ONLY = 0  # desktop_observe, session_status, git_status, github.list_*
    LOW = 1        # overlay_annotate, run_tests, session_resume
    MEDIUM = 2     # desktop_act, write_file, github.create_issue
    HIGH = 3       # silme, ödeme, push, create_pr, shell komutu


class PolicyVerdict(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


class RoutingMode(str, Enum):
    FREE_ONLY = "free_only"
    HYBRID_FREE_FIRST = "hybrid_free_first"
    PRO_MAX = "pro_max"


class ModelRole(str, Enum):
    FAST = "fast"
    CODE = "code"
    PLAN = "plan"
    VISION = "vision"


@dataclass(slots=True)
class Observation:
    active_window: str
    process_name: str
    uia_tree: dict[str, Any] | None = None
    screenshot_b64: str | None = None
    privacy_blocked: bool = False
    hwnd: int = 0
    real_app_name: str = ""
    focused_control: str = ""
    active_tab: str = ""


@dataclass(slots=True)
class ProposedAction:
    tool: str
    args: dict[str, Any]
    model_route: str
    tier_name: str = "local_free"
    rationale: str = ""
    is_final: bool = False


@dataclass(slots=True)
class StepRecord:
    step: int
    tool: str
    args: dict[str, Any]
    model_route: str
    ok: bool
    ui_changed: bool | None = None
    result_preview: str | None = None
    error: str | None = None
    timings_ms: dict[str, int] | None = None
    target_hwnd: int = 0
    target_app: str = ""
    verified_evidence: str | None = None


@dataclass(slots=True)
class PolicyDecision:
    tier: RiskTier
    verdict: PolicyVerdict
    reason: str
    approval_ttl_sec: float = 30.0


@dataclass(slots=True)
class TaskContext:
    task_id: str
    goal: str
    actor: str = "user_cli"
    mode: RoutingMode = RoutingMode.FREE_ONLY
    state: AgentState = AgentState.IDLE
    step_index: int = 0
    max_steps: int = 15
    consecutive_local_failures: int = 0
    escalate_tier: bool = False
    final_message: str = ""
    history: list[StepRecord] = field(default_factory=list)
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
