# BilgeDive — Sentez Yol Haritası

## Faz 0 — Temel Yapı ve Sözleşmeler (Tamamlandı)
- [x] `e:\Projeler\BilgeDive` klasör mimarisi, `AGENTS.md`, `README.md`, şema şablonları
- [x] AI-BRAIN canlı proje kartı (`BilgeDive.md`) ve `PROJELER.md` bağlantısı

## Faz 1 — Çekirdek Motor, Güvenlik, 3 Kademeli Router, GitHub Köprüsü ve Testler (Aktif)
- [ ] İzole Python `.venv` kurulumu (`httpx`, `PyYAML`, `pydantic`, `pytest`, `pytest-asyncio`)
- [ ] `core/bilgedive/core/`: `models.py` (adım hafızalı `TaskContext`), `state_machine.py`, `orchestrator.py` (anlık `kill_event` iptalli + final audit loglu)
- [ ] `core/bilgedive/safety/policy_engine.py`: Tier 0–3 risk motoru, gizlilik filtresi, 30 sn zaman aşımlı onay ve profil desteği
- [ ] `core/bilgedive/control/`: `lease_lock.py` (TTL tekil kilit) + `deskdive_mcp.py` (**gerçek `deskdive mcp` sözleşmesi**: `desktop_observe`, `desktop_act`, `overlay_annotate`, `session_*`)
- [ ] `core/bilgedive/router/hybrid_router.py`: 3 kademeli router (`local_free` Ollama text+vision → `cloud_free` → `cloud_paid`), mod kilidi (`free_only` / `hybrid_free_first` / `pro_max`) ve adım hafızası
- [ ] `core/bilgedive/observability/`: `audit_logger.py` (günlük JSONL) + `kill_switch.py` (Win32 `RegisterHotKey`)
- [ ] `core/bilgedive/dev_bridge/github_bridge.py`: `git` + `gh` CLI köprüsü (repo/durum/PR/issue)
- [ ] Kapsamlı `pytest` birim test paketi + lokal `git init` ve ilk temiz commit

## Faz 2 — Canlı Yürütücüler ve Yerel Görsel Model
- [ ] `lymvista/DeskDive` Windows kurulumu ve gerçek `deskdive mcp` canlı duman testi
- [ ] Ollama `qwen2.5-vl:7b` (RTX 4070 8 GB) kurulumu ve Vision Fallback testi
- [ ] `Playwright MCP` ve `GitHub MCP` istemci entegrasyonu
- [ ] GitHub uzak deposunun (`Bilgehanoktan/BilgeDive`, private/public kullanıcı seçimiyle) bağlanması

## Faz 3 — PySide6 Masaüstü Arayüzü, Denetim Paneli ve Yerel Ses
- [ ] `desktop/` (PySide6 + `qasync`): odak çalmayan Yüzer Komut Hapı (`WS_EX_NOACTIVATE`), geri sayımlı Onay Kartı, Sistem Tepsisi (Gizlilik Modu + Mod Seçici)
- [ ] `core/bilgedive/observability/audit_web.py`: yalnızca `127.0.0.1` üzerinde çalışan FastAPI denetim paneli
- [ ] `core/bilgedive/voice/`: Python 3.14 / RTX 4070 uyumlu Bas-Konuş (`Ctrl+Alt+Space`) + Silero VAD + `faster-whisper` (RAM-only)

## Faz 4 — Geliştirme & Çoklu-Ajan Delegasyonu + İleri Katmanlar
- [ ] `dev_bridge/`: PowerShell/test yürütücüsü ve dış CLI ajan delegasyonu (`codex`, `claude`, `gemini`, `aider`)
- [ ] Ücretsiz bulut API anahtarları (`GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`) ve isteğe bağlı ücretli eskalasyon aktivasyonu
- [ ] Tek tık Windows başlatıcı / paketleme
