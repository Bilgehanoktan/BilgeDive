"""Güvenlik sertleştirme, veri maskeleme, MCP ortam izolasyonu ve denetim paneli testleri."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bilgedive.core.models import Observation, PolicyVerdict, ProposedAction, RiskTier
from bilgedive.dev_bridge.agent_delegator import DEFAULT_WORKERS
from bilgedive.mcp_client.manager import MCPServerSpec, StdioMCPClient
from bilgedive.observability.audit_logger import JSONLAuditLogger
from bilgedive.observability.audit_web import create_audit_app
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine
from bilgedive.safety.redaction import REDACTED, redact_sensitive


def test_redaction_masks_sensitive_keys_and_token_patterns() -> None:
    payload = {
        "api_key": "super-secret-value",
        "nested": {
            "Authorization": "Bearer abcdef1234567890xyz",
            "note": "Kullandigim anahtar sk-1234567890abcdefghij ve ghp_1234567890abcdefghij",
        },
        "safe_field": "merhaba",
    }
    cleaned = redact_sensitive(payload)
    assert cleaned["api_key"] == REDACTED
    assert cleaned["nested"]["Authorization"] == REDACTED
    assert "sk-1234567890" not in cleaned["nested"]["note"]
    assert "ghp_1234567890" not in cleaned["nested"]["note"]
    assert cleaned["safe_field"] == "merhaba"


def test_policy_engine_scans_nested_keywords_and_hotkey_aliases() -> None:
    cfg = PolicyConfig(
        trusted_processes_for_tier2={"code.exe"},
        tool_tiers={"deskdive.desktop_act": RiskTier.MEDIUM},
        high_risk_keywords=("sil", "delete"),
        high_risk_hotkeys={PolicyConfig._normalize_hotkey("win+r")},
    )
    engine = PolicyEngine(cfg)
    obs = Observation(active_window="Editor", process_name="code.exe")

    nested_action = ProposedAction(
        tool="deskdive.desktop_act",
        args={"meta": {"nested": ["dosyayi", "DELETE", "et"]}},
        model_route="test",
    )
    d1 = engine.evaluate(nested_action, obs)
    assert d1.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert d1.tier == RiskTier.HIGH

    alias_hotkey = ProposedAction(
        tool="deskdive.desktop_act",
        args={"action": "hotkey", "keys": ["Super", "R"]},
        model_route="test",
    )
    d2 = engine.evaluate(alias_hotkey, obs)
    assert d2.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert d2.tier == RiskTier.HIGH


def test_mcp_client_isolates_subprocess_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-leak-should-not-happen-123456789")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_allowedtoken1234567890")

    spec = MCPServerSpec(
        name="github",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env_from_local=["GITHUB_TOKEN"],
    )
    client = StdioMCPClient(spec)
    env = client._build_subprocess_env()
    assert "OPENAI_API_KEY" not in env
    assert env.get("GITHUB_TOKEN") == "ghp_allowedtoken1234567890"


def test_aider_worker_does_not_auto_approve_with_yes_always() -> None:
    assert "--yes-always" not in DEFAULT_WORKERS["aider"].args_template


def test_audit_logger_and_web_redact_and_validate_date(tmp_path: Path) -> None:
    logger = JSONLAuditLogger(log_dir=tmp_path)
    logger.log_step(
        {
            "task_id": "tsk_sec",
            "tool": "dev.run_command",
            "token": "secret-token-value",
            "reason": "Bearer mysecretbearertoken12345",
        }
    )

    log_files = list(tmp_path.glob("audit-*.jsonl"))
    assert len(log_files) == 1
    raw_text = log_files[0].read_text(encoding="utf-8")
    assert "secret-token-value" not in raw_text
    assert "mysecretbearertoken12345" not in raw_text

    client = TestClient(create_audit_app(log_dir=tmp_path))
    bad = client.get("/api/logs?date=../*")
    assert bad.status_code == 422

    html = client.get("/").text
    assert "escapeHtml(d)" in html
