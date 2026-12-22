"""Sağ-alt köşede beliren, geri sayımlı ve odak çalmayan PySide6 Onay Kartı."""

from __future__ import annotations

import asyncio
import ctypes
import json
import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bilgedive.core.models import PolicyDecision, ProposedAction, RiskTier
from bilgedive.safety.redaction import redact_sensitive

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
MAX_PREVIEW_CHARS = 600


class ApprovalCard(QWidget):
    """Geri sayımlı, odak çalmayan riskli aksiyon onay kartı."""

    decided = Signal(bool)

    def __init__(
        self,
        action: ProposedAction,
        decision: PolicyDecision,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._action = action
        self._decision = decision
        self._total_ms = max(500, int(decision.approval_ttl_sec * 1000))
        self._remaining_ms = self._total_ms
        self._resolved = False

        self._setup_window_flags()
        self._build_ui()
        self._position_bottom_right()

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    def _setup_window_flags(self) -> None:
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def _apply_win32_no_activate(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_NOACTIVATE)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_no_activate()

    def paintEvent(self, event) -> None:
        # Windows katmanlı (WA_TranslucentBackground) pencerede geri sayım çiziminde hayalet piksel kalmasın
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.end()
        super().paintEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)

        card = QFrame()
        card.setObjectName("approvalCard")
        card.setFixedWidth(400)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        is_high = self._decision.tier >= RiskTier.HIGH
        tier_text = (
            f"Tier {int(self._decision.tier)} — Yüksek Risk"
            if is_high
            else f"Tier {int(self._decision.tier)} — Onay Gerekli"
        )
        badge = QLabel(tier_text)
        badge.setObjectName("tierBadgeHigh" if is_high else "tierBadgeMed")

        self.countdown_label = QLabel(f"{int(self._decision.approval_ttl_sec)} sn")
        self.countdown_label.setObjectName("countdownLabel")

        header.addWidget(badge)
        header.addStretch(1)
        header.addWidget(self.countdown_label)
        layout.addLayout(header)

        reason_lbl = QLabel(self._decision.reason)
        reason_lbl.setObjectName("reasonLabel")
        reason_lbl.setWordWrap(True)
        layout.addWidget(reason_lbl)

        safe_args = redact_sensitive(self._action.args, max_str_len=240)
        args_pretty = json.dumps(safe_args, ensure_ascii=False, indent=2)
        if len(args_pretty) > MAX_PREVIEW_CHARS:
            args_pretty = args_pretty[:MAX_PREVIEW_CHARS] + "\n…"
        preview_box = QLabel(f"Araç: {self._action.tool}\n{args_pretty}")
        preview_box.setObjectName("previewBox")
        preview_box.setWordWrap(True)
        layout.addWidget(preview_box)

        self.progress = QProgressBar()
        self.progress.setObjectName("ttlBar")
        self.progress.setRange(0, self._total_ms)
        self.progress.setValue(self._total_ms)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        layout.addWidget(self.progress)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.reject_btn = QPushButton("Reddet")
        self.reject_btn.setObjectName("rejectBtn")
        self.reject_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reject_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reject_btn.clicked.connect(lambda: self._finish(False))

        self.approve_btn = QPushButton("Onayla")
        self.approve_btn.setObjectName("approveBtn")
        self.approve_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.approve_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.approve_btn.clicked.connect(lambda: self._finish(True))

        btn_row.addWidget(self.reject_btn, stretch=1)
        btn_row.addWidget(self.approve_btn, stretch=1)
        layout.addLayout(btn_row)

        root.addWidget(card)

        self.setStyleSheet(
            """
            #approvalCard {
                background-color: rgba(15, 23, 42, 245);
                border: 1px solid rgba(249, 115, 22, 145);
                border-radius: 14px;
            }
            #tierBadgeHigh {
                background-color: rgba(239, 68, 68, 55); color: #FCA5A5;
                border: 1px solid rgba(239, 68, 68, 130); border-radius: 8px;
                padding: 3px 8px; font-size: 11px; font-weight: 700;
            }
            #tierBadgeMed {
                background-color: rgba(245, 158, 11, 55); color: #FDE68A;
                border: 1px solid rgba(245, 158, 11, 130); border-radius: 8px;
                padding: 3px 8px; font-size: 11px; font-weight: 700;
            }
            #countdownLabel { color: #94A3B8; font-size: 12px; font-weight: 600; }
            #reasonLabel { color: #F8FAFC; font-size: 13px; font-weight: 500; }
            #previewBox {
                background-color: rgba(30, 41, 59, 220); color: #CBD5E1;
                border: 1px solid rgba(148, 163, 184, 50); border-radius: 8px;
                padding: 8px 10px; font-family: Consolas, monospace; font-size: 11px;
            }
            #ttlBar { background-color: rgba(51, 65, 85, 180); border: none; border-radius: 2px; }
            #ttlBar::chunk { background-color: #F97316; border-radius: 2px; }
            #rejectBtn {
                background-color: rgba(51, 65, 85, 220); color: #F1F5F9;
                border: 1px solid rgba(148, 163, 184, 80); border-radius: 8px;
                padding: 8px; font-size: 12px; font-weight: 600;
            }
            #rejectBtn:hover { background-color: rgba(71, 85, 105, 240); }
            #approveBtn {
                background-color: rgba(16, 185, 129, 220); color: #FFFFFF;
                border: none; border-radius: 8px; padding: 8px; font-size: 12px; font-weight: 700;
            }
            #approveBtn:hover { background-color: rgba(5, 150, 105, 245); }
            """
        )

    def _position_bottom_right(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.x() + geo.width() - self.width() - 20
        y = geo.y() + geo.height() - self.height() - 20
        self.move(x, y)

    def _on_tick(self) -> None:
        self._remaining_ms -= 100
        if self._remaining_ms <= 0:
            self.progress.setValue(0)
            self.countdown_label.setText("0 sn")
            self._finish(False)
            return
        self.progress.setValue(self._remaining_ms)
        secs = (self._remaining_ms + 999) // 1000
        self.countdown_label.setText(f"{secs} sn")

    def cancel_silent(self) -> None:
        """Dış iptalde zamanlayıcıyı durdurup sinyal tetiklemeden kapatır."""
        self._resolved = True
        self._timer.stop()
        self.close()

    def _finish(self, approved: bool) -> None:
        if self._resolved:
            return
        self._resolved = True
        self._timer.stop()
        self.decided.emit(approved)
        self.close()


class PySideApprovalHandler:
    """PolicyEngine'in approval_handler parametresi için async PySide6 köprüsü."""

    async def __call__(self, action: ProposedAction, decision: PolicyDecision) -> bool:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        card = ApprovalCard(action=action, decision=decision)

        def on_decided(approved: bool) -> None:
            if not future.done():
                future.set_result(approved)

        card.decided.connect(on_decided)
        card.show()

        try:
            return await future
        except asyncio.CancelledError:
            card.cancel_silent()
            return False
        finally:
            card._timer.stop()
            card.deleteLater()
