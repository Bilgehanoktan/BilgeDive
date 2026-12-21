# BilgeDive — Birleşik (Composable) Sentez Mimarisi

## 1. Amaç

BilgeDive, Windows üzerinde **OpenAI Skydive** benzeri gerçek zamanlı masaüstü/uygulama kontrolünü, **yazılım geliştirme**, **GitHub iş akışları** ve **başka yapay zekâ araçlarına görev devretme (orchestration)** yetenekleriyle birleştiren **ücretsiz öncelikli, ücretliye genişleyebilir** modüler kişisel yapay zekâ işletim katmanıdır.

Tasarım sentez ilkesi:
- **Tekil hafif masaüstü yürütücü:** Gerçek `lymvista/DeskDive` MCP sözleşmesi (`deskdive mcp` — 6 çekirdek araç: `desktop_observe`, `desktop_act`, `overlay_annotate`, `session_status`, `session_resume`, `session_stop`) + TTL tekil masaüstü kilidi (`DesktopLeaseLock`).
- **Zorunlu güvenlik çekirdeği:** Katı durum makinesi (`StateMachine` — `POLICY_CHECK` atlanamaz), Tier 0–3 `PolicyEngine`, gizlilik filtresi, 30 sn zaman aşımlı onay ve Win32 `RegisterHotKey` (`Ctrl+Alt+K`) + `Esc+Esc` acil durdurma.
- **3 kademeli hibrit beyin + adım hafızası:** Yerel Ollama (metin + yerel VLM) → Ücretsiz Bulut API havuzu → Ücretli API (yalnız kullanıcı seçerse). Her adımda önceki aksiyon/sonuç geçmişi modele aktarılır.
- **Hafif yerel arayüz:** PySide6 + Win32 `WS_EX_NOACTIVATE` ile odak çalmayan Yüzer Komut Hapı, geri sayımlı Onay Kartı, Sistem Tepsisi (Gizlilik Modu) + `127.0.0.1` FastAPI Denetim Paneli.
- **Geliştirme, Tarayıcı ve GitHub entegrasyonu:** `Playwright MCP`, `GitHub MCP` + `gh` CLI (`dev_bridge/`), yerel PowerShell/Git/Test ve kurulu dış CLI ajanlarına delegasyon (`codex`, `claude`, `gemini`, `aider`).

---

## 2. Hedef Donanım Profili (Doğrulanmış Makine)

- **CPU:** Intel Core i7-13650HX
- **RAM:** 16 GB (15.6 GB kullanılabilir)
- **GPU:** NVIDIA GeForce RTX 4070 Laptop GPU — **8 GB VRAM (8188 MiB)**
- **Kurulu Ortam:** Ollama (`qwen2.5-coder:7b`, `qwen2.5-coder:3b`), Python 3.14, Node.js/npm, Git `2.54`, GitHub CLI (`gh 2.104`, oturum aktif).

> **VRAM Yönetimi:** 8 GB VRAM ile aynı anda tek bir 7B (4-bit) model GPU'da hızlı çalışır. Router; metin/kod/UIA adımlarında `qwen2.5-coder:7b`, yalnızca UIA yetersiz kalıp ekran görüntüsü gerektiğinde yerel VLM (`qwen2.5-vl:7b`) kullanır; ikisi de yetmezse Kademe 1 (Ücretsiz Bulut) veya kullanıcı izniyle Kademe 2 (Ücretli) katmanına çıkar.

---

## 3. Beş Katmanlı Sentez Mimarisi

