# BilgeDive — Detaylı Genel Plan ve Canlı İlerleme Takibi

> **Genel İlerleme:** **16 / 27 görev tamamlandı (%59)**  
> **Aktif Durum:** Faz 0 & Faz 1 tamamlandı; **Faz 2 (4/5 — %80)** canlı `DeskDive v0.4.2 MCP`, public GitHub repo (`Bilgehanoktan/BilgeDive`), `MCPManager` ve `bilgedive smoke` doğrulandı. Faz 2'de yalnızca **2.3 (`qwen2.5vl:7b` / `qwen2.5vl:3b` yerel VLM indirme)** kaldı.

---

## Faz Özeti

| Faz | Kapsam | İlerleme | Durum |
| :--- | :--- | :---: | :--- |
| **Faz 0** | Proje Yapısı, Mimari ve AI-BRAIN Kaydı | 4 / 4 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 1** | Çekirdek Motor, Güvenlik, 3 Kademeli Router, GitHub Köprüsü & Testler | 8 / 8 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 2** | GitHub Uzak Repo + Canlı Yürütücüler (`DeskDive`, `Playwright`, `qwen2.5vl`) | 4 / 5 (%80) | **Aktif (2.3 VLM İndirmesi Kaldı)** |
| **Faz 3** | PySide6 Masaüstü Uygulaması, `127.0.0.1` Denetim Paneli & Yerel Ses | 0 / 5 (%0) | Sıradaki |
| **Faz 4** | Geliştirme & Çoklu-Ajan Delegasyonu, Bulut/Ücretli Aktivasyon & Paketleme | 0 / 5 (%0) | Planlandı |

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
- [x] **1.8** Birim test doğrulaması + yerel `git init` ve ilk temiz commit (`cbd2d69`)

## Faz 2 — GitHub Uzak Repo + Canlı Yürütücüler ve Yerel Görsel Model (4 / 5 — %80)
- [x] **2.1** GitHub'da `Bilgehanoktan/BilgeDive` public uzak deposu açıldı ve `main` dalı push edildi (`https://github.com/Bilgehanoktan/BilgeDive`)
- [x] **2.2** `lymvista/DeskDive v0.4.2` SHA256 doğrulamasıyla `tools/deskdive/deskdive.exe` altına kuruldu; canlı `deskdive mcp` `tools/list`, `session_status`, `desktop_observe` (text+JPEG+envelope) doğrulandı
- [ ] **2.3** Ollama yerel görsel model (`qwen2.5vl:7b` ~6.0 GB veya `qwen2.5vl:3b` ~3.2 GB) indirmesinin tamamlanması ve canlı Vision Fallback testi *(ilk deneme %16 / 956 MB'da kesildi, resume edilebilir)*
- [x] **2.4** Çoklu MCP İstemci Yöneticisi (`core/bilgedive/mcp_client/manager.py`: `DeskDive` + `Playwright` + `GitHub` + `Filesystem`) yazıldı ve birim testleriyle doğrulandı
- [x] **2.5** Canlı uçtan uca `bilgedive smoke` (gerçek `DeskDive MCP` + gerçek `Ollama` + gerçek `GitHubBridge`) ve **27/27 `pytest` PASS** doğrulandı

## Faz 3 — PySide6 Masaüstü Uygulaması, Denetim Paneli ve Yerel Ses (0 / 5 — %0)
- [ ] **3.1** PySide6 + `qasync` + Win32 `WS_EX_NOACTIVATE` odak çalmayan Yüzer Komut Hapı (`FloatingCommandPill`)
- [ ] **3.2** Sağ-alt geri sayımlı Onay Kartı (`ApprovalCard`) ve Sistem Tepsisi (`AgentSystemTray` + tek tık Gizlilik Modu + Mod Seçici)
- [ ] **3.3** Yalnızca `127.0.0.1` üzerinde çalışan FastAPI Yerel Denetim Paneli (`audit_web.py`)
- [ ] **3.4** Python 3.14 / RTX 4070 uyumlu yerel ses hattı: Bas-Konuş (`Ctrl+Alt+Space`) + Silero VAD + `faster-whisper` (RAM-only)
- [ ] **3.5** `main_gui.py` canlı GUI entegrasyon doğrulaması (durum çakışması giderilmiş ses + görev yönetimi)

## Faz 4 — Geliştirme & Çoklu-Ajan Delegasyonu, Bulut/Ücretli Aktivasyon ve Paketleme (0 / 5 — %0)
- [ ] **4.1** `dev_bridge/` tam sürüm: kontrollü PowerShell, dosya okuma/yazma, Git, test çalıştırma ve GitHub PR/Issue akışı
- [ ] **4.2** Dış ajan delegasyon köprüsü (`icode-dive` deseni): kurulu CLI ajanlarına (`codex`, `claude`, `gemini`, `aider`) görev devri
- [ ] **4.3** Kademe 1 Ücretsiz Bulut API aktivasyonu (`GEMINI_API_KEY` / `OPENROUTER_API_KEY` / `GROQ_API_KEY`) ve canlı fallback testi
- [ ] **4.4** Kademe 2 Ücretli sağlayıcı (Anthropic / OpenAI / Gemini Pro) isteğe bağlı eskalasyon ve arayüzden anahtar/mod yönetimi
- [ ] **4.5** Tek tık Windows masaüstü başlatıcısı / kısayol paketlemesi ve son kabul testleri
