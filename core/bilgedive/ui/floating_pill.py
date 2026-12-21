"""Windows'ta odak çalmayan (WS_EX_NOACTIVATE) PySide6 Yüzer Komut Hapı."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bilgedive.core.models import AgentState, RoutingMode

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000

STATE_STYLES: dict[AgentState, tuple[str, str]] = {
    AgentState.IDLE: ("Hazır", "#64748B"),
    AgentState.OBSERVING: ("Gözlemliyor", "#0EA5E9"),
    AgentState.PLANNING: ("Planlıyor", "#8B5CF6"),
    AgentState.POLICY_CHECK: ("Kontrol", "#F59E0B"),
    AgentState.AWAITING_APPROVAL: ("Onay Bekliyor", "#F97316"),
    AgentState.EXECUTING: ("Yürütüyor", "#10B981"),
    AgentState.VERIFYING: ("Doğruluyor", "#14B8A6"),
    AgentState.PAUSED: ("Duraklatıldı", "#EAB308"),
    AgentState.DONE: ("Tamamlandı", "#22C55E"),
    AgentState.ABORTED: ("Durduruldu", "#EF4444"),
}


class FocusableLineEdit(QLineEdit):
    focus_requested = Signal()
    focus_released = Signal()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.focus_requested.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.clearFocus()
            self.focus_released.emit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.focus_released.emit()


class FloatingCommandPill(QWidget):
    """Her zaman üstte duran, odak çalmayan BilgeDive komut, mod ve durum hapı."""

    goal_submitted = Signal(str)
    mode_changed = Signal(str)
    settings_requested = Signal()
    stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_offset: QPoint | None = None
        self._pulse_on = True
        self._current_state = AgentState.IDLE
        self._current_color = "#64748B"

        self._setup_window_flags()
        self._build_ui()
        self._position_bottom_center()

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(550)
        self._pulse_timer.timeout.connect(self._toggle_pulse)

        self.set_state(AgentState.IDLE)
        self.set_model_route("ollama/qwen2.5-coder:7b")

    def _setup_window_flags(self) -> None:
        # WindowDoesNotAcceptFocus KULLANILMAZ; açılışta odak çalmamak için
        # WA_ShowWithoutActivating + Win32 WS_EX_NOACTIVATE kullanılır, böylece
        # metin kutusuna tıklandığında klavye ile sorunsuz yazılabilir.
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def _set_win32_no_activate(self, enabled: bool) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enabled:
                ex_style |= WS_EX_NOACTIVATE
            else:
                ex_style &= ~WS_EX_NOACTIVATE
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._set_win32_no_activate(True)

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(6)

        self.pill = QFrame()
        self.pill.setObjectName("pillContainer")
        self.pill.setFixedHeight(50)
        self.pill.setMinimumWidth(680)

        shadow = QGraphicsDropShadowEffect(self.pill)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 140))
        self.pill.setGraphicsEffect(shadow)

        layout = QHBoxLayout(self.pill)
        layout.setContentsMargins(14, 6, 10, 6)
        layout.setSpacing(8)

        self.status_dot = QLabel()
        self.status_dot.setFixedSize(10, 10)

        self.status_badge = QLabel("Hazır")
        self.status_badge.setObjectName("statusBadge")

        self.input_box = FocusableLineEdit()
        self.input_box.setObjectName("goalInput")
        self.input_box.setPlaceholderText("BilgeDive görevi yaz ve Enter'a bas... (Ses: Ctrl+Alt+Space)")
        self.input_box.returnPressed.connect(self._on_submit)
        self.input_box.focus_requested.connect(self.enable_input_focus)
        self.input_box.focus_released.connect(self.disable_input_focus)

        self.mode_selector = QComboBox()
        self.mode_selector.setObjectName("modeSelector")
        self.mode_selector.addItem("Ücretsiz", RoutingMode.FREE_ONLY.value)
        self.mode_selector.addItem("Hibrit", RoutingMode.HYBRID_FREE_FIRST.value)
        self.mode_selector.addItem("Pro", RoutingMode.PRO_MAX.value)
        self.mode_selector.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mode_selector.currentIndexChanged.connect(self._on_mode_index_changed)

        self.model_badge = QLabel("Ollama")
        self.model_badge.setObjectName("modelBadge")
        self.mic_btn = QPushButton("🎤")
        self.mic_btn.setObjectName("settingsButton")
        self.mic_btn.setToolTip("Basılı tut: konuş; bırak: gönder (Ctrl+Alt+Space)")
        self.mic_btn.setAccessibleName("Mikrofon: basılı tutarak konuş")
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mic_btn.setFixedWidth(36)
        self.mic_btn.setEnabled(False)

        self.settings_btn = QPushButton("Ayarlar")
        self.settings_btn.setObjectName("settingsButton")
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.settings_btn.clicked.connect(self.settings_requested.emit)

        self.stop_btn = QPushButton("Durdur")
        self.stop_btn.setObjectName("stopButton")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stop_btn.clicked.connect(self.stop_requested.emit)

        layout.addWidget(self.status_dot)
        layout.addWidget(self.status_badge)
        layout.addWidget(self.input_box, stretch=1)
        layout.addWidget(self.mode_selector)
        layout.addWidget(self.model_badge)
        layout.addWidget(self.mic_btn)
        layout.addWidget(self.settings_btn)
        layout.addWidget(self.stop_btn)
        root_layout.addWidget(self.pill)

        # Görev sonucu / canlı hata mesajı gösteren kapatılabilir alt şerit
        self.result_bar = QFrame()
        self.result_bar.setObjectName("resultBar")
        self.result_bar.setVisible(False)
        res_layout = QHBoxLayout(self.result_bar)
        res_layout.setContentsMargins(14, 6, 10, 6)
        res_layout.setSpacing(8)
        self.result_label = QLabel("")
        self.result_label.setObjectName("resultLabel")
        self.result_label.setWordWrap(True)
        close_res_btn = QPushButton("✕")
        close_res_btn.setObjectName("closeResultBtn")
        close_res_btn.setFixedSize(22, 22)
        close_res_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        close_res_btn.clicked.connect(lambda: self.result_bar.setVisible(False))
        res_layout.addWidget(self.result_label, stretch=1)
        res_layout.addWidget(close_res_btn)
        root_layout.addWidget(self.result_bar)

        self.setStyleSheet(
            """
            #pillContainer {
                background-color: rgba(15, 23, 42, 238);
                border: 1px solid rgba(148, 163, 184, 75);
                border-radius: 25px;
            }
            #resultBar {
                background-color: rgba(15, 23, 42, 240);
                border: 1px solid rgba(56, 189, 248, 110);
                border-radius: 12px;
            }
            #resultLabel { color: #E2E8F0; font-size: 12px; }
            #closeResultBtn {
                background: transparent; color: #94A3B8; border: none; font-size: 12px; font-weight: 700;
            }
            #closeResultBtn:hover { color: #FFFFFF; }
            #statusBadge { color: #F8FAFC; font-size: 12px; font-weight: 600; padding: 2px 6px; }
            #goalInput { background: transparent; border: none; color: #F1F5F9; font-size: 13px; }
            #modeSelector {
                background-color: rgba(30, 41, 59, 220);
                color: #E2E8F0;
                border: 1px solid rgba(148, 163, 184, 80);
                border-radius: 10px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #modelBadge { font-size: 11px; font-weight: 600; padding: 4px 10px; border-radius: 12px; }
            #settingsButton {
                background-color: rgba(51, 65, 85, 210);
                color: #E2E8F0; border: 1px solid rgba(148, 163, 184, 70);
                border-radius: 12px; padding: 5px 10px; font-size: 11px; font-weight: 600;
            }
            #settingsButton:hover { background-color: rgba(71, 85, 105, 240); }
            #stopButton {
                background-color: rgba(239, 68, 68, 215);
                color: #FFFFFF; border: none; border-radius: 14px;
                padding: 5px 12px; font-size: 12px; font-weight: 600;
            }
            #stopButton:hover { background-color: rgba(220, 38, 38, 245); }
            """
        )

    def show_message(self, text: str, is_error: bool = False) -> None:
        self.result_label.setText(text[:360])
        border = "rgba(239, 68, 68, 160)" if is_error else "rgba(56, 189, 248, 120)"
        self.result_bar.setStyleSheet(
            f"#resultBar {{ background-color: rgba(15, 23, 42, 242); border: 1px solid {border}; border-radius: 12px; }}"
        )
        self.result_bar.setVisible(True)
        self.adjustSize()

    def _position_bottom_center(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y() + geo.height() - self.height() - 28
        self.move(x, y)

    def _on_mode_index_changed(self, idx: int) -> None:
        val = self.mode_selector.itemData(idx)
        if val:
            self.mode_changed.emit(str(val))

    def set_routing_mode(self, mode: RoutingMode) -> None:
        idx = self.mode_selector.findData(mode.value)
        if idx >= 0 and idx != self.mode_selector.currentIndex():
            self.mode_selector.setCurrentIndex(idx)

    def enable_input_focus(self) -> None:
        self._set_win32_no_activate(False)
        self.activateWindow()
        self.input_box.setFocus(Qt.FocusReason.MouseFocusReason)

    def disable_input_focus(self) -> None:
        self.input_box.clearFocus()
        self._set_win32_no_activate(True)

    def notify_busy(self, goal: str) -> None:
        if not self.input_box.text():
            self.input_box.setText(goal)
            self.show_message("Görev sürüyor; istek gönderilmedi. Bitince Enter ile gönder.", is_error=True)
        else:
            self.show_message("Görev sürüyor; yeni istek gönderilmedi. Mevcut taslak korundu.", is_error=True)

    def _on_submit(self) -> None:
        text = self.input_box.text().strip()
        if not text:
            return
        self.input_box.clear()
        self.disable_input_focus()
        self.goal_submitted.emit(text)

    def set_voice_status(self, mode: str) -> None:
        """Ses durumunu gösterir; aktif çalışan bir görevin durum rozetini ezmez."""
        if mode == "listening":
            self.status_badge.setText("Dinliyor...")
            self._apply_dot_color("#EF4444")
            self.input_box.setPlaceholderText("Konuşun... (Ctrl+Alt+Space bırakınca gönderilir)")
        elif mode == "transcribing":
            self.status_badge.setText("Çözümlüyor...")
            self._apply_dot_color("#38BDF8")
            self.input_box.setPlaceholderText("Yerel Whisper metne çeviriyor...")
        else:
            self.input_box.setPlaceholderText("BilgeDive görevi yaz... (Ses: Ctrl+Alt+Space)")
            if self._current_state in {AgentState.IDLE, AgentState.DONE, AgentState.ABORTED}:
                self.set_state(self._current_state)

    def set_state(self, state: AgentState) -> None:
        self._current_state = state
        label, color = STATE_STYLES.get(state, (state.value, "#94A3B8"))
        self._current_color = color
        self.status_badge.setText(label)
        self._apply_dot_color(color)

        active_states = {
            AgentState.OBSERVING,
            AgentState.PLANNING,
            AgentState.POLICY_CHECK,
            AgentState.EXECUTING,
            AgentState.VERIFYING,
        }
        if state in active_states:
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
            self._pulse_on = True
            self._apply_dot_color(color)

    def set_model_route(self, route: str) -> None:
        lower = route.lower()
        short_name = route.split("/", 1)[-1]
        if lower.startswith("ollama/"):
            self.model_badge.setText(f"Yerel: {short_name}")
            self.model_badge.setStyleSheet(
                "background-color: rgba(16, 185, 129, 55); color: #A7F3D0; "
                "border: 1px solid rgba(52, 211, 153, 120); border-radius: 12px; "
                "padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )
        elif "free" in lower:
            self.model_badge.setText(f"Ücretsiz API: {short_name}")
            self.model_badge.setStyleSheet(
                "background-color: rgba(245, 158, 11, 55); color: #FDE68A; "
                "border: 1px solid rgba(251, 191, 36, 120); border-radius: 12px; "
                "padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )
        else:
            self.model_badge.setText(f"Pro: {short_name}")
            self.model_badge.setStyleSheet(
                "background-color: rgba(139, 92, 246, 65); color: #DDD6FE; "
                "border: 1px solid rgba(167, 139, 250, 120); border-radius: 12px; "
                "padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )

    def _apply_dot_color(self, hex_color: str) -> None:
        self.status_dot.setStyleSheet(f"background-color: {hex_color}; border-radius: 5px;")

    def _toggle_pulse(self) -> None:
        self._pulse_on = not self._pulse_on
        self._apply_dot_color(self._current_color if self._pulse_on else "#334155")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        event.accept()
