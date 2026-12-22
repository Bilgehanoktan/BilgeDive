"""3 kademeli hibrit router (mod kilidi, yerel vision, fallback ve adım hafızası) testleri."""

import json
import httpx
import pytest

from bilgedive.core.models import Observation, RoutingMode, StepRecord, TaskContext
from bilgedive.router.hybrid_router import (
    CloudProviderSpec,
    HybridModelRouter,
    HybridRouterConfig,
    ModelRoutingError,
)


@pytest.mark.asyncio
async def test_router_uses_ollama_text_and_passes_step_history() -> None:
    captured_payload: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "qwen2.5-coder:7b"
        captured_payload.update(json.loads(body["messages"][1]["content"]))
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "is_final": False,
                            "tool": "deskdive.desktop_act",
                            "args": {"action": "click", "target": "Kaydet"},
                            "rationale": "Kaydet butonuna tıkla",
                        }
                    )
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(HybridRouterConfig(), http_client=client)
    ctx = TaskContext(
        task_id="t1",
        goal="Dosyayı kaydet",
        step_index=2,
        history=[
            StepRecord(
                step=1,
                tool="deskdive.desktop_act",
                args={"action": "type", "text": "Merhaba"},
                model_route="ollama/qwen2.5-coder:7b",
                ok=True,
                ui_changed=True,
            )
        ],
    )
    obs = Observation(active_window="Notlar", process_name="notepad.exe", uia_tree={"id": "btn_save"})
    action = await router.plan_next(ctx, obs)

    assert action.model_route == "ollama/qwen2.5-coder:7b"
    assert action.tier_name == "local_free"
    assert len(captured_payload["previous_steps"]) == 1
    assert captured_payload["previous_steps"][0]["step"] == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_router_uses_local_vision_before_cloud_when_uia_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "qwen2.5vl:3b"
        assert body["messages"][1]["images"] == ["BASE64IMG"]
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {"is_final": True, "tool": "", "args": {}, "rationale": "Görsel doğrulandı"}
                    )
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(HybridRouterConfig(), http_client=client)
    ctx = TaskContext(task_id="t2", goal="Görsel kontrol", mode=RoutingMode.FREE_ONLY)
    obs = Observation(active_window="Canvas", process_name="app.exe", uia_tree=None, screenshot_b64="BASE64IMG")
    action = await router.plan_next(ctx, obs)

    assert action.model_route == "ollama/qwen2.5vl:3b"
    assert action.tier_name == "local_free"
    await client.aclose()


