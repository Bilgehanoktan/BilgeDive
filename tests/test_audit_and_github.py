"""Audit logger ve GitHubBridge testleri."""

import json
from pathlib import Path

from bilgedive.dev_bridge.github_bridge import GitHubBridge
from bilgedive.observability.audit_logger import JSONLAuditLogger


def test_audit_logger_writes_valid_jsonl(tmp_path: Path) -> None:
    logger = JSONLAuditLogger(log_dir=tmp_path)
    logger.log_step({"task_id": "t1", "step": 1, "tool": "deskdive.desktop_act"})
    logger.log_step({"task_id": "t1", "step": 2, "event": "TASK_DONE"})

    files = list(tmp_path.glob("audit-*.jsonl"))
    assert len(files) == 1
    lines = files[0].read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert "timestamp" in first
    assert first["task_id"] == "t1"


def test_github_bridge_handles_non_git_directory(tmp_path: Path) -> None:
    bridge = GitHubBridge(tmp_path)
    st = bridge.status()
    assert st.is_git_repo is False
    assert st.remotes == []
