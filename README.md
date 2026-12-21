# BilgeDive

**BilgeDive**, Windows üzerinde **OpenAI Skydive** benzeri gerçek zamanlı masaüstü/uygulama kontrolünü, yazılım geliştirme ve çoklu-ajan orkestrasyonuyla birleştiren **hibrit (ücretsiz öncelikli, ücretliye genişleyebilir)** açık kaynak tabanlı kişisel yapay zekâ işletim katmanıdır.

## Temel İlkeler

1. **Hazır Yapıları Birleştir (Composable):** Tekerleği baştan icat etmek yerine en iyi açık kaynak yapı taşlarını (Ollama, MCP ekosistemi, Windows UI Automation / `Windows-MCP`, Playwright, `faster-whisper`, LiteLLM/OpenAI-uyumlu router) temiz arayüzlerle birleştirir.
2. **Önce Ücretsiz, Gerekirse Ücretli (3 Kademeli Hibrit Router):**
   - **Kademe 0 (Yerel Ücretsiz):** RTX 4070 (8 GB VRAM) üzerinde Ollama (`qwen2.5-coder:7b`, `qwen2.5-vl:7b`) + yerel ses (`faster-whisper`, `edge-tts`/`piper`).
   - **Kademe 1 (Ücretsiz Bulut API):** Gemini Free Tier, OpenRouter `:free`, Groq.
   - **Kademe 2 (Ücretli / İsteğe Bağlı):** Claude, Gemini Pro, OpenAI, OpenRouter Paid.
3. **Hem Kontrol Et Hem Geliştir / Geliştirt:** Windows uygulamalarını ve tarayıcıyı yönetir; doğrudan kod yazar/çalıştırır veya sistemdeki diğer CLI/IDE ajanlarına görev delege eder.
4. **Güvenlik ve Anlık Kontrol:** Global acil durdurma (`Esc+Esc`), ayarlanabilir onay politikaları ve hassas pencere koruması.

## Klasör Yapısı

```text
BilgeDive/
├── AGENTS.md                  # Ajan ve geliştirme kuralları
├── README.md                  # Proje özeti
├── docs/
│   ├── ARCHITECTURE.md        # 5 katmanlı birleşik mimari ve bileşen haritası
│   └── ROADMAP.md             # Faz bazlı kurulum ve birleştirme yol haritası
├── config/
│   ├── models.example.yaml    # 3 kademeli hibrit model router şeması
│   ├── mcp_servers.example.json # Hazır MCP sunucu bağlantıları (Windows, Playwright vb.)
│   └── policies.example.yaml  # Güvenlik, onay ve acil durdurma politikaları
├── core/                      # Python orkestratör, router, kontrol, ses ve dev köprüsü
│   └── bilgedive/
│       ├── router/            # Hibrit model yönlendirici & fallback
│       ├── orchestrator/      # Görev planlama ve yürütme döngüsü
│       ├── control/           # Windows UIA + Vision fallback + tarayıcı köprüsü
│       ├── dev_bridge/        # Terminal, git, dosya ve dış ajan delegasyonu
│       ├── mcp_client/        # Standart MCP istemci yöneticisi
│       ├── voice/             # Yerel STT/TTS ve ses akışı
│       └── safety/            # Onay politikaları, kill-switch, denetim kaydı
├── desktop/                   # Windows masaüstü yüzer overlay arayüzü (Skydive UI)
├── scripts/                   # Kurulum, ortam doğrulama ve yardımcı betikler
└── tests/                     # Birim ve entegrasyon testleri
```

## Durum

- **Aktif Faz:** Faz 0 — Temel yapı, mimari sözleşmeler ve konfigürasyon şemaları kuruldu.
- **Sıradaki Adım:** Faz 1 — Ücretsiz yerel çekirdek (Python `.venv`, Ollama `qwen2.5-vl:7b`, Hibrit Model Router ve ilk sağlık/test doğrulaması).
