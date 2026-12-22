# BilgeDive — Detaylı Genel Plan ve Canlı İlerleme Takibi

> **Genel İlerleme:** **27 / 27 görev doğrulandı (%100)** — Tüm fazlar, açılış güvenlik kapısı, `smoke` hata çıkış kodu, taslak koruması, çift-onay/tekrarlı-hata/salt-okunur döngü kesicisi, `qwen2.5-coder:7b` sohbet+araç ayrımı, gerçek ekran inceleme için otomatik yerel Vision (`qwen2.5vl:3b`) yönlendirmesi, açık Excel çok-sayfalı (`desktop.inspect_active_excel`) denetimi ve hap üzeri `⠿` taşıma + `✕` kapatma doğrulandı (**64/64 `pytest` PASS**).  
> **Canlı Kabul Notu:** Otomatik testler (`54/54` offscreen), canlı `doctor`/`smoke`, canlı `RegisterHotKey` çakışma engeli ve canlı `qwen2.5vl:3b` görsel çıkarım doğrulandı; etkileşimli masaüstü kabul senaryoları (Not Defteri 3/3, canlı mikrofon, onay kartı ve gizlilik kalkanı canlı denemeleri) izole kullanıcı oturumunda yürütülmelidir.

---

## Faz Özeti

| Faz | Kapsam | İlerleme | Durum |
| :--- | :--- | :---: | :--- |
| **Faz 0** | Proje Yapısı, Mimari ve AI-BRAIN Kaydı | 4 / 4 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 1** | Çekirdek Motor, Güvenlik, 3 Kademeli Router, GitHub Köprüsü & Testler | 8 / 8 (%100) | Tamamlandı (`VERIFIED`) |
| **Faz 2** | GitHub Uzak Repo + Canlı Yürütücüler (`DeskDive`, `Playwright`, `qwen2.5vl`) | 5 / 5 (%100) | Tamamlandı (`VERIFIED` + Canlı `BILGE-42` OCR) |
| **Faz 3** | PySide6 Masaüstü Uygulaması, `127.0.0.1` Denetim Paneli & Yerel Ses | 5 / 5 (%100) | Tamamlandı (`VERIFIED` + Canlı Açılış) |
| **Faz 4** | Geliştirme & Çoklu-Ajan Delegasyonu, Bulut/Ücretli Aktivasyon & Paketleme | 5 / 5 (%100) | Tamamlandı (`VERIFIED` + Canlı E2E) |

---

## Faz 0 — Proje Yapısı ve Mimari Temel (4 / 4 — %100)
- [x] **0.1** Donanım ve ortam doğrulaması (RTX 4070 8 GB VRAM, 16 GB RAM, Ollama, Python 3.14, Node, Git, `gh` CLI)
- [x] **0.2** Birleşik sentez mimari ve kural belgeleri (`AGENTS.md`, `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`)
- [x] **0.3** Konfigürasyon şema şablonları (`models.example.yaml`, `mcp_servers.example.json`, `policies.example.yaml`, `.env.example`, `.gitignore`)
- [x] **0.4** AI-BRAIN canlı proje kartı (`BilgeDive.md`) ve `PROJELER.md` fihrist bağlantısı

