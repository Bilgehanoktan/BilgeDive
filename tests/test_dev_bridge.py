"""DevBridge (workspace sınırı, dosya, PowerShell) ve AgentDelegator testleri."""

from pathlib import Path
import pytest

from bilgedive.core.models import RiskTier
from bilgedive.dev_bridge.agent_delegator import AgentDelegator
from bilgedive.dev_bridge.dev_tools import DevBridge, WorkspaceBoundaryError
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine


@pytest.mark.asyncio
async def test_dev_bridge_enforces_workspace_boundary_and_writes_inside(tmp_path: Path) -> None:
    cfg = PolicyConfig(
        trusted_processes_for_tier2={"code.exe"},
        tool_tiers={"dev.write_file": RiskTier.MEDIUM, "dev.run_tests": RiskTier.LOW},
    )
    bridge = DevBridge(workspace=tmp_path, policy=PolicyEngine(cfg))

    with pytest.raises(WorkspaceBoundaryError):
        bridge.read_file(tmp_path.parent / "outside.txt")

    res = await bridge.write_file("sub/hello.txt", "merhaba bilgedive")
    assert res["ok"] is True
    assert bridge.read_file("sub/hello.txt") == "merhaba bilgedive"

    cmd = await bridge.run_command("Write-Output 'PING_OK'", tool_name="dev.run_tests")
    assert cmd.ok is True
    assert "PING_OK" in cmd.stdout


@pytest.mark.asyncio
async def test_agent_delegator_discovers_and_enforces_policy_approval(tmp_path: Path) -> None:
    async def reject_all(_action, _decision) -> bool:
        return False

    policy = PolicyEngine(PolicyConfig(approval_ttl_sec=1.0), approval_handler=reject_all)
    delegator = AgentDelegator(workspace=tmp_path, policy=policy)
    discovered = delegator.discover_available()
    assert set(discovered.keys()) == {"codex", "claude_code", "gemini_cli", "aider"}

    res_unknown = await delegator.delegate("nonexistent", "test")
    assert res_unknown["ok"] is False
