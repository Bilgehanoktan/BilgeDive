"""BilgeDive Windows Sistem Tepsisi yöneticisi."""

from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from bilgedive.ui.floating_pill import FloatingCommandPill


def _build_status_icon(hex_color: str) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#0F172A"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(4, 4, 56, 56)
    painter.setBrush(QColor(hex_color))
    painter.drawEllipse(16, 16, 32, 32)
    painter.end()
    return QIcon(pixmap)


class AgentSystemTray(QObject):
    """Sistem tepsisi: Hap Gizle/Göster, Gizlilik Modu, Denetim Paneli, Ayarlar ve Acil Durdur."""

    privacy_mode_changed = Signal(bool)
    settings_requested = Signal()
    stop_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self,
        pill: FloatingCommandPill,
        log_dir: str | Path = "logs",
        audit_url: str = "http://127.0.0.1:8765",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.pill = pill
        self.log_dir = Path(log_dir)
        self.audit_url = audit_url
        self._privacy_enabled = False

        self._icon_active = _build_status_icon("#10B981")
        self._icon_privacy = _build_status_icon("#F59E0B")
        self._icon_stopped = _build_status_icon("#EF4444")

        self.tray = QSystemTrayIcon(self._icon_active, self)
        self.tray.setToolTip("BilgeDive — Aktif")
        self.tray.activated.connect(self._on_tray_activated)

        self._build_menu()
        self.tray.show()

    def _build_menu(self) -> None:
        menu = QMenu()

        self.toggle_pill_action = QAction("Komut Hapını Gizle", menu)
        self.toggle_pill_action.triggered.connect(self.toggle_pill)
        menu.addAction(self.toggle_pill_action)

        self.privacy_action = QAction("Gizlilik Modu (Gözlemi Durdur)", menu)
        self.privacy_action.setCheckable(True)
        self.privacy_action.toggled.connect(self._on_privacy_toggled)
        menu.addAction(self.privacy_action)

        menu.addSeparator()

        audit_action = QAction("Denetim Panelini Aç (127.0.0.1)", menu)
        audit_action.triggered.connect(lambda: webbrowser.open(self.audit_url))
        menu.addAction(audit_action)

        settings_action = QAction("Model & API Ayarları (.env)", menu)
        settings_action.triggered.connect(self.settings_requested.emit)
        menu.addAction(settings_action)

        logs_action = QAction("Log Klasörünü Aç", menu)
        logs_action.triggered.connect(self._open_log_dir)
        menu.addAction(logs_action)

        menu.addSeparator()

        stop_action = QAction("Acil Durdur (Ctrl+Alt+K)", menu)
        stop_action.triggered.connect(self._on_stop_clicked)
        menu.addAction(stop_action)

        quit_action = QAction("Çıkış", menu)
        quit_action.triggered.connect(self.quit_requested.emit)
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)

    def toggle_pill(self) -> None:
        if self.pill.isVisible():
            self.pill.hide()
            self.toggle_pill_action.setText("Komut Hapını Göster")
        else:
            self.pill.show()
            self.toggle_pill_action.setText("Komut Hapını Gizle")

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_pill()

    def _on_privacy_toggled(self, enabled: bool) -> None:
        self._privacy_enabled = enabled
        if enabled:
            self.tray.setIcon(self._icon_privacy)
            self.tray.setToolTip("BilgeDive — GİZLİLİK MODU AÇIK")
        else:
            self.tray.setIcon(self._icon_active)
            self.tray.setToolTip("BilgeDive — Aktif")
        self.privacy_mode_changed.emit(enabled)

    def _on_stop_clicked(self) -> None:
        self.tray.setIcon(self._icon_stopped)
        self.stop_requested.emit()

    def set_active_icon(self) -> None:
        if not self._privacy_enabled:
            self.tray.setIcon(self._icon_active)
            self.tray.setToolTip("BilgeDive — Çalışıyor")

    def set_idle_icon(self) -> None:
        if not self._privacy_enabled:
            self.tray.setIcon(self._icon_active)
            self.tray.setToolTip("BilgeDive — Hazır")

    def _open_log_dir(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(self.log_dir.resolve()))

    def hide(self) -> None:
        self.tray.hide()
