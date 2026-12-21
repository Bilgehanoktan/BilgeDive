# BilgeDive

**BilgeDive**, Windows üzerinde **OpenAI Skydive** benzeri gerçek zamanlı masaüstü/uygulama kontrolünü, yazılım geliştirme, GitHub iş akışları ve dış yapay zekâ ajanlarına görev devretme yetenekleriyle birleştiren **ücretsiz öncelikli, ücretliye genişleyebilir 3 kademeli hibrit** masaüstü yapay zekâ uygulamasıdır.

## Öne Çıkan Yetenekler

- **Gerçek `DeskDive v0.4.2` MCP Yürütücüsü + Win32 Gizlilik Kalkanı:** Ekran görüntüsü çekmeden önce kara listedeki süreçleri (`KeePass`, `1Password`, `Bitwarden`) ve hassas pencereleri (bankacılık, şifre, gizli pencere) engeller.
- **Zorunlu Güvenlik Çekirdeği:** Atlanamayan `POLICY_CHECK` durum makinesi, Tier 0–3 risk motoru, TTL tekil masaüstü kilidi ve global acil durdurma (`Ctrl+Alt+K`).
- **3 Kademeli Hibrit Model Router:**
  - **Kademe 0 (Yerel Ücretsiz — Ollama):** `qwen2.5-coder:7b` (kod/plan) + yerel VLM (`qwen2.5vl`)
  - **Kademe 1 (Ücretsiz Bulut API):** Gemini Free, OpenRouter `:free`, Groq
  - **Kademe 2 (Ücretli — Yalnız Seçilirse):** Anthropic Claude (native adaptör), Gemini Pro, OpenAI
- **PySide6 Odak Çalmayan Masaüstü Arayüzü:** Yüzer Komut Hapı (`WS_EX_NOACTIVATE`), geri sayımlı Onay Kartı, Sistem Tepsisi (Gizlilik Modu), `.env` Ayar Diyaloğu ve yalnızca `127.0.0.1` üzerinde çalışan FastAPI Denetim Paneli.
- **RAM-Only Yerel Sesli Komut:** Bas-Konuş (`Ctrl+Alt+Space`) + enerji VAD + `faster-whisper` (CUDA/CPU otomatik; diske ses yazmaz).
- **Geliştirme, GitHub ve Çoklu-Ajan Delegasyonu:** Workspace sınırı korumalı `DevBridge`, `GitHubBridge` (`git` + `gh`), Çoklu `MCPManager` (`DeskDive`, `Playwright`, `GitHub`, `Filesystem`) ve dış CLI ajanlarına (`codex`, `claude`, `gemini`, `aider`) onaylı görev devri.

## Hızlı Kullanım (Windows)

```powershell
# Sağlık ve ortam kontrolü
.\.venv\Scripts\bilgedive.exe doctor --workspace e:\Projeler\BilgeDive

# Canlı DeskDive + Ollama + GitHub salt-okunur duman testi
.\.venv\Scripts\bilgedive.exe smoke --workspace e:\Projeler\BilgeDive

# Masaüstü uygulamasını çift tıkla başlat (Yüzer Hap + Sistem Tepsisi + 127.0.0.1 Denetim Paneli)
.\BilgeDive.bat

# Veya sesli giriş (Ctrl+Alt+Space) ile başlat
.\BilgeDive-Sesli.bat

# PowerShell üzerinden başlatmak için:
.\scripts\start_bilgedive.ps1

# Masaüstü kısayolu oluştur
.\scripts\create_desktop_shortcut.ps1

# Tüm otomatik testleri çalıştır
$env:QT_QPA_PLATFORM="offscreen"; .\.venv\Scripts\pytest.exe -v
```

## Dokümantasyon

- Mimari: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Detaylı Genel Plan ve Canlı İlerleme: [docs/ROADMAP.md](docs/ROADMAP.md)
- Geliştirme Kuralları: [AGENTS.md](AGENTS.md)
