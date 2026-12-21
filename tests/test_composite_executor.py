"""CompositeExecutor ve VLM 404 -> yerel metin modeli fallback regresyon testleri."""

import json
from pathlib import Path
import httpx
import pytest

from bilgedive.core.composite_executor import CompositeExecutor
from bilgedive.core.models import Observation, ProposedAction, RiskTier, RoutingMode, TaskContext
from bilgedive.router.hybrid_router import HybridModelRouter, HybridRouterConfig
from bilgedive.safety.policy_engine import PolicyConfig, PolicyEngine


@pytest.mark.asyncio
async def test_composite_executor_routes_git_and_dev_without_deskdive(tmp_path: Path) -> None:
    cfg = PolicyConfig(
        trusted_processes_for_tier2={"code.exe"},
        tool_tiers={"dev.write_file": RiskTier.MEDIUM, "dev.git_status": RiskTier.READ_ONLY},
    )
    exec_ = CompositeExecutor(workspace=tmp_path, policy=PolicyEngine(cfg), deskdive=None)

    obs = await exec_.observe()
    assert obs.uia_tree is not None
    assert obs.uia_tree["deskdive_ready"] is False

    w_res = await exec_.execute(
        ProposedAction(
            tool="dev.write_file",
            args={"path": "not.txt", "content": "test"},
            model_route="ollama/test",
        )
    )
    assert w_res["ok"] is True

    r_res = await exec_.execute(
        ProposedAction(tool="dev.read_file", args={"path": "not.txt"}, model_route="ollama/test")
    )
    assert r_res["ok"] is True
    assert r_res["result"]["content"] == "test"

    g_res = await exec_.execute(
        ProposedAction(tool="dev.git_status", args={}, model_route="ollama/test")
    )
    assert g_res["ok"] is True
    assert g_res["result"]["is_git_repo"] is False


@pytest.mark.asyncio
async def test_router_degrades_from_missing_local_vlm_404_to_local_text() -> None:
    called_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        called_models.append(body["model"])
        if body["model"] == "qwen2.5vl:3b":
            return httpx.Response(404, json={"error": "model not found"})
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {"is_final": True, "tool": "", "args": {}, "rationale": "Yerel metin modeliyle tamamlandı."}
                    )
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(HybridRouterConfig(), http_client=client)
    ctx = TaskContext(task_id="t_vlm404", goal="Aktif pencereyi söyle", mode=RoutingMode.FREE_ONLY)
    obs = Observation(active_window="VS Code", process_name="code.exe", uia_tree=None, screenshot_b64="IMG")

    action = await router.plan_next(ctx, obs)
    assert called_models == ["qwen2.5vl:3b", "qwen2.5-coder:7b"]
    assert action.is_final is True
    assert action.model_route == "ollama/qwen2.5-coder:7b"
    await client.aclose()


@pytest.mark.asyncio
async def test_router_degrades_from_7b_oom_500_to_3b_and_caches_unhealthy() -> None:
    called_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        called_models.append(body["model"])
        if body["model"] == "qwen2.5-coder:7b":
            return httpx.Response(500, json={"error": "failed to allocate Vulkan0 buffer"})
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {"is_final": True, "tool": "", "args": {}, "rationale": "3b ile tamamlandı."}
                    )
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(HybridRouterConfig(), http_client=client)
    ctx = TaskContext(task_id="t_oom", goal="Test", mode=RoutingMode.FREE_ONLY)
    obs = Observation(active_window="VS Code", process_name="code.exe", uia_tree={"ok": True})

    a1 = await router.plan_next(ctx, obs)
    a2 = await router.plan_next(ctx, obs)
    assert a1.model_route == "ollama/qwen2.5-coder:3b"
    assert a2.model_route == "ollama/qwen2.5-coder:3b"
    # 7b ikinci çağrıda önbellekten atlanmalı (sadece 1 kez denenmiş olmalı)
    assert called_models == ["qwen2.5-coder:7b", "qwen2.5-coder:3b", "qwen2.5-coder:3b"]
    await client.aclose()