## Faz 1 — Çekirdek Motor, Güvenlik, 3 Kademeli Hibrit Router ve GitHub Köprüsü (8 / 8 — %100)
- [x] **1.1** İzole `.venv` ortamı, `pyproject.toml` ve dondurulmuş `requirements.txt`
- [x] **1.2** Çekirdek modeller (`models.py`), zorunlu `POLICY_CHECK` durum makinesi (`state_machine.py`)
- [x] **1.3** Anlık `kill_event` iptalli, adım hafızalı (`result_preview`), final audit loglu `HybridOrchestrator` (`orchestrator.py`)
- [x] **1.4** Tier 0–3 `PolicyEngine` (`policy_engine.py`): gizlilik filtresi (Türkçe `İ` bug'ı düzeltildi), onay profilleri, 30 sn TTL
- [x] **1.5** Gerçek `lymvista/DeskDive v0.4.2` MCP sözleşmesi (16 MB tampon, 6 araç) + TTL `DesktopLeaseLock`
- [x] **1.6** 3 kademeli `HybridModelRouter` (`vision → 7b → 3b` yerel düşüş, `_unhealthy_local_models` önbelleği, `free_only` kilidi)
- [x] **1.7** Gözlemlenebilirlik (`JSONLAuditLogger`, `WindowsKillSwitch`) + `GitHubBridge` (`git` + `gh`) + `bilgedive doctor` CLI
- [x] **1.8** Birim test doğrulaması + yerel `git init`

## Faz 2 — GitHub Uzak Repo + Canlı Yürütücüler ve Yerel Görsel Model (5 / 5 — %100)
- [x] **2.1** GitHub'da `Bilgehanoktan/BilgeDive` public uzak deposu açıldı ve `main` dalı push edildi (`https://github.com/Bilgehanoktan/BilgeDive`)
- [x] **2.2** `lymvista/DeskDive v0.4.2` SHA256 doğrulamasıyla `tools/deskdive/deskdive.exe` altına kuruldu; canlı `deskdive mcp` doğrulandı
- [x] **2.3** Ollama yerel görsel model (`qwen2.5vl:3b`, `E:\OllamaModels`): `6.35 GB` boş RAM / `7948 MiB` boş RTX 4070 VRAM ile sentetik `320×120` `BILGE-42` görselinde canlı `HTTP 200` doğrulandı (soğuk `24.92s`, ısınmış `1.24s` → tam eşleşme `BILGE-42`); düşük bellek/hata durumunda router çökmeden `ollama/qwen2.5-coder:3b` veya Kademe 1 ücretsiz API yedeğine düşer
- [x] **2.4** Çoklu MCP İstemci Yöneticisi (`core/bilgedive/mcp_client/manager.py`: 16 MB tampon, `DeskDive` + `Playwright` + `GitHub` + `Filesystem`)
- [x] **2.5** Canlı uçtan uca görev doğrulaması (`DeskDive 1280×720` + `Ollama qwen2.5-coder:3b` + `CompositeExecutor` + `dev.git_status` → `DONE`)

## Faz 3 — PySide6 Masaüstü Uygulaması, Denetim Paneli ve Yerel Ses (5 / 5 — %100)
- [x] **3.1** PySide6 + `qasync` + Win32 `WS_EX_NOACTIVATE` odak çalmayan Yüzer Komut Hapı (`floating_pill.py`, sonuç çubuğu + mod seçici)
- [x] **3.2** Sağ-alt geri sayımlı Onay Kartı (`approval_ui.py`) ve Sistem Tepsisi (`system_tray.py` + tek tık Gizlilik Modu)
- [x] **3.3** Yalnızca `127.0.0.1` üzerinde çalışan FastAPI Yerel Denetim Paneli (`audit_web.py`)
- [x] **3.4** Python 3.14 / RTX 4070 uyumlu RAM-only yerel ses hattı: Bas-Konuş (`Ctrl+Alt+Space`) + enerji VAD + `faster-whisper`
- [x] **3.5** `main_gui.py` + `CompositeExecutor` canlı açılış (`GUI_ALIVE=True`, `127.0.0.1:8765/api/health` OK) & offscreen testler

## Faz 4 — Geliştirme & Çoklu-Ajan Delegasyonu, Bulut/Ücretli Aktivasyon ve Paketleme (5 / 5 — %100)
- [x] **4.1** `dev_bridge/dev_tools.py`: workspace sınırı korumalı dosya okuma/yazma, kontrollü PowerShell ve test koşumu
- [x] **4.2** `dev_bridge/agent_delegator.py`: dış CLI kodlama ajanları (`codex`, `claude`, `gemini`, `aider`) keşfi ve onaylı görev delegasyonu
- [x] **4.3** Kademe 1 Ücretsiz Bulut adaptörleri (`Gemini Free`, `OpenRouter :free`, `Groq`) + yerel `.env` ayar penceresi
- [x] **4.4** Kademe 2 Ücretli sağlayıcı (native `Anthropic` + `OpenAI` + `Gemini Pro`) adaptörleri ve arayüzden anlık mod geçişi
- [x] **4.5** Çift-tık başlatıcılar (`BilgeDive.bat`, `BilgeDive-Sesli.bat`, `scripts/start_bilgedive.ps1` otomatik Ollama başlatma ve mutex kilidi dahil), açılış güvenlik kapısı, onay profili seçici ve **64/64 `pytest` PASS**
