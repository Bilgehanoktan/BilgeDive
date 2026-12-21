"""Faz 0–1 yapısal ve şema doğrulama testleri."""

from pathlib import Path
import json

from bilgedive import __version__
from bilgedive.core.models import ModelRole, RoutingMode
from bilgedive.router.hybrid_router import HybridRouterConfig
from bilgedive.safety.policy_engine import PolicyConfig

ROOT = Path(__file__).resolve().parent.parent


def test_package_contracts_importable() -> None:
    assert __version__ == "0.1.0"
    assert RoutingMode.FREE_ONLY.value == "free_only"
    assert ModelRole.VISION.value == "vision"


def test_example_configs_parse_cleanly() -> None:
    models_cfg = HybridRouterConfig.from_yaml(ROOT / "config" / "models.example.yaml")
    assert models_cfg.active_mode == RoutingMode.FREE_ONLY
    assert models_cfg.ollama_enabled is True
    assert models_cfg.allow_paid_escalation is False

    policy_cfg = PolicyConfig.from_yaml(ROOT / "config" / "policies.example.yaml")
    assert "keepassxc.exe" in policy_cfg.blocked_processes
    assert "deskdive.desktop_act" in policy_cfg.tool_tiers
    assert "dev.git_push" in policy_cfg.tool_tiers

    mcp_path = ROOT / "config" / "mcp_servers.example.json"
    parsed = json.loads(mcp_path.read_text(encoding="utf-8"))
    servers = parsed["mcpServers"]
    assert servers["deskdive"]["args"] == ["mcp"]
    assert "playwright" in servers
    assert "github" in servers
