"""BilgeDive zorunlu durum makinesi (POLICY_CHECK atlanamaz)."""

from __future__ import annotations

from bilgedive.core.models import AgentState

ALLOWED_TRANSITIONS: dict[AgentState, set[AgentState]] = {
    AgentState.IDLE: {AgentState.OBSERVING, AgentState.ABORTED},
    AgentState.OBSERVING: {AgentState.PLANNING, AgentState.PAUSED, AgentState.ABORTED},
    AgentState.PLANNING: {AgentState.POLICY_CHECK, AgentState.DONE, AgentState.ABORTED},
    AgentState.POLICY_CHECK: {
        AgentState.EXECUTING,
        AgentState.AWAITING_APPROVAL,
        AgentState.ABORTED,
    },
    AgentState.AWAITING_APPROVAL: {AgentState.EXECUTING, AgentState.ABORTED},
    AgentState.EXECUTING: {AgentState.VERIFYING, AgentState.PAUSED, AgentState.ABORTED},
    AgentState.VERIFYING: {
        AgentState.OBSERVING,
        AgentState.DONE,
        AgentState.ABORTED,
    },
    AgentState.PAUSED: {AgentState.OBSERVING, AgentState.ABORTED},
    AgentState.DONE: set(),
    AgentState.ABORTED: set(),
}


class InvalidStateTransition(RuntimeError):
    """İzin verilmeyen bir durum geçişi denendiğinde fırlatılır."""


def transition(current: AgentState, target: AgentState) -> AgentState:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStateTransition(
            f"Geçersiz durum geçişi: {current.value} -> {target.value}"
        )
    return target