```text
[1] MASAÜSTÜ ARAYÜZ, SES & GÖZLEMLENEBİLİRLİK
    • PySide6 + Win32 WS_EX_NOACTIVATE: Yüzer Komut Hapı + Geri Sayımlı Onay Kartı + Sistem Tepsisi
    • Yerel Ses (RAM-only): Bas-Konuş (Ctrl+Alt+Space) + Silero VAD + faster-whisper (RTX 4070 uyumlu)
    • Gözlemlenebilirlik: Günlük JSONL Audit Log + 127.0.0.1 FastAPI Denetim Paneli
    • Acil Durdurma: Windows RegisterHotKey (Ctrl+Alt+K) + Esc+Esc
                │
                ▼
[2] ÇEKİRDEK ORKESTRATÖR, DURUM MAKİNESİ & GÜVENLİK KAPISI
    • StateMachine: IDLE → OBSERVING → PLANNING → POLICY_CHECK → [AWAITING_APPROVAL] → EXECUTING → VERIFYING → DONE/ABORTED
    • PolicyEngine (Tier 0–3): Gizlilik filtresi, kara liste süreç/pencere, yüksek riskli kısayol/anahtar kelime
    • TaskContext History: Son N adımın araç/sonuç/hata özeti (sonsuz döngü koruması)
                │
                ▼
[3] 3 KADEMELİ HİBRİT MODEL ROUTER (Mod Kilidi: free_only | hybrid_free_first | pro_max)
    • Kademe 0 (Yerel Ücretsiz - Ollama): qwen2.5-coder:7b (Kod/Plan/UIA) + qwen2.5-vl:7b (Vision)
    • Kademe 1 (Ücretsiz Bulut API): Gemini Free Tier / OpenRouter :free / Groq
    • Kademe 2 (Ücretli - Seçilebilir): Claude / Gemini Pro / OpenAI
                │
    ┌───────────┼──────────────────────────────┐
    ▼           ▼                              ▼
[4A] MASAÜSTÜ   [4B] TARAYICI                  [4C] GELİŞTİRME, GITHUB & DELEGASYON
• DeskDive MCP  • Playwright MCP / CDP         • Git & GitHub Bridge (gh CLI + GitHub MCP)
  (deskdive mcp)  (DOM tabanlı web kontrolü)   • PowerShell / Dosya / Test
• TTL LeaseLock                                • Dış Ajan Delegasyonu (Codex, Claude,
• Vision yedek                                   Gemini CLI, Aider, MCP ekosistemi)
```

---

## 4. Hazır Açık Kaynak Bileşen Haritası

| Katman | Hazır Yapı / Standart | Lisans | Rolü |
| :--- | :--- | :--- | :--- |
| **Masaüstü Yürütücü** | `lymvista/DeskDive` (`deskdive mcp`) | Apache-2.0 | ~16 MB Rust binary; `desktop_observe`, `desktop_act`, `overlay_annotate`, `session_*` |
| **Yerel Model Sunucusu** | Ollama (`qwen2.5-coder:7b`, `qwen2.5-vl:7b`) | MIT | Kademe 0 ücretsiz metin/kod ve görsel çıkarım |
| **Tarayıcı Otomasyonu** | Playwright MCP (`@playwright/mcp`) | Apache-2.0 | DOM tabanlı web uygulaması kontrolü |
| **GitHub Entegrasyonu** | `gh` CLI + GitHub MCP (`@modelcontextprotocol/server-github`) | MIT | Repo, Branch, Issue, PR, Actions okuma ve onaylı yazma |
| **Masaüstü UI** | PySide6 + `qasync` + Win32 `WS_EX_NOACTIVATE` | LGPL / MIT | Odak çalmayan yüzer hap, onay kartı, sistem tepsisi |
| **Denetim Paneli** | FastAPI + Uvicorn (`127.0.0.1` only) | MIT / BSD | Günlük JSONL kayıtlarını filtreleme ve canlı istatistik |
| **Yerel Ses (STT)** | `faster-whisper` (veya `whisper-cli`) + `silero-vad` | MIT | Python 3.14 / RTX 4070 uyumlu RAM-only Türkçe ses çözümleme |
| **Çoklu Ajan Referansı** | `icodehq/icode-dive` + MCP standardı | Apache-2.0 | Dış kodlama ajanlarına (Codex/Claude/Gemini CLI) görev delegasyon deseni |

---

## 5. Güvenlik ve İptal İlkeleri

1. **Atlanamayan Politika Kapısı:** `StateMachine`, `PLANNING -> EXECUTING` doğrudan geçişini engeller; her aksiyon `POLICY_CHECK` aşamasından geçer.
2. **Gizlilik Öncelikli Gözlem:** Kara listedeki süreçler (`keepassxc.exe`, `1password.exe`, `bitwarden.exe` vb.) veya hassas pencere başlıkları ("şifre", "internet bankacılığı", "incognito") odaktayken ekran/UIA verisi modele gönderilmez.
3. **Anlık İptal (`kill_event`):** `Ctrl+Alt+K` veya arayüz Durdur butonu hem döngüyü hem de o an bekleyen model/onay/MCP görevini iptal eder.
4. **GitHub ve Sır Hijyeni:** `git push`, `gh pr create/merge`, `issue` yazma gibi dışa etkili GitHub işlemleri Tier 2/3 onay kapısından geçer; `.env` ve gerçek token'lar asla git geçmişine girmez.