@pytest.mark.asyncio
async def test_free_only_never_escalates_to_paid_even_when_key_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-paid")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Ollama down")

    cfg = HybridRouterConfig(
        active_mode=RoutingMode.FREE_ONLY,
        allow_paid_escalation=True,
        cloud_paid_enabled=True,
        cloud_paid_providers=[
            CloudProviderSpec(
                name="openai_paid",
                tier="cloud_paid",
                base_url="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
                plan_model="gpt-5",
            )
        ],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(cfg, http_client=client)
    ctx = TaskContext(task_id="t3", goal="Test", mode=RoutingMode.FREE_ONLY)
    obs = Observation(active_window="Notlar", process_name="notepad.exe", uia_tree={"id": "x"})

    with pytest.raises(ModelRoutingError):
        await router.plan_next(ctx, obs)
    await client.aclose()


@pytest.mark.asyncio
async def test_hybrid_mode_escalates_to_cloud_free_then_paid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-free-key")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/chat":
            return httpx.Response(500, text="Ollama error")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "is_final": False,
                                    "tool": "deskdive.desktop_act",
                                    "args": {"action": "scroll", "direction": "down"},
                                    "rationale": "Cloud free fallback",
                                }
                            )
                        }
                    }
                ]
            },
        )

    cfg = HybridRouterConfig(
        active_mode=RoutingMode.HYBRID_FREE_FIRST,
        cloud_free_enabled=True,
        cloud_free_providers=[
            CloudProviderSpec(
                name="gemini_free",
                tier="cloud_free",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                api_key_env="GEMINI_API_KEY",
                plan_model="gemini-2.5-flash",
            )
        ],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(cfg, http_client=client)
    ctx = TaskContext(task_id="t4", goal="Kaydır", mode=RoutingMode.HYBRID_FREE_FIRST)
    obs = Observation(active_window="Tarayıcı", process_name="chrome.exe", uia_tree={"id": "doc"})
    action = await router.plan_next(ctx, obs)

    assert action.tier_name == "cloud_free"
    assert action.model_route == "gemini_free/gemini-2.5-flash"
    await client.aclose()


@pytest.mark.asyncio
async def test_pro_max_uses_anthropic_native_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.anthropic.com"
        assert request.headers["x-api-key"] == "sk-ant-test"
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"is_final": True, "tool": "", "args": {}, "rationale": "Claude tamamladı"}
                        ),
                    }
                ]
            },
        )

    cfg = HybridRouterConfig(
        active_mode=RoutingMode.PRO_MAX,
        cloud_paid_enabled=True,
        allow_paid_escalation=True,
        cloud_paid_providers=[
            CloudProviderSpec(
                name="anthropic_paid",
                tier="cloud_paid",
                base_url="",
                api_key_env="ANTHROPIC_API_KEY",
                plan_model="claude-sonnet-4-6",
                provider_type="anthropic",
            )
        ],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(cfg, http_client=client)
    ctx = TaskContext(task_id="t5", goal="Mimari incele", mode=RoutingMode.PRO_MAX)
    obs = Observation(active_window="VS Code", process_name="code.exe", uia_tree={"id": "editor"})
    action = await router.plan_next(ctx, obs)

    assert action.tier_name == "cloud_paid"
    assert action.model_route == "anthropic_paid/claude-sonnet-4-6"
    assert action.is_final is True
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("config_mode", [RoutingMode.PRO_MAX, RoutingMode.HYBRID_FREE_FIRST])
async def test_task_level_free_only_never_calls_cloud_apis(
    monkeypatch: pytest.MonkeyPatch,
    config_mode: RoutingMode,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "free-key")
    monkeypatch.setenv("OPENAI_API_KEY", "paid-key")
    called_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_hosts.append(request.url.host or "")
        return httpx.Response(500, text="Ollama unavailable")

    cfg = HybridRouterConfig(
        active_mode=config_mode,
        allow_paid_escalation=True,
        cloud_free_enabled=True,
        cloud_free_providers=[
            CloudProviderSpec(
                name="gemini_free",
                tier="cloud_free",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                api_key_env="GEMINI_API_KEY",
                plan_model="gemini-2.5-flash",
            )
        ],
        cloud_paid_enabled=True,
        cloud_paid_providers=[
            CloudProviderSpec(
                name="openai_paid",
                tier="cloud_paid",
                base_url="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
                plan_model="gpt-5",
            )
        ],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(cfg, http_client=client)
    ctx = TaskContext(task_id="t_lock", goal="Yerel kal", mode=RoutingMode.FREE_ONLY)
    obs = Observation(active_window="Notlar", process_name="notepad.exe", uia_tree={"ok": True})

    with pytest.raises(ModelRoutingError):
        await router.plan_next(ctx, obs)

    assert called_hosts
    assert all(host == "127.0.0.1" for host in called_hosts)
    await client.aclose()


@pytest.mark.asyncio
async def test_cloud_payload_redacts_secrets_in_history_and_uia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "free-key")
    sent_text = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal sent_text
        if request.url.path == "/api/chat":
            return httpx.Response(500, text="Ollama down")
        sent_text = request.content.decode("utf-8")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"is_final": True, "tool": "", "args": {}, "rationale": "Tamam"}
                            )
                        }
                    }
                ]
            },
        )

    cfg = HybridRouterConfig(
        active_mode=RoutingMode.HYBRID_FREE_FIRST,
        cloud_free_enabled=True,
        cloud_free_providers=[
            CloudProviderSpec(
                name="gemini_free",
                tier="cloud_free",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                api_key_env="GEMINI_API_KEY",
                plan_model="gemini-2.5-flash",
            )
        ],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(cfg, http_client=client)
    secret_openai = "sk-liveSecretToken1234567890"
    secret_gh = "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz1234"
    secret_pwd = "SuperGizliParola99!"

    ctx = TaskContext(
        task_id="t_redact",
        goal="Durumu özetle",
        mode=RoutingMode.HYBRID_FREE_FIRST,
        history=[
            StepRecord(
                step=1,
                tool="dev.read_file",
                args={"api_key": secret_openai, "note": f"Bearer {secret_gh}"},
                model_route="ollama/qwen2.5-coder:7b",
                ok=False,
                result_preview=f"key={secret_openai}",
                error=f"auth failed with {secret_gh}",
            )
        ],
    )
    obs = Observation(
        active_window="VS Code",
        process_name="code.exe",
        uia_tree={
            "editor_text": f"OPENAI_API_KEY={secret_openai}",
            "password": secret_pwd,
        },
    )
    action = await router.plan_next(ctx, obs)
    assert action.is_final is True
    assert secret_openai not in sent_text
    assert secret_gh not in sent_text
    assert secret_pwd not in sent_text
    assert "***REDACTED***" in sent_text
    await client.aclose()


@pytest.mark.asyncio
async def test_unhealthy_local_model_cooldown_and_escalate_tier_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called_models: list[str] = []
    fail_7b = True

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        called_models.append(model)
        if model == "qwen2.5-coder:7b" and fail_7b:
            return httpx.Response(500, text="OOM")
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {"is_final": True, "tool": "", "args": {}, "rationale": f"{model} OK"}
                    )
                }
            },
        )

    fake_now = 1000.0
    monkeypatch.setattr("bilgedive.router.hybrid_router.time.monotonic", lambda: fake_now)

    cfg = HybridRouterConfig(
        active_mode=RoutingMode.FREE_ONLY,
        local_unhealthy_cooldown_sec=180.0,
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = HybridModelRouter(cfg, http_client=client)
    obs = Observation(active_window="Notlar", process_name="notepad.exe", uia_tree={"ok": True})

    # 1. çağrı: 7b 500 verir -> 3b'ye düşer, 7b cooldown'a girer
    a1 = await router.plan_next(TaskContext(task_id="c1", goal="Test"), obs)
    assert a1.model_route == "ollama/qwen2.5-coder:3b"

    # 2. çağrı (escalate_tier=True, bulut kapalı): 7b hala sağlıksız olduğu için doğrudan 3b'ye düşmeli
    a2 = await router.plan_next(TaskContext(task_id="c2", goal="Test", escalate_tier=True), obs)
    assert a2.model_route == "ollama/qwen2.5-coder:3b"
    assert called_models == ["qwen2.5-coder:7b", "qwen2.5-coder:3b", "qwen2.5-coder:3b"]

    # 3. çağrı: 180 sn cooldown dolunca 7b tekrar denenmeli ve başarılı olmalı
    fake_now += 181.0
    fail_7b = False
    a3 = await router.plan_next(TaskContext(task_id="c3", goal="Test"), obs)
    assert a3.model_route == "ollama/qwen2.5-coder:7b"
    await client.aclose()


@pytest.mark.asyncio
async def test_vision_png_mime_and_resilient_json_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-vision")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-vision")
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode("ascii")
    webp_b64 = base64.b64encode(b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 8).decode("ascii")

    assert HybridModelRouter._detect_image_mime(png_b64) == "image/png"
    assert HybridModelRouter._detect_image_mime(webp_b64) == "image/webp"

    # Açıklama metni + JSON + son söz içeren yanıt hatasız ayrıştırılmalı
    extracted = HybridModelRouter._extract_json_dict(
        'Elbette, analizim şöyle:\n{"is_final": true, "tool": "", "args": {}, "rationale": "PNG okundu"}\nİyi çalışmalar!'
    )
    assert extracted["is_final"] is True
    assert extracted["rationale"] == "PNG okundu"

    captured_openai_url = ""
    captured_anthropic_mime = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_openai_url, captured_anthropic_mime
        body = json.loads(request.content.decode("utf-8"))
        if request.url.host == "api.openai.com":
            captured_openai_url = body["messages"][1]["content"][1]["image_url"]["url"]
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": 'Ön açıklama:\n{"is_final": true, "tool": "", "args": {}, "rationale": "OpenAI PNG OK"}\nSon not.'
                            }
                        }
                    ]
                },
            )
        captured_anthropic_mime = body["messages"][0]["content"][0]["source"]["media_type"]
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": 'İşte karar:\n{"is_final": true, "tool": "", "args": {}, "rationale": "Anthropic PNG OK"}',
                    }
                ]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    obs = Observation(active_window="Canvas", process_name="app.exe", uia_tree=None, screenshot_b64=png_b64)

    cfg_openai = HybridRouterConfig(
        active_mode=RoutingMode.PRO_MAX,
        cloud_paid_enabled=True,
        allow_paid_escalation=True,
        cloud_paid_providers=[
            CloudProviderSpec(
                name="openai_paid",
                tier="cloud_paid",
                base_url="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
                plan_model="gpt-5",
                vision_model="gpt-5",
            )
        ],
    )
    a_openai = await HybridModelRouter(cfg_openai, http_client=client).plan_next(
        TaskContext(task_id="v1", goal="Ekranda ne görünüyor?", mode=RoutingMode.PRO_MAX),
        obs,
    )
    assert captured_openai_url.startswith("data:image/png;base64,")
    assert a_openai.rationale == "OpenAI PNG OK"

    cfg_ant = HybridRouterConfig(
        active_mode=RoutingMode.PRO_MAX,
        cloud_paid_enabled=True,
        allow_paid_escalation=True,
        cloud_paid_providers=[
            CloudProviderSpec(
                name="anthropic_paid",
                tier="cloud_paid",
                base_url="",
                api_key_env="ANTHROPIC_API_KEY",
                plan_model="claude-sonnet-4-6",
                vision_model="claude-sonnet-4-6",
                provider_type="anthropic",
            )
        ],
    )
    a_ant = await HybridModelRouter(cfg_ant, http_client=client).plan_next(
        TaskContext(task_id="v2", goal="Ekranda ne görünüyor?", mode=RoutingMode.PRO_MAX),
        obs,
    )
    assert captured_anthropic_mime == "image/png"
    assert a_ant.rationale == "Anthropic PNG OK"
    await client.aclose()
