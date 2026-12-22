"""BilgeDive yerel .env ve çalışma modu (free_only / hybrid_free_first / pro_max) ayar penceresi."""

from __future__ import annotations

import os
import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bilgedive.core.models import RoutingMode
from bilgedive.safety.policy_engine import PolicyProfile

_ENV_KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")

ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("GEMINI_API_KEY", "Gemini API (Kademe 1 Ücretsiz / Pro)"),
    ("OPENROUTER_API_KEY", "OpenRouter API (:free + Ücretli)"),
    ("GROQ_API_KEY", "Groq API (Kademe 1 Hızlı Ücretsiz)"),
    ("ANTHROPIC_API_KEY", "Anthropic Claude API (Kademe 2 Ücretli)"),
    ("OPENAI_API_KEY", "OpenAI API (Kademe 2 Ücretli)"),
)


def _sanitize_env_value(value: str) -> str:
    """Satır sonu ve kontrol karakterlerini temizleyerek .env enjeksiyonunu önler."""
    return value.replace("\r", "").replace("\n", "").replace("\x00", "").strip()


def load_local_env(env_path: Path) -> dict[str, str]:
    """Yerel .env dosyasını okur ve os.environ içine (boş olmayanları) yükler."""
    data: dict[str, str] = {}
    if not env_path.is_file():
        return data
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = _sanitize_env_value(v).strip('"').strip("'")
        data[k] = v
        if v:
            os.environ[k] = v
    return data


def save_local_env(env_path: Path, updates: dict[str, str]) -> None:
    """Anahtarları yalnızca yerel .env dosyasına kaydeder; loglamaz."""
    existing = load_local_env(env_path)
    for k, v in updates.items():
        clean_key = k.strip()
        if not _ENV_KEY_RE.match(clean_key):
            continue
        clean = _sanitize_env_value(v)
        existing[clean_key] = clean
        if clean:
            os.environ[clean_key] = clean
        elif clean_key in os.environ:
            os.environ.pop(clean_key, None)

    lines = [
        "# BilgeDive yerel ortam degiskenleri (.gitignore icindedir, asla Git'e eklenmez)",
    ]
    for k, v in existing.items():
        if _ENV_KEY_RE.match(k):
            lines.append(f"{k}={_sanitize_env_value(v)}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class SettingsDialog(QDialog):
    """Çalışma modu ve Kademe 1–2 API anahtarı yapılandırma diyaloğu."""

    settings_saved = Signal(str)

    def __init__(
        self,
        env_path: Path,
        current_mode: RoutingMode = RoutingMode.FREE_ONLY,
        current_profile: PolicyProfile = PolicyProfile.CONFIRM_DESTRUCTIVE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.env_path = env_path
        self.setWindowTitle("BilgeDive — Model, Onay & API Ayarları")
        self.setMinimumWidth(480)
        self._inputs: dict[str, QLineEdit] = {}
        self._build_ui(current_mode, current_profile)

    def _build_ui(self, current_mode: RoutingMode, current_profile: PolicyProfile) -> None:
        existing = load_local_env(self.env_path)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        info = QLabel(
            "Anahtarlar yalnızca yerel .env dosyasına kaydedilir (.gitignore korumalıdır).\n"
            "Ücretsiz yerel Ollama modu için hiçbir bulut anahtarı gerekmez."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        form = QFormLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Sadece Ücretsiz (Yerel Ollama + Ücretsiz API)", RoutingMode.FREE_ONLY.value)
        self.mode_combo.addItem("Hibrit (Ücretsiz Öncelikli → Gerekirse Ücretli)", RoutingMode.HYBRID_FREE_FIRST.value)
        self.mode_combo.addItem("Pro Max (Doğrudan Ücretli Güçlü API)", RoutingMode.PRO_MAX.value)
        idx = self.mode_combo.findData(current_mode.value)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        form.addRow("Çalışma Modu:", self.mode_combo)

        self.profile_combo = QComboBox()
        self.profile_combo.addItem(
            "Dengeli — Editör/Masaüstü Otomatik, Tarayıcı & Riskli İşlem Onaylı",
            PolicyProfile.CONFIRM_DESTRUCTIVE.value,
        )
        self.profile_combo.addItem(
            "Akıcı (Otonom) — Yalnız Silme / Komut / Push / Riskli Kısayolda Onay",
            PolicyProfile.AUTONOMOUS.value,
        )
        self.profile_combo.addItem(
            "Adım Adım — Her Tıklama ve Yazmada Onay İste",
            PolicyProfile.STEP_BY_STEP.value,
        )
        saved_prof = existing.get("BILGEDIVE_POLICY_PROFILE", current_profile.value)
        p_idx = self.profile_combo.findData(saved_prof)
        if p_idx >= 0:
            self.profile_combo.setCurrentIndex(p_idx)
        form.addRow("Onay Profili:", self.profile_combo)

        for key, label in ENV_KEYS:
            box = QLineEdit()
            box.setEchoMode(QLineEdit.EchoMode.Password)
            box.setPlaceholderText("Boş bırakılırsa pasif kalır")
            box.setText(existing.get(key, ""))
            self._inputs[key] = box
            form.addRow(label + ":", box)

        layout.addLayout(form)

        row = QHBoxLayout()
        cancel_btn = QPushButton("İptal")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Kaydet (.env)")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        row.addStretch(1)
        row.addWidget(cancel_btn)
        row.addWidget(save_btn)
        layout.addLayout(row)

    def _on_save(self) -> None:
        mode_val = str(self.mode_combo.currentData())
        prof_val = str(self.profile_combo.currentData())
        updates = {
            "BILGEDIVE_MODE": mode_val,
            "BILGEDIVE_POLICY_PROFILE": prof_val,
        }
        for key, box in self._inputs.items():
            updates[key] = box.text()
        save_local_env(self.env_path, updates)
        self.settings_saved.emit(mode_val)
        self.accept()
