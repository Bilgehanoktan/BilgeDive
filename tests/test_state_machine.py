"""Durum makinesi geçiş kuralları testleri."""

import pytest

from bilgedive.core.models import AgentState
from bilgedive.core.state_machine import InvalidStateTransition, transition


def test_valid_transitions() -> None:
    assert transition(AgentState.IDLE, AgentState.OBSERVING) == AgentState.OBSERVING
    assert transition(AgentState.PLANNING, AgentState.POLICY_CHECK) == AgentState.POLICY_CHECK
    assert transition(AgentState.POLICY_CHECK, AgentState.AWAITING_APPROVAL) == AgentState.AWAITING_APPROVAL
    assert transition(AgentState.AWAITING_APPROVAL, AgentState.EXECUTING) == AgentState.EXECUTING
    assert transition(AgentState.EXECUTING, AgentState.VERIFYING) == AgentState.VERIFYING


def test_cannot_bypass_policy_check() -> None:
    with pytest.raises(InvalidStateTransition):
        transition(AgentState.PLANNING, AgentState.EXECUTING)


def test_terminal_states_cannot_transition() -> None:
    with pytest.raises(InvalidStateTransition):
        transition(AgentState.DONE, AgentState.OBSERVING)
    with pytest.raises(InvalidStateTransition):
        transition(AgentState.ABORTED, AgentState.IDLE)
