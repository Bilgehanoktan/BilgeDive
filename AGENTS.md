# BilgeDive — Ajan ve Proje Kuralları

## Proje Kimliği
- **Ad:** BilgeDive
- **Canonical Workspace:** `e:\Projeler\BilgeDive`
- **Hedef Platform:** Windows 11/10 (x64), birincil geliştirme makinesi RTX 4070 Laptop GPU (8 GB VRAM), 16 GB RAM, Ollama kurulu.

## Mimari İlkeler
1. **Hazır Açık Kaynak Önceliği:** Yeni bir alt sistem yazmadan önce mevcut MIT/Apache-2.0 açık kaynak projeleri (ör. `Windows-MCP`, `Playwright MCP`, `LiteLLM`, `faster-whisper`, `UI-TARS` / `OmniParser` bileşenleri) standart arayüz (özellikle MCP ve OpenAI-uyumlu API) arkasından entegre et.
2. **Ücretsiz Öncelikli Hibrit Tasarım:** Varsayılan mod her zaman `free_only` veya `hybrid_free_first` olur. Ücretli sağlayıcı adaptörleri mimaride hazır bulunur ancak kullanıcı açıkça etkinleştirmeden çağrılmaz.
3. **Çift Motorlu Kontrol:** Windows kontrolünde önce hafif ve kesin olan **UI Automation (Accessibility Tree)**, yalnızca yetersiz kaldığında **Vision (ekran görüntüsü + VLM)** katmanı kullanılır.
4. **Sır ve Gizlilik Hijyeni:**
   - API anahtarları asla koda, `config/*.example.*` dosyalarına veya Git geçmişine yazılmaz; yalnızca yerel `.env` veya Windows Credential Manager üzerinden okunur.
   - Ekran görüntüleri, ses tamponları ve geçici kayıtlar `.gitignore` içinde tutulur ve iş bitiminde temizlenir.
5. **Güvenlik ve Kill-Switch:** Masaüstü otomasyonu ve kabuk (PowerShell) yürütme katmanı her zaman `safety/` politika motorundan geçer ve global acil durdurma (`Esc+Esc`) her modda aktif kalır.

## Geliştirme Standartları
- Python bileşenleri proje içi izole `.venv` ortamında yönetilir (global `pip install` yapılmaz).
- Her yeni modül için en az bir otomatik doğrulama testi (`tests/`) eklenir.
- Önemli mimari değişiklikler `docs/ARCHITECTURE.md` ve `docs/ROADMAP.md` ile senkronize tutulur.
- **Zorunlu Plan ve İlerleme Raporlaması (Kullanıcı Tercihi):** Her anlamlı adımda ve yanıt sonunda `docs/ROADMAP.md` ile uyumlu **Detaylı Genel Plan ve Faz İlerleme Durumu** (tamamlanan, aktif, bekleyen maddeler ve genel ilerleme yüzdesi) mutlaka görünür şekilde raporlanır.
