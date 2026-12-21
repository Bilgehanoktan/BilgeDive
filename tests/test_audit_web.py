"""FastAPI 127.0.0.1 Yerel Denetim Paneli testleri."""

from pathlib import Path
from fastapi.testclient import TestClient

from bilgedive.observability.audit_logger import JSONLAuditLogger
from bilgedive.observability.audit_web import create_audit_app


def test_audit_web_endpoints_and_filters(tmp_path: Path) -> None:
    logger = JSONLAuditLogger(log_dir=tmp_path)
    logger.log_step(
        {
            "task_id": "tsk_1",
            "step": 1,
            "route": "ollama/qwen2.5-coder:7b",
            "tier_name": "local_free",
            "tool": "deskdive.desktop_act",
            "tier": 2,
            "approval": "AUTO_ALLOWED",
            "duration_ms": 120,
        }
    )
    logger.log_step(
        {
            "task_id": "tsk_2",
            "step": 1,
            "route": "anthropic_paid/claude-sonnet-4-6",
            "tier_name": "cloud_paid",
            "tool": "dev.git_push",
            "tier": 3,
            "event": "POLICY_DENIED",
            "reason": "Test engeli",
        }
    )

    client = TestClient(create_audit_app(log_dir=tmp_path))

    assert client.get("/").status_code == 200
    health = client.get("/api/health").json()
    assert health["ok"] is True
    assert health["bind"] == "127.0.0.1"

    dates = client.get("/api/dates").json()["dates"]
    assert len(dates) == 1

    all_logs = client.get("/api/logs").json()
    assert all_logs["stats"]["total"] == 2
    assert all_logs["stats"]["local_free"] == 1
    assert all_logs["stats"]["cloud_paid"] == 1
    assert all_logs["stats"]["errors"] == 1

    paid_only = client.get("/api/logs?tier_name=cloud_paid&risk=3").json()
    assert paid_only["stats"]["total"] == 1
    assert paid_only["items"][0]["task_id"] == "tsk_2"
