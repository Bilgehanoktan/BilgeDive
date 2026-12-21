# BilgeDive — Detaylı Genel Plan ve Canlı İlerleme Takibi

> **Genel İlerleme:** **26 / 27 görev tamamlandı (%96)** — Tüm yazılım/UI/ses/denetim/geliştirme/delegasyon/başlatıcı fazları tamamlandı (**35/35 `pytest` PASS**).  
> **Tek Kalan Harici Madde (2.3):** Yerel VLM (`qwen2.5vl:7b` veya `qwen2.5vl:3b`) indirmesi, `C:` diskinde yalnızca **4.58 GB** boş yer kaldığı için durduruldu (`E:` diskinde **49.64 GB** boş yer var; `OLLAMA_MODELS=E:\OllamaModels` ile tek komutla tamamlanabilir).

---

## Faz Özeti

| Faz | Kapsam | İlerleme | Durum |
| :--- | :--- | :---: | :--- |
| **Faz 0** | Proje Yapısı, Mimari ve AI-BRAIN Kaydı | 4 / 4 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 1** | Çekirdek Motor, Güvenlik, 3 Kademeli Router, GitHub Köprüsü & Testler | 8 / 8 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 2** | GitHub Uzak Repo + Canlı Yürütücüler (`DeskDive`, `Playwright`, `qwen2.5vl`) | 4 / 5 (%80) | **2.3 `C:` Disk Alanı Bekliyor** |
| **Faz 3** | PySide6 Masaüstü Uygulaması, `127.0.0.1` Denetim Paneli & Yerel Ses | 5 / 5 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 4** | Geliştirme & Çoklu-Ajan Delegasyonu, Bulut/Ücretli Aktivasyon & Paketleme | 5 / 5 (%100) | Tamamlandı (`VERIFIED`) |

---

## Faz 0 — Proje Yapısı ve Mimari Temel (4 / 4 — %100)
- [x] **0.1** Donanım ve ortam doğrulaması (RTX 4070 8 GB VRAM, 16 GB RAM, Ollama, Python 3.14, Node, Git, `gh` CLI)
- [x] **0.2** Birleşik sentez mimari ve kural belgeleri (`AGENTS.md`, `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`)
- [x] **0.3** Konfigürasyon şema şablonları (`models.example.yaml`, `mcp_servers.example.json`, `policies.example.yaml`, `.env.example`, `.gitignore`)
- [x] **0.4** AI-BRAIN canlı proje kartı (`BilgeDive.md`) ve `PROJELER.md` fihrist bağlantısı

## Faz 1 — Çekirdek Motor, Güvenlik, 3 Kademeli Hibrit Router ve GitHub Köprüsü (8 / 8 — %100)
- [x] **1.1** İzole `.venv` ortamı, `pyproject.toml` ve dondurulmuş `requirements.txt`
- [x] **1.2** Çekirdek modeller (`models.py`), zorunlu `POLICY_CHECK` durum makinesi (`state_machine.py`)
- [x] **1.3** Anlık `kill_event` iptalli, adım hafızalı ve final audit loglu `HybridOrchestrator` (`orchestrator.py`)
- [x] **1.4** Tier 0–3 `PolicyEngine` (`policy_engine.py`): gizlilik filtresi (Türkçe `İ` bug'ı düzeltildi), onay profilleri, 30 sn TTL
- [x] **1.5** Gerçek `lymvista/DeskDive` MCP sözleşmesi (`deskdive mcp`, 6 gerçek araç) + TTL `DesktopLeaseLock`
- [x] **1.6** 3 kademeli `HybridModelRouter` (`local_free` text+vision → `cloud_free` → `cloud_paid`), `free_only` mod kilidi ve adım geçmişi
- [x] **1.7** Gözlemlenebilirlik (`JSONLAuditLogger`, `WindowsKillSwitch`) + `GitHubBridge` (`git` + `gh`) + `bilgedive doctor` CLI
- [x] **1.8** Birim test doğrulaması + yerel `git init` ve temiz commit

## Faz 2 — GitHub Uzak Repo + Canlı Yürütücüler ve Yerel Görsel Model (4 / 5 — %80)
- [x] **2.1** GitHub'da `Bilgehanoktan/BilgeDive` public uzak deposu açıldı ve `main` dalı push edildi (`https://github.com/Bilgehanoktan/BilgeDive`)
- [x] **2.2** `lymvista/DeskDive v0.4.2` SHA256 doğrulamasıyla `tools/deskdive/deskdive.exe` altına kuruldu; canlı `deskdive mcp` `tools/list`, `session_status`, `desktop_observe` doğrulandı
- [ ] **2.3** Ollama yerel görsel model (`qwen2.5vl:7b` veya `qwen2.5vl:3b`) indirmesi — *`C:` diskinde 4.58 GB boş yer kaldığı için durduruldu; `OLLAMA_MODELS=E:\OllamaModels` ile `E:` diskine (49.64 GB boş) taşınıp indirilmeli*
- [x] **2.4** Çoklu MCP İstemci Yöneticisi (`core/bilgedive/mcp_client/manager.py`: `DeskDive` + `Playwright` + `GitHub` + `Filesystem`)
- [x] **2.5** Canlı uçtan uca `bilgedive smoke` (gerçek `DeskDive MCP` + gerçek `Ollama` + gerçek `GitHubBridge`)

## Faz 3 — PySide6 Masaüstü Uygulaması, Denetim Paneli ve Yerel Ses (5 / 5 — %100)
- [x] **3.1** PySide6 + `qasync` + Win32 `WS_EX_NOACTIVATE` odak çalmayan Yüzer Komut Hapı (`core/bilgedive/ui/floating_pill.py`)
- [x] **3.2** Sağ-alt geri sayımlı Onay Kartı (`approval_ui.py`) ve Sistem Tepsisi (`system_tray.py` + tek tık Gizlilik Modu + Mod Seçici)
- [x] **3.3** Yalnızca `127.0.0.1` üzerinde çalışan FastAPI Yerel Denetim Paneli (`core/bilgedive/observability/audit_web.py`)
- [x] **3.4** Python 3.14 / RTX 4070 uyumlu RAM-only yerel ses hattı: Bas-Konuş (`Ctrl+Alt+Space`) + enerji VAD + `faster-whisper` (`core/bilgedive/voice/voice_ptt.py`)
- [x] **3.5** `core/bilgedive/main_gui.py` tam GUI giriş noktası + offscreen PySide6 & FastAPI `TestClient` doğrulaması

## Faz 4 — Geliştirme & Çoklu-Ajan Delegasyonu, Bulut/Ücretli Aktivasyon ve Paketleme (5 / 5 — %100)
- [x] **4.1** `core/bilgedive/dev_bridge/dev_tools.py`: workspace sınırı korumalı dosya okuma/yazma, kontrollü PowerShell ve test koşumu
- [x] **4.2** `core/bilgedive/dev_bridge/agent_delegator.py`: dış CLI kodlama ajanları (`codex`, `claude`, `gemini`, `aider`) keşfi ve onaylı görev delegasyonu
- [x] **4.3** Kademe 1 Ücretsiz Bulut adaptörleri (`Gemini Free`, `OpenRouter :free`, `Groq`) + yerel `.env` ayar penceresi (`settings_dialog.py`)
- [x] **4.4** Kademe 2 Ücretli sağlayıcı (native `Anthropic` + `OpenAI` + `Gemini Pro`) adaptörleri ve arayüzden anlık mod geçişi (`Ücretsiz` / `Hibrit` / `Pro`)
- [x] **4.5** Tek tık Windows başlatıcıları (`scripts/start_bilgedive.ps1`, `scripts/start_audit_panel.ps1`, `scripts/create_desktop_shortcut.ps1`), `bilgedive-gui` & `bilgedive-audit` giriş noktaları ve **35/35 `pytest` PASS**
