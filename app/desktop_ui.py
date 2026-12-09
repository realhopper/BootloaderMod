"""Native light-mode desktop GUI for BootloaderMod (PySide6 / Qt 6 Widgets)."""

from __future__ import annotations

import datetime
import json
import math
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QPointF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import __app_name__, __version__
from .backup import list_backup_sessions
from .config import (
    ToolConfig,
    check_required_files,
    ensure_app_directories,
    get_app_root,
    load_config,
    refresh_missing_paths,
    save_config,
)
from .device import AdbFastbootClient, DeviceSnapshot, detect_edl_devices, stop_bundled_adb_server
from .edl_backend import EdlTimeoutError, is_edl_timeout_message
from .logger import SingleFileRunLogger, get_last_log_path
from .workflows import BootloaderWorkflows

LIGHT_STYLESHEET = """
QMainWindow, QWidget#CentralCanvas {
    background-color: #f3f4f6;
    color: #111827;
    font-family: "Malgun Gothic", "Noto Sans CJK KR", "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
    font-weight: 400;
}
QWidget {
    color: #111827;
    font-weight: 400;
}
QWidget#TransparentPane {
    background: transparent;
}
QFrame#TopNav {
    background-color: #ffffff;
    border: none;
}
QFrame#Card {
    background-color: #ffffff;
    border: none;
    border-radius: 16px;
}
QFrame#CardReady {
    background-color: #dcfce7;
    border: none;
    border-radius: 16px;
}
QFrame#SubCard {
    background-color: #f5f6f8;
    border: none;
    border-radius: 12px;
}
QFrame#SubCardReady {
    background-color: #eefbf3;
    border: none;
    border-radius: 12px;
}
QFrame#DevCardOff {
    background-color: #111827;
    border: none;
    border-radius: 16px;
}
QFrame#DevCardWarn {
    background-color: #facc15;
    border: none;
    border-radius: 16px;
}
QFrame#DevCardReady {
    background-color: #16a34a;
    border: none;
    border-radius: 16px;
}
QFrame#TerminalCard {
    background-color: #111827;
    border: none;
    border-radius: 14px;
}
QFrame#StatusBarFrame {
    background-color: #ffffff;
    border: none;
}

/* Titles (only elements allowed to use bold) */
QLabel#BrandTitle {
    font-size: 16px;
    font-weight: 700;
    color: #111827;
    background: transparent;
}
QLabel#HeroTitle {
    font-size: 22px;
    font-weight: 700;
    color: #111827;
    background: transparent;
}
QLabel#CardTitle {
    font-size: 15px;
    font-weight: 700;
    color: #111827;
    background: transparent;
}
QLabel#DevHeroTitle {
    font-size: 15px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}
QLabel#DevHeroMetric {
    font-size: 20px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}
QLabel#DevHeroTitleDark {
    font-size: 15px;
    font-weight: 700;
    color: #111827;
    background: transparent;
}
QLabel#DevHeroMetricDark {
    font-size: 20px;
    font-weight: 700;
    color: #111827;
    background: transparent;
}
QLabel#TerminalTitle {
    font-size: 13px;
    font-weight: 700;
    color: #f3f4f6;
    background: transparent;
}

/* Non-title text (strictly regular weight 400) */
QLabel#BrandSub {
    font-size: 11.5px;
    font-weight: 400;
    color: #6b7280;
    background: transparent;
}
QLabel#BigMetric {
    font-size: 24px;
    font-weight: 400;
    color: #111827;
    background: transparent;
}
QLabel#BigMetricGreen {
    font-size: 24px;
    font-weight: 400;
    color: #15803d;
    background: transparent;
}
QLabel#Muted {
    color: #6b7280;
    font-size: 12px;
    font-weight: 400;
    background: transparent;
}
QLabel#BodyText {
    color: #374151;
    font-size: 12.5px;
    font-weight: 400;
    background: transparent;
}
QLabel#LogPathText {
    color: #1f2937;
    font-size: 12.5px;
    font-weight: 400;
    background: transparent;
}
QLabel#DevHeroSub {
    color: rgba(255, 255, 255, 0.88);
    font-size: 12.5px;
    font-weight: 400;
    background: transparent;
}
QLabel#DevHeroSubDark {
    color: #3f2207;
    font-size: 12.5px;
    font-weight: 400;
    background: transparent;
}
QLabel#StepBadge {
    background-color: #f3f4f6;
    color: #4b5563;
    border: none;
    border-radius: 8px;
    padding: 3px 10px;
    max-height: 24px;
    font-size: 12px;
    font-weight: 400;
}
QLabel#StepBadgeBlue {
    background-color: #eef2ff;
    color: #3b5bfd;
    border: none;
    border-radius: 8px;
    padding: 3px 10px;
    max-height: 24px;
    font-size: 12px;
    font-weight: 400;
}
QLabel#StepBadgeDanger {
    background-color: #fef2f2;
    color: #dc2626;
    border: none;
    border-radius: 8px;
    padding: 3px 10px;
    max-height: 24px;
    font-size: 12px;
    font-weight: 400;
}
QLabel#StepBadgeGreen {
    background-color: #ecfdf5;
    color: #059669;
    border: none;
    border-radius: 8px;
    padding: 3px 10px;
    max-height: 24px;
    font-size: 12px;
    font-weight: 400;
}
QLabel#BannerWarn {
    background-color: #fffbeb;
    border: none;
    border-radius: 10px;
    padding: 9px 12px;
    color: #92400e;
    font-size: 12.5px;
    font-weight: 400;
}
QLabel#BannerSuccess {
    background-color: #ecfdf5;
    border: none;
    border-radius: 10px;
    padding: 9px 12px;
    color: #065f46;
    font-size: 12.5px;
    font-weight: 400;
}
QLabel#BannerDanger {
    background-color: #fef2f2;
    border: none;
    border-radius: 10px;
    padding: 9px 12px;
    color: #991b1b;
    font-size: 12.5px;
    font-weight: 400;
}

/* Navigation Pill Tabs */
QPushButton#NavPill {
    background-color: #f3f4f6;
    color: #4b5563;
    border: 1px solid #f3f4f6;
    border-radius: 18px;
    min-height: 34px;
    max-height: 34px;
    min-width: 78px;
    padding: 0px 18px;
    font-size: 13px;
    font-weight: 400;
}
QPushButton#NavPill:hover {
    background-color: #e5e7eb;
    border: 1px solid #e5e7eb;
    color: #111827;
}
QPushButton#NavPill:checked {
    background-color: #111827;
    border: 1px solid #111827;
    color: #ffffff;
}
QPushButton#NavIconBtn {
    background-color: #f3f4f6;
    color: #374151;
    border: 1px solid #f3f4f6;
    border-radius: 18px;
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
    padding: 0px;
}
QPushButton#NavIconBtn:hover {
    background-color: #e5e7eb;
    border: 1px solid #e5e7eb;
}
QPushButton#NavIconBtn:checked {
    background-color: #111827;
    border: 1px solid #111827;
}

/* Unified Pill Action Buttons (shape unified with NavPill across ALL tabs) */
QPushButton#BtnBlack {
    background-color: #111827;
    color: #ffffff;
    border: 1px solid #111827;
    border-radius: 19px;
    min-height: 36px;
    max-height: 36px;
    padding: 0px 18px;
    font-size: 13px;
    font-weight: 400;
}
QPushButton#BtnBlack:hover:enabled {
    background-color: #27272a;
    border: 1px solid #27272a;
}
QPushButton#BtnBlack:disabled {
    background-color: #9ca3af;
    border: 1px solid #9ca3af;
}
QPushButton#BtnBlue {
    background-color: #3b5bfd;
    color: #ffffff;
    border: 1px solid #3b5bfd;
    border-radius: 19px;
    min-height: 36px;
    max-height: 36px;
    padding: 0px 18px;
    font-size: 13px;
    font-weight: 400;
}
QPushButton#BtnBlue:hover:enabled {
    background-color: #2f4be0;
    border: 1px solid #2f4be0;
}
QPushButton#BtnBlue:disabled {
    background-color: #93a7fd;
    border: 1px solid #93a7fd;
}
QPushButton#BtnDanger {
    background-color: #dc2626;
    color: #ffffff;
    border: 1px solid #dc2626;
    border-radius: 19px;
    min-height: 36px;
    max-height: 36px;
    padding: 0px 18px;
    font-size: 13px;
    font-weight: 400;
}
QPushButton#BtnDanger:hover:enabled {
    background-color: #b91c1c;
    border: 1px solid #b91c1c;
}
QPushButton#BtnDanger:disabled {
    background-color: #fca5a5;
    border: 1px solid #fca5a5;
}
QPushButton#BtnSoft {
    background-color: #f3f4f6;
    color: #1f2937;
    border: 1px solid #f3f4f6;
    border-radius: 19px;
    min-height: 36px;
    max-height: 36px;
    padding: 0px 16px;
    font-size: 13px;
    font-weight: 400;
}
QPushButton#BtnSoft:hover:enabled {
    background-color: #e5e7eb;
    border: 1px solid #e5e7eb;
}
QPushButton#BtnSoft:disabled {
    color: #9ca3af;
}

/* Unified Compact Utility Pill Buttons */
QPushButton#BtnSmall {
    background-color: #f3f4f6;
    color: #374151;
    border: 1px solid #f3f4f6;
    border-radius: 15px;
    min-height: 28px;
    max-height: 28px;
    padding: 0px 14px;
    font-size: 12px;
    font-weight: 400;
}
QPushButton#BtnSmall:hover:enabled {
    background-color: #e5e7eb;
    border: 1px solid #e5e7eb;
}
QPushButton#BtnSmall:checked {
    background-color: #111827;
    color: #ffffff;
    border: 1px solid #111827;
}
QPushButton#BtnDarkGhost {
    background-color: #1f2937;
    color: #d1d5db;
    border: 1px solid #374151;
    border-radius: 14px;
    min-height: 26px;
    max-height: 26px;
    padding: 0px 12px;
    font-size: 11.5px;
    font-weight: 400;
}
QPushButton#BtnDarkGhost:hover {
    background-color: #374151;
    color: #ffffff;
}

/* Form Inputs */
QLineEdit, QComboBox {
    background-color: #f5f6f8;
    color: #111827;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    min-height: 34px;
    padding: 0px 10px;
    font-weight: 400;
    selection-background-color: #3b5bfd;
    selection-color: #ffffff;
}
QLineEdit:focus, QComboBox:focus {
    background-color: #ffffff;
    border: 1px solid #3b5bfd;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QCheckBox {
    spacing: 8px;
    color: #374151;
    font-weight: 400;
    background: transparent;
}
QCheckBox:disabled {
    color: #9ca3af;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1.5px solid #9ca3af;
    border-radius: 4px;
    background-color: #ffffff;
}
QCheckBox::indicator:hover:enabled {
    border: 1.5px solid #3b5bfd;
}
QCheckBox::indicator:checked {
    background-color: #111827;
    border: 1.5px solid #111827;
    image: url(__CHECKMARK_URL__);
}
QCheckBox::indicator:disabled {
    background-color: #f3f4f6;
    border: 1.5px solid #d1d5db;
}
QCheckBox::indicator:checked:disabled {
    background-color: #9ca3af;
    border: 1.5px solid #9ca3af;
    image: url(__CHECKMARK_URL__);
}
QProgressBar#StatusProgress {
    background-color: #e5e7eb;
    border: none;
    border-radius: 4px;
    max-height: 8px;
    min-height: 8px;
}
QProgressBar#StatusProgress::chunk {
    background-color: #3b5bfd;
    border-radius: 4px;
}
QPlainTextEdit#TerminalView {
    background-color: #111827;
    color: #e5e7eb;
    border: none;
    padding: 6px 8px;
    selection-background-color: #3b5bfd;
}
QPlainTextEdit#LightList {
    background-color: #f5f6f8;
    color: #1f2937;
    border: none;
    border-radius: 12px;
    padding: 8px;
}
QPlainTextEdit#LightListGreen {
    background-color: #eefbf3;
    color: #166534;
    border: none;
    border-radius: 12px;
    padding: 8px;
}
QScrollArea {
    border: none;
    background: transparent;
}
"""


class WorkerThread(QThread):
    """Background worker streaming CLI logs and progress to the UI & last_run.log."""

    log_signal = Signal(str)
    progress_signal = Signal(int, str)
    finished_signal = Signal(bool, str, object)

    def __init__(
        self,
        job_name: str,
        dry_run: bool,
        fn: Callable[[Callable[[str], None], Callable[[int, str], None]], Any],
        run_logger: SingleFileRunLogger,
        *,
        tab_name: str = "",
        feature_name: str = "",
        append_log: bool = True,
    ):
        super().__init__()
        self.job_name = job_name
        self.dry_run = dry_run
        self.fn = fn
        self.run_logger = run_logger
        self.tab_name = tab_name
        self.feature_name = feature_name
        self.append_log = append_log

    def run(self) -> None:
        self.run_logger.start_run(
            self.job_name,
            dry_run=self.dry_run,
            tab_name=self.tab_name,
            feature_name=self.feature_name,
            append=self.append_log,
        )

        def _emit_log(msg: str) -> None:
            formatted = self.run_logger.write(msg)
            self.log_signal.emit(formatted)

        def _emit_progress(pct: int, stage: str) -> None:
            self.progress_signal.emit(pct, stage)

        ctx_parts = []
        if self.tab_name:
            ctx_parts.append(f"탭: {self.tab_name}")
        if self.feature_name:
            ctx_parts.append(f"기능: {self.feature_name}")
        if ctx_parts:
            _emit_log(f"── [{' | '.join(ctx_parts)}] ──")

        try:
            res = self.fn(_emit_log, _emit_progress)
            self.run_logger.finish(True, json.dumps(res, ensure_ascii=False, default=str))
            self.finished_signal.emit(True, self.job_name, res)
        except Exception as exc:
            err_line = self.run_logger.write(f"[ERROR] {exc}")
            self.log_signal.emit(err_line)
            self.run_logger.finish(False, str(exc))
            self.finished_signal.emit(False, self.job_name, exc)


class ProbeThread(QThread):
    """Non-blocking device & EDL probe worker."""

    probed = Signal(object, object)

    def __init__(self, cfg: ToolConfig):
        super().__init__()
        self.cfg = cfg

    def run(self) -> None:
        snap = AdbFastbootClient(self.cfg).probe_device()
        edl = detect_edl_devices()
        self.probed.emit(snap, edl)


def _render_gear_pixmap(color_hex: str, size: int = 18) -> QPixmap:
    """Render an antialiased crisp minimal gear icon at 2x DPR (cross-platform, no QtSvg)."""
    dpr = 2
    px = size * dpr
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(dpr, dpr)
    cx = cy = size / 2.0
    pen = QPen(QColor(color_hex), 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    teeth = 8
    r_outer = size * 0.41
    r_inner = size * 0.295
    path = QPainterPath()
    pts: list[QPointF] = []
    step = (2.0 * math.pi) / teeth
    for i in range(teeth):
        a0 = i * step - step * 0.20
        a1 = i * step + step * 0.20
        a2 = i * step + step * 0.34
        a3 = (i + 1) * step - step * 0.34
        pts.append(QPointF(cx + r_outer * math.cos(a0), cy + r_outer * math.sin(a0)))
        pts.append(QPointF(cx + r_outer * math.cos(a1), cy + r_outer * math.sin(a1)))
        pts.append(QPointF(cx + r_inner * math.cos(a2), cy + r_inner * math.sin(a2)))
        pts.append(QPointF(cx + r_inner * math.cos(a3), cy + r_inner * math.sin(a3)))
    path.moveTo(pts[0])
    for pt in pts[1:]:
        path.lineTo(pt)
    path.closeSubpath()
    p.drawPath(path)

    r_hole = size * 0.145
    p.drawEllipse(QPointF(cx, cy), r_hole, r_hole)
    p.end()

    pix = QPixmap.fromImage(img)
    pix.setDevicePixelRatio(float(dpr))
    return pix


def _make_settings_icon() -> QIcon:
    icon = QIcon()
    icon.addPixmap(_render_gear_pixmap("#374151"), QIcon.Normal, QIcon.Off)
    icon.addPixmap(_render_gear_pixmap("#111827"), QIcon.Active, QIcon.Off)
    icon.addPixmap(_render_gear_pixmap("#ffffff"), QIcon.Normal, QIcon.On)
    icon.addPixmap(_render_gear_pixmap("#ffffff"), QIcon.Active, QIcon.On)
    return icon


def _make_card(
    title: str,
    *,
    right_widget: QWidget | None = None,
    desc: str = "",
    compact: bool = False,
) -> tuple[QFrame, QVBoxLayout]:
    """Create a borderless white card with unified top-left title position & typography."""
    card = QFrame()
    card.setObjectName("Card")
    card.setAttribute(Qt.WA_StyledBackground, True)
    lay = QVBoxLayout(card)
    if compact:
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)
    else:
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

    hdr = QHBoxLayout()
    hdr.setSpacing(8)
    lbl_title = QLabel(title)
    lbl_title.setObjectName("CardTitle")
    lbl_title.setFixedHeight(26)
    lbl_title.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
    hdr.addWidget(lbl_title)
    hdr.addStretch(1)
    if right_widget is not None:
        hdr.addWidget(right_widget, alignment=Qt.AlignVCenter)
    lay.addLayout(hdr)

    if desc:
        lbl_desc = QLabel(desc)
        lbl_desc.setObjectName("Muted")
        lbl_desc.setWordWrap(True)
        lay.addWidget(lbl_desc)

    return card, lay


def _make_step_badge(text: str, *, blue: bool = False) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("StepBadgeBlue" if blue else "StepBadge")
    lbl.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return lbl


def _ensure_checkmark_png() -> str:
    """Render a crisp 16x16 white checkmark PNG for QCheckBox::indicator:checked (no QtSvg needed)."""
    out = Path(tempfile.gettempdir()) / "bootloadermod_checkmark_16.png"
    if not out.is_file():
        img = QImage(16, 16, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor("#ffffff"), 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath()
        path.moveTo(QPointF(3.5, 8.2))
        path.lineTo(QPointF(6.6, 11.4))
        path.lineTo(QPointF(12.6, 4.6))
        painter.drawPath(path)
        painter.end()
        img.save(str(out), "PNG")
    return out.as_posix()


class NextStepRebootDialog(QDialog):
    """Modal guidance dialog offering a one-click reboot to normal Android (ADB)
    after EDL steps or upon EDL communication timeout. Clicking the reboot button
    closes the dialog immediately and triggers reboot execution in the caller.
    """

    def __init__(
        self,
        *,
        window_title: str,
        heading: str,
        body_text: str,
        banner_text: str,
        banner_kind: str = "BannerWarn",
        reboot_btn_text: str = "지금 Android로 재부팅",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(window_title)
        self.setModal(True)
        self.setMinimumSize(580, 300)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)

        lbl_title = QLabel(heading)
        lbl_title.setObjectName("CardTitle")
        lbl_title.setWordWrap(True)
        lay.addWidget(lbl_title)

        box = QFrame()
        box.setObjectName("SubCard")
        box.setAttribute(Qt.WA_StyledBackground, True)
        bv = QVBoxLayout(box)
        bv.setContentsMargins(14, 12, 14, 12)
        lbl_body = QLabel(body_text)
        lbl_body.setObjectName("BodyText")
        lbl_body.setWordWrap(True)
        lbl_body.setMinimumHeight(88)
        bv.addWidget(lbl_body)
        lay.addWidget(box, 1)

        lbl_banner = QLabel(banner_text)
        lbl_banner.setObjectName(banner_kind)
        lbl_banner.setWordWrap(True)
        lay.addWidget(lbl_banner)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_later = QPushButton("나중에 직접 재부팅")
        self.btn_later.setObjectName("BtnSoft")
        self.btn_later.clicked.connect(self.reject)

        self.btn_reboot = QPushButton(reboot_btn_text)
        self.btn_reboot.setObjectName("BtnBlue")
        self.btn_reboot.clicked.connect(self.accept)

        btn_row.addWidget(self.btn_later)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_reboot)
        lay.addLayout(btn_row)


class PostLockGuideDialog(QDialog):
    """Modal post-Lock dialog that stays open until ADB (TB371FC) or EDL 9008 reconnects,
    ensuring the user does not forget Step 3 (original LUN 0 GPT restore).
    Includes a confirmed emergency force-close button so users can never get trapped.
    """

    def __init__(self, cfg: ToolConfig, parent: QWidget | None = None, *, auto_poll: bool = True):
        super().__init__(parent)
        self.cfg = cfg
        self._unlocked_to_close = bool(cfg.dry_run)
        self._probe: ProbeThread | None = None

        self.setWindowTitle("부트로더 Lock 완료 — 3단계(원본 GPT 원복) 필수 안내")
        self.setModal(True)
        self.setMinimumSize(600, 340)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)

        lbl_title = QLabel("잠금 완료 후 반드시 3단계(원본 LUN 0 GPT 복원)를 실행하세요")
        lbl_title.setObjectName("CardTitle")
        lbl_title.setWordWrap(True)
        lay.addWidget(lbl_title)

        guide_box = QFrame()
        guide_box.setObjectName("SubCard")
        guide_box.setAttribute(Qt.WA_StyledBackground, True)
        gv = QVBoxLayout(guide_box)
        gv.setContentsMargins(14, 12, 14, 12)
        gv.setSpacing(6)
        lbl_steps = QLabel(
            "1. 태블릿 화면에서 볼륨 키로 'LOCK THE BOOTLOADER'를 선택하고 전원 키로 승인하세요.\n"
            "2. 공장 초기화 후 언락 경고 없이 순정 ZUI로 정상 부팅되는지 확인하세요.\n"
            "3. 부팅 후 USB 디버깅(ADB)을 연결하면 자동 감지되어 이 안내 창이 닫힙니다.\n"
            "   (ADB 연결이 어렵다면 전원 종료 후 볼륨 상(+) 3~5초 유지 + USB로 EDL 9008 진입도 가능)\n"
            "4. 창이 닫히면 바로 '3단계: 원본 LUN 0 GPT 복원 (ADB → EDL)'을 눌러 rawdump를 원복하세요."
        )
        lbl_steps.setObjectName("BodyText")
        lbl_steps.setWordWrap(True)
        lbl_steps.setMinimumHeight(112)
        gv.addWidget(lbl_steps)
        lay.addWidget(guide_box, 1)

        self.lbl_state = QLabel(
            "✓ Dry-Run 모드입니다. 확인을 눌러 3단계로 이동하세요."
            if cfg.dry_run
            else "기기 연결 대기 중... (순정 부팅 후 ADB 연결 또는 EDL 9008 진입 시 자동으로 닫힙니다)"
        )
        self.lbl_state.setObjectName("BannerSuccess" if cfg.dry_run else "BannerWarn")
        self.lbl_state.setWordWrap(True)
        lay.addWidget(self.lbl_state)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_force_close = QPushButton("강제 닫기 (예외 시)")
        self.btn_force_close.setObjectName("BtnSoft")
        self.btn_force_close.clicked.connect(self._on_force_close)

        self.btn_proceed = QPushButton("확인 — 3단계 진행하기" if cfg.dry_run else "ADB / EDL 연결 대기 중...")
        self.btn_proceed.setObjectName("BtnBlue")
        self.btn_proceed.setEnabled(self._unlocked_to_close)
        self.btn_proceed.clicked.connect(self._accept_and_close)

        btn_row.addWidget(self.btn_force_close)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_proceed)
        lay.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._poll_once)
        if auto_poll and not cfg.dry_run:
            self._timer.start()
            QTimer.singleShot(600, self._poll_once)

    def _poll_once(self) -> None:
        if self._unlocked_to_close:
            return
        if self._probe and self._probe.isRunning():
            return
        self._probe = ProbeThread(self.cfg)
        self._probe.probed.connect(self._on_probed)
        self._probe.start()

    def _on_probed(self, snap: DeviceSnapshot, _edl_devs: list[dict]) -> None:
        if self._unlocked_to_close:
            return
        if snap.mode == "adb" and snap.is_tb371fc:
            self._mark_connected(f"✓ TB371FC ADB 연결 감지됨 ({snap.serial}) — 창을 닫고 3단계로 이동합니다.")
        elif snap.mode == "edl":
            self._mark_connected("✓ EDL 9008 연결 감지됨 — 창을 닫고 3단계(원본 LUN 0 GPT 복원)로 이동합니다.")
        elif snap.mode == "adb_unready":
            self.lbl_state.setText(
                f"USB 연결 감지됨 ({snap.adb_state}) — 태블릿 화면에서 'USB 디버깅 허용'을 승인해 주세요."
            )
        elif snap.mode == "fastboot":
            self.lbl_state.setText(
                "현재 Fastboot 상태입니다 — 태블릿 화면에서 'LOCK THE BOOTLOADER' 승인 후 재부팅을 기다려 주세요."
            )

    def _mark_connected(self, msg: str) -> None:
        self._unlocked_to_close = True
        self._timer.stop()
        self.lbl_state.setObjectName("BannerSuccess")
        self.lbl_state.style().unpolish(self.lbl_state)
        self.lbl_state.style().polish(self.lbl_state)
        self.lbl_state.setText(msg)
        self.btn_proceed.setText("확인 — 3단계 진행하기")
        self.btn_proceed.setEnabled(True)
        QTimer.singleShot(700, self._accept_and_close)

    def _on_force_close(self) -> None:
        if self._unlocked_to_close:
            self._accept_and_close()
            return
        ans = QMessageBox.question(
            self,
            "안내 창 강제 닫기 확인",
            "아직 태블릿(ADB 또는 EDL 9008)이 감지되지 않았습니다.\n"
            "케이블 문제 등 예외 상황으로 이 창을 강제로 닫으시겠습니까?\n\n"
            "창을 닫은 뒤에도 반드시 'Lock 실행' 탭의 3단계(원본 LUN 0 GPT 복원)를 진행해 주세요.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self._unlocked_to_close = True
            self._accept_and_close()

    def _accept_and_close(self) -> None:
        self._timer.stop()
        if self._probe and self._probe.isRunning():
            self._probe.wait(1500)
        self.accept()

    def reject(self) -> None:
        if not self._unlocked_to_close:
            return
        self._timer.stop()
        super().reject()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if not self._unlocked_to_close:
            event.ignore()
            return
        self._timer.stop()
        if self._probe and self._probe.isRunning():
            self._probe.wait(1500)
        super().closeEvent(event)


class MainWindow(QMainWindow):
    PAGE_TITLES = ["개요", "Unlock", "Lock 준비", "Lock 실행", "설정"]

    def __init__(self, cfg: ToolConfig, *, auto_probe: bool = True):
        super().__init__()
        self.cfg = cfg
        self.run_logger = SingleFileRunLogger()
        self.last_device: DeviceSnapshot = DeviceSnapshot()
        self.last_edl_devices: list[dict] = []
        self.required_files: list[dict] = []
        self.sessions: list[dict] = []
        self._worker: WorkerThread | None = None
        self._probe_worker: ProbeThread | None = None
        self._job_busy: bool = False
        self._gpt_restore_pending: bool = False
        self._general_action_buttons: list[QPushButton] = []
        self._unlock_tab_buttons: list[QPushButton] = []
        self._lock_tab_buttons: list[QPushButton] = []
        self._stock_restore_buttons: list[QPushButton] = []

        self.setWindowTitle(f"{__app_name__} v{__version__} — Lenovo TB371FC")
        self.setStyleSheet(LIGHT_STYLESHEET.replace("__CHECKMARK_URL__", _ensure_checkmark_png()))

        self._build_ui()
        self._refresh_local_state()

        # Lock ONE uniform stack height across ALL 5 tabs so 터미널 로그 stays
        # at the exact same position & size on every tab, and vertical window
        # resize ALWAYS expands ONLY terminal_panel.
        # Add generous vertical breathing room (+48px) above minimumSizeHint so
        # Windows Malgun Gothic wrapped labels & HiDPI never clip or overlap.
        self.layout().activate()
        stack_h = max(self.stack.widget(i).minimumSizeHint().height() for i in range(4)) + 48
        self.stack.setFixedHeight(stack_h)

        min_w, min_h = self._compute_minimum_window_size()
        self.setMinimumSize(min_w, min_h)
        self.resize(max(1260, min_w), max(min_h + 70, 920))

        if auto_probe:
            self.start_probe()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._gpt_restore_pending and self.stack.currentIndex() == 3:
            ans = QMessageBox.warning(
                self,
                "원본 GPT 원복(3단계) 미완료",
                "아직 'Lock 실행' 탭의 3단계(원본 LUN 0 GPT 복원)가 완료되지 않았습니다!\n\n"
                "임시 proinfo GPT가 태블릿에 남아 있으면 다음 작업 시 혼동이 생길 수 있습니다.\n"
                "부트로더 잠금 후 반드시 3단계를 실행해 원본 rawdump GPT를 복원해 주세요.\n\n"
                "그래도 앱을 종료할까요?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                event.ignore()
                return
        if self._probe_worker and self._probe_worker.isRunning():
            self._probe_worker.wait(2000)
        self.run_logger.archive_and_clear()
        stop_bundled_adb_server(self.cfg)
        super().closeEvent(event)

    def _compute_minimum_window_size(self) -> tuple[int, int]:
        self.layout().activate()
        hint = self.minimumSizeHint()
        return max(1220, hint.width()), max(800, hint.height())

    # ------------------------------------------------------------------
    # UI Construction (Direct on Window Canvas, Borderless Light Mode)
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        canvas = QWidget()
        canvas.setObjectName("CentralCanvas")
        self.setCentralWidget(canvas)
        root = QVBoxLayout(canvas)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Full-width Top Navigation Bar (No BT icon)
        root.addWidget(self._build_top_nav())

        # 2. Main Body directly on window canvas
        body = QWidget()
        body.setObjectName("TransparentPane")
        body_v = QVBoxLayout(body)
        body_v.setContentsMargins(24, 18, 24, 16)
        body_v.setSpacing(14)

        # Hero row: Page title matching active tab + unified Refresh button
        hero_h = QHBoxLayout()
        self.lbl_hero = QLabel(self.PAGE_TITLES[0])
        self.lbl_hero.setObjectName("HeroTitle")
        hero_h.addWidget(self.lbl_hero)
        hero_h.addStretch(1)

        self.btn_probe = QPushButton("기기 · 파일 새로고침")
        self.btn_probe.setObjectName("BtnBlack")
        self.btn_probe.clicked.connect(self.start_probe)
        hero_h.addWidget(self.btn_probe)
        body_v.addLayout(hero_h)

        self.lbl_device_warn = QLabel("")
        self.lbl_device_warn.setObjectName("BannerDanger")
        self.lbl_device_warn.setWordWrap(True)
        self.lbl_device_warn.setVisible(False)
        body_v.addWidget(self.lbl_device_warn)

        # Page Stack (stretch=0 -> uniform compact height across all 5 tabs)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_overview_page())
        self.stack.addWidget(self._build_unlock_page())
        self.stack.addWidget(self._build_lock_prep_page())
        self.stack.addWidget(self._build_lock_exec_page())
        self.stack.addWidget(self._build_settings_page())
        body_v.addWidget(self.stack, 0)

        # Permanently open Terminal Log Panel (stretch=1 -> expands when window height increases)
        self.terminal_panel = self._build_terminal_panel()
        body_v.addWidget(self.terminal_panel, 1)

        root.addWidget(body, 1)

        # 3. Full-width Bottom Status Bar
        root.addWidget(self._build_status_bar())

    def _build_top_nav(self) -> QFrame:
        nav = QFrame()
        nav.setObjectName("TopNav")
        nav.setAttribute(Qt.WA_StyledBackground, True)
        h = QHBoxLayout(nav)
        h.setContentsMargins(24, 12, 24, 12)
        h.setSpacing(12)

        # Left brand wrapper (fixed balancing width so center 4 tabs stay truly dead-center)
        left_wrap = QWidget()
        left_wrap.setObjectName("TransparentPane")
        left_wrap.setFixedWidth(210)
        bv = QVBoxLayout(left_wrap)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(1)
        bt = QLabel(__app_name__)
        bt.setObjectName("BrandTitle")
        sub_txt = f"Lenovo TB371FC · v{__version__}" + (" · DRY-RUN" if self.cfg.dry_run else "")
        bs = QLabel(sub_txt)
        bs.setObjectName("BrandSub")
        bv.addWidget(bt)
        bv.addWidget(bs)
        h.addWidget(left_wrap)

        h.addStretch(1)

        # Center 4 main pill tabs: 개요, Unlock, Lock 준비, Lock 실행
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: list[QPushButton] = []
        pill_row = QHBoxLayout()
        pill_row.setSpacing(8)
        for idx, name in enumerate(self.PAGE_TITLES[:4]):
            btn = QPushButton(name)
            btn.setObjectName("NavPill")
            btn.setCheckable(True)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked=False, i=idx: self.switch_page(i))
            self.nav_group.addButton(btn, idx)
            self.nav_buttons.append(btn)
            pill_row.addWidget(btn)
        h.addLayout(pill_row)

        h.addStretch(1)

        # Right wrapper (matching fixed width) with circular Settings gear button at far right
        right_wrap = QWidget()
        right_wrap.setObjectName("TransparentPane")
        right_wrap.setFixedWidth(210)
        rh = QHBoxLayout(right_wrap)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(0)
        rh.addStretch(1)

        self.btn_settings = QPushButton("")
        self.btn_settings.setObjectName("NavIconBtn")
        self.btn_settings.setCheckable(True)
        self.btn_settings.setIcon(_make_settings_icon())
        self.btn_settings.setIconSize(QSize(18, 18))
        self.btn_settings.setToolTip("설정")
        self.btn_settings.setAccessibleName("설정")
        self.btn_settings.clicked.connect(lambda _checked=False: self.switch_page(4))
        self.nav_group.addButton(self.btn_settings, 4)
        self.nav_buttons.append(self.btn_settings)
        rh.addWidget(self.btn_settings)
        h.addWidget(right_wrap)
        return nav

    def _path_picker_row(
        self,
        placeholder: str,
        *,
        is_dir: bool = False,
        file_filter: str = "All Files (*)",
    ) -> tuple[QHBoxLayout, QLineEdit]:
        row = QHBoxLayout()
        row.setSpacing(8)
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        btn = QPushButton("찾아보기")
        btn.setObjectName("BtnSoft")
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        def _browse() -> None:
            start = edit.text().strip() or str(get_app_root())
            if is_dir:
                chosen = QFileDialog.getExistingDirectory(self, "폴더 선택", start)
            else:
                chosen, _ = QFileDialog.getOpenFileName(self, "파일 선택", start, file_filter)
            if chosen:
                edit.setText(chosen)

        btn.clicked.connect(_browse)
        row.addWidget(edit, 1)
        row.addWidget(btn)
        return row, edit

    # ------------------------------------------------------------------
    # Page 0: 개요 (Col 0 = Readiness + Device Status stacked to match Col 1 & Col 2)
    # ------------------------------------------------------------------
    def _build_overview_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TransparentPane")
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(14)

        # Col 0: Vertical stack of [필수 파일 준비 현황] + 14px + [연결된 기기 상태]
        col0_wrap = QWidget()
        col0_wrap.setObjectName("TransparentPane")
        col0_v = QVBoxLayout(col0_wrap)
        col0_v.setContentsMargins(0, 0, 0, 0)
        col0_v.setSpacing(14)

        btn_go_cfg = QPushButton("경로 설정 ›")
        btn_go_cfg.setObjectName("BtnSmall")
        btn_go_cfg.clicked.connect(lambda: self.switch_page(4))
        self.card_ready, v_ready = _make_card("필수 파일 준비 현황", right_widget=btn_go_cfg, compact=True)
        self.card_ready.setMinimumWidth(330)

        self.inner_ready = QFrame()
        self.inner_ready.setObjectName("SubCard")
        self.inner_ready.setAttribute(Qt.WA_StyledBackground, True)
        ir_v = QVBoxLayout(self.inner_ready)
        ir_v.setContentsMargins(12, 10, 12, 10)
        ir_v.setSpacing(2)
        self.lbl_ov_ready_count = QLabel("0 / 0 준비됨")
        self.lbl_ov_ready_count.setObjectName("BigMetric")
        self.lbl_ov_ready_count.setMinimumHeight(30)
        self.lbl_ov_ready_sub = QLabel("필수 파일 확인 중")
        self.lbl_ov_ready_sub.setObjectName("Muted")
        self.lbl_ov_ready_sub.setWordWrap(True)
        ir_v.addWidget(self.lbl_ov_ready_count)
        ir_v.addWidget(self.lbl_ov_ready_sub)
        v_ready.addWidget(self.inner_ready)

        lbl_miss_hdr = QLabel("미준비 파일")
        lbl_miss_hdr.setObjectName("Muted")
        v_ready.addWidget(lbl_miss_hdr)

        self.txt_ov_missing = QPlainTextEdit()
        self.txt_ov_missing.setObjectName("LightList")
        self.txt_ov_missing.setReadOnly(True)
        self.txt_ov_missing.setMinimumHeight(64)
        self.txt_ov_missing.setFont(QFont("Monospace", 8.5))
        v_ready.addWidget(self.txt_ov_missing, 1)
        col0_v.addWidget(self.card_ready, 1)

        # 연결된 기기 상태 카드 (moved under 필수 파일 준비 현황 inside Col 0)
        self.card_device = QFrame()
        self.card_device.setObjectName("DevCardOff")
        self.card_device.setAttribute(Qt.WA_StyledBackground, True)
        self.card_device.setMinimumHeight(122)
        dv = QVBoxLayout(self.card_device)
        dv.setContentsMargins(18, 14, 18, 14)
        dv.setSpacing(4)

        dh = QHBoxLayout()
        dh.setSpacing(0)
        self.lbl_ov_dev_title = QLabel("연결된 기기 상태")
        self.lbl_ov_dev_title.setObjectName("DevHeroTitle")
        self.lbl_ov_dev_title.setFixedHeight(26)
        self.lbl_ov_dev_title.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self.lbl_ov_edl_port = QLabel("EDL 9008: 감지 안 됨")
        self.lbl_ov_edl_port.setObjectName("DevHeroSub")
        self.lbl_ov_edl_port.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        dh.addWidget(self.lbl_ov_dev_title)
        dh.addSpacing(14)
        dh.addWidget(self.lbl_ov_edl_port, 1)
        dv.addLayout(dh)

        self.lbl_ov_dev_main = QLabel("기기 미연결")
        self.lbl_ov_dev_main.setObjectName("DevHeroMetric")
        dv.addWidget(self.lbl_ov_dev_main)

        self.lbl_ov_dev_detail = QLabel(
            "USB 디버깅(ADB), Fastboot, 또는 EDL 9008 모드로 TB371FC를 연결해 주세요."
        )
        self.lbl_ov_dev_detail.setObjectName("DevHeroSub")
        self.lbl_ov_dev_detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_ov_dev_detail.setWordWrap(True)
        dv.addWidget(self.lbl_ov_dev_detail)
        col0_v.addWidget(self.card_device, 0)

        grid.addWidget(col0_wrap, 0, 0)

        # Col 1: Vertical stack of [파티션 백업 현황] + 14px + [수동 모드 진입 방법]
        col1_wrap = QWidget()
        col1_wrap.setObjectName("TransparentPane")
        col1_v = QVBoxLayout(col1_wrap)
        col1_v.setContentsMargins(0, 0, 0, 0)
        col1_v.setSpacing(14)

        c_bak, v_bak = _make_card("파티션 백업 현황", right_widget=_make_step_badge("backups/"), compact=True)
        c_bak.setMinimumWidth(320)

        inner_bak = QFrame()
        inner_bak.setObjectName("SubCard")
        inner_bak.setAttribute(Qt.WA_StyledBackground, True)
        ib_v = QVBoxLayout(inner_bak)
        ib_v.setContentsMargins(12, 8, 12, 8)
        ib_v.setSpacing(2)
        self.lbl_ov_sessions_count = QLabel("0개 세션")
        self.lbl_ov_sessions_count.setObjectName("BigMetric")
        self.lbl_ov_sessions_count.setMinimumHeight(30)
        self.lbl_ov_sessions_sub = QLabel("LUN 0~5 GPT 및 28개 고유 파티션 백업")
        self.lbl_ov_sessions_sub.setObjectName("Muted")
        self.lbl_ov_sessions_sub.setWordWrap(True)
        ib_v.addWidget(self.lbl_ov_sessions_count)
        ib_v.addWidget(self.lbl_ov_sessions_sub)
        v_bak.addWidget(inner_bak)

        lbl_ses_hdr = QLabel("저장된 백업 세션")
        lbl_ses_hdr.setObjectName("Muted")
        v_bak.addWidget(lbl_ses_hdr)

        self.txt_ov_sessions = QPlainTextEdit()
        self.txt_ov_sessions.setObjectName("LightList")
        self.txt_ov_sessions.setReadOnly(True)
        self.txt_ov_sessions.setMinimumHeight(44)
        self.txt_ov_sessions.setMaximumHeight(68)
        self.txt_ov_sessions.setFont(QFont("Monospace", 8.5))
        v_bak.addWidget(self.txt_ov_sessions, 1)
        col1_v.addWidget(c_bak, 0)

        c_modes, v_modes = _make_card(
            "수동 모드 진입 방법",
            right_widget=_make_step_badge("TB371FC"),
            compact=True,
        )
        c_modes.setMinimumHeight(148)
        lbl_modes = QLabel(
            "<div style='line-height: 145%; color: #374151; font-size: 12.5px;'>"
            "• <b>EDL 9008</b>: 전원 종료 → <b>볼륨 상(+) 3~5초 유지</b> + USB 연결<br>"
            "• <b>Fastboot</b>: 전원 종료 → <b>볼륨 하(-) 유지</b> + USB 연결<br>"
            "• <b>강제 재부팅</b>: <b>전원 + 볼륨 하(-) 8~10초</b> 길게 누름"
            "</div>"
        )
        lbl_modes.setTextFormat(Qt.RichText)
        lbl_modes.setWordWrap(True)
        lbl_modes.setStyleSheet("background: transparent;")
        v_modes.addWidget(lbl_modes)
        v_modes.addStretch(1)
        col1_v.addWidget(c_modes, 1)

        grid.addWidget(col1_wrap, 0, 1)

        # Col 2: 작업 시작하기 (warning + launch actions + log path)
        c_quick, v_quick = _make_card("작업 시작하기", compact=True)
        c_quick.setMinimumWidth(420)

        lbl_warn = QLabel(
            "주의: Unlock 및 Lock 실행 시 태블릿 내부 데이터가 공장 초기화됩니다. "
            "진행 전 중요 데이터를 반드시 백업해 주세요."
        )
        lbl_warn.setObjectName("BannerWarn")
        lbl_warn.setWordWrap(True)
        v_quick.addWidget(lbl_warn)

        btn_go_unlock = QPushButton("Unlock 진행하기 (백업 + 언락)  →")
        btn_go_unlock.setObjectName("BtnBlack")
        btn_go_unlock.clicked.connect(lambda: self.switch_page(1))
        btn_go_lock = QPushButton("Lock 준비하기 (백업 · 순정 복구)  →")
        btn_go_lock.setObjectName("BtnBlue")
        btn_go_lock.clicked.connect(lambda: self.switch_page(2))
        v_quick.addWidget(btn_go_unlock)
        v_quick.addWidget(btn_go_lock)

        q_tools = QHBoxLayout()
        q_tools.setSpacing(6)
        btn_q_edl = QPushButton("ADB → EDL")
        btn_q_edl.setObjectName("BtnSoft")
        btn_q_edl.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        btn_q_edl.clicked.connect(lambda: self._run_simple_adb("reboot_edl", "edl", "ADB → EDL"))
        btn_q_fb = QPushButton("ADB → Fastboot(Bootloader)")
        btn_q_fb.setObjectName("BtnSoft")
        btn_q_fb.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        btn_q_fb.clicked.connect(
            lambda: self._run_simple_adb("reboot_bootloader", "bootloader", "ADB → Fastboot(Bootloader)")
        )
        btn_q_ver = QPushButton("상태 검증")
        btn_q_ver.setObjectName("BtnSoft")
        btn_q_ver.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        btn_q_ver.clicked.connect(lambda: self._on_verify("상태 검증"))
        self._general_action_buttons.extend([btn_q_edl, btn_q_fb, btn_q_ver])
        q_tools.addWidget(btn_q_edl)
        q_tools.addWidget(btn_q_fb)
        q_tools.addWidget(btn_q_ver)
        v_quick.addLayout(q_tools)

        log_box = QFrame()
        log_box.setObjectName("SubCard")
        log_box.setAttribute(Qt.WA_StyledBackground, True)
        lb_v = QVBoxLayout(log_box)
        lb_v.setContentsMargins(12, 10, 12, 10)
        lb_v.setSpacing(2)
        lb_cap = QLabel("CLI 로그 저장 경로 (종료 시 log/ 폴더로 자동 보관 후 초기화)")
        lb_cap.setObjectName("Muted")
        self.lbl_ov_log_path = QLabel(str(get_last_log_path()))
        self.lbl_ov_log_path.setObjectName("LogPathText")
        self.lbl_ov_log_path.setWordWrap(True)
        self.lbl_ov_log_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lb_v.addWidget(lb_cap)
        lb_v.addWidget(self.lbl_ov_log_path)
        v_quick.addWidget(log_box)
        v_quick.addStretch(1)

        grid.addWidget(c_quick, 0, 2)

        grid.setColumnStretch(0, 10)
        grid.setColumnStretch(1, 10)
        grid.setColumnStretch(2, 13)
        return page

    # ------------------------------------------------------------------
    # Page 1: Unlock (No sn.img banner, compact height, buttons gated on required files)
    # ------------------------------------------------------------------
    def _build_unlock_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TransparentPane")
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)

        # Step 1 Card
        c1, v1 = _make_card(
            "연결 기기 확인 & 전체 파티션 백업",
            right_widget=_make_step_badge("1단계", blue=True),
            desc="언락 전 LUN 0~5 GPT, 28개 기기 고유 파티션(persist/devinfo/modemst 등), abl, sn.img 사본을 backups/에 저장합니다.",
            compact=True,
        )
        c1.setMinimumWidth(460)
        v1.addWidget(QLabel("EDL COM 포트 (선택 — Windows 자동 감지 시 비워두세요)"))
        self.ed_unlock_port = QLineEdit()
        self.ed_unlock_port.setPlaceholderText("예: COM9 (비우면 자동 감지)")
        v1.addWidget(self.ed_unlock_port)

        v1.addWidget(QLabel("활성 슬롯 (선택)"))
        self.cmb_unlock_slot = QComboBox()
        self.cmb_unlock_slot.addItem("자동 감지", "")
        self.cmb_unlock_slot.addItem("Slot B (_b)", "b")
        self.cmb_unlock_slot.addItem("Slot A (_a)", "a")
        v1.addWidget(self.cmb_unlock_slot)
        v1.addStretch(1)

        a1 = QHBoxLayout()
        a1.setSpacing(8)
        self.btn_unlock_backup = QPushButton("1. 기기 확인 && 전체 백업 (ADB → EDL)")
        self.btn_unlock_backup.setObjectName("BtnBlue")
        self.btn_unlock_backup.clicked.connect(self._on_unlock_backup)
        self.btn_unlock_edl = QPushButton("2. Android 재부팅")
        self.btn_unlock_edl.setObjectName("BtnSoft")
        self.btn_unlock_edl.clicked.connect(lambda: self._on_reboot_to_system("2. Android 재부팅"))
        self._unlock_tab_buttons.extend([self.btn_unlock_backup, self.btn_unlock_edl])
        a1.addWidget(self.btn_unlock_backup)
        a1.addWidget(self.btn_unlock_edl)
        a1.addStretch(1)
        v1.addLayout(a1)
        row.addWidget(c1, 1)

        # Step 2 Card
        c2, v2 = _make_card(
            "부트로더 Unlock 실행 (sn.img 필수)",
            right_widget=_make_step_badge("2단계"),
            desc="개발자 옵션에서 'OEM 잠금 해제'를 켠 뒤 Fastboot 모드에서 본인 기기용 sn.img로 언락합니다. 실행 시 내부 데이터가 초기화됩니다.",
            compact=True,
        )
        c2.setMinimumWidth(460)
        lbl_unlock_note = QLabel(
            "안내: Unlock 승인 후 1회 재부팅되어 리커버리 화면이 나타나면, "
            "볼륨 버튼으로 'Factory data reset'을 선택해 공장 초기화를 진행하세요."
        )
        lbl_unlock_note.setObjectName("BannerDanger")
        lbl_unlock_note.setWordWrap(True)
        v2.addWidget(lbl_unlock_note)
        v2.addWidget(QLabel("완료된 백업 세션 확인"))
        self.cmb_unlock_session = QComboBox()
        v2.addWidget(self.cmb_unlock_session)

        v2.addWidget(QLabel("기기 전용 sn.img 경로 (실행 폴더에 두면 자동 채움)"))
        sn_row, self.ed_unlock_sn = self._path_picker_row(
            "실행 폴더의 sn.img 자동 감지",
            file_filter="Unlock Token (sn.img *.img);;All Files (*)",
        )
        self.ed_unlock_sn.textChanged.connect(lambda _t: self._update_action_button_states())
        v2.addLayout(sn_row)

        self.chk_unlock_confirm = QCheckBox(
            "1단계 파티션 백업을 완료했고, 언락 시 내부 데이터가 공장 초기화됨을 확인했습니다."
        )
        v2.addWidget(self.chk_unlock_confirm)
        v2.addStretch(1)

        a2 = QHBoxLayout()
        a2.setSpacing(8)
        self.btn_unlock_fb = QPushButton("1. ADB → Fastboot(Bootloader)")
        self.btn_unlock_fb.setObjectName("BtnSoft")
        self.btn_unlock_fb.clicked.connect(
            lambda: self._run_simple_adb("reboot_bootloader", "bootloader", "1. ADB → Fastboot(Bootloader)")
        )
        self.btn_unlock_execute = QPushButton("2. 부트로더 Unlock 실행")
        self.btn_unlock_execute.setObjectName("BtnDanger")
        self.btn_unlock_execute.clicked.connect(self._on_unlock_execute)
        self._unlock_tab_buttons.extend([self.btn_unlock_fb, self.btn_unlock_execute])
        a2.addWidget(self.btn_unlock_fb)
        a2.addWidget(self.btn_unlock_execute)
        a2.addStretch(1)
        v2.addLayout(a2)
        row.addWidget(c2, 1)

        return page

    # ------------------------------------------------------------------
    # Page 2: Lock 준비 (Backup Session Selection + Stock ZUI Check & QFIL Restore)
    # ------------------------------------------------------------------
    def _build_lock_prep_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TransparentPane")
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)

        # Left Card: Backup session selection
        c_ses, v_ses = _make_card(
            "사용할 백업 세션 선택",
            right_widget=_make_step_badge("1. 백업 확인", blue=True),
            desc="Lock 실행 시 원본 LUN 0 GPT(rawdump)를 복원할 백업 세션을 선택합니다. 유효한 백업이 있어야 Lock 실행 탭이 활성화됩니다.",
            compact=True,
        )
        c_ses.setMinimumWidth(460)
        v_ses.addWidget(QLabel("백업 세션 (backups/ 기준)"))
        self.cmb_relock_session = QComboBox()
        self.cmb_relock_session.currentIndexChanged.connect(lambda _i: self._on_lock_session_changed())
        v_ses.addWidget(self.cmb_relock_session)

        ses_info_box = QFrame()
        ses_info_box.setObjectName("SubCard")
        ses_info_box.setAttribute(Qt.WA_StyledBackground, True)
        si_v = QVBoxLayout(ses_info_box)
        si_v.setContentsMargins(12, 10, 12, 10)
        self.lbl_lock_session_info = QLabel("유효한 백업 세션이 없습니다.")
        self.lbl_lock_session_info.setObjectName("BodyText")
        self.lbl_lock_session_info.setWordWrap(True)
        si_v.addWidget(self.lbl_lock_session_info)
        v_ses.addWidget(ses_info_box)

        v_ses.addWidget(QLabel("EDL COM 포트 (선택 — Windows 자동 감지 시 비워두세요)"))
        self.ed_relock_port = QLineEdit()
        self.ed_relock_port.setPlaceholderText("예: COM9 (비우면 자동 감지)")
        v_ses.addWidget(self.ed_relock_port)
        v_ses.addStretch(1)
        row.addWidget(c_ses, 1)

        # Right Card: Stock ZUI check & EDL QFIL stock restore
        c_stk, v_stk = _make_card(
            "순정 ZUI 상태 점검 및 복구",
            right_widget=_make_step_badge("2. 순정 확인"),
            desc="Lock 전 반드시 100% 순정 서명 ZUI(veritymode=enforcing)로 1회 정상 부팅된 상태여야 합니다. 커스텀 롬·루팅 상태라면 먼저 순정 펌웨어를 복구하세요.",
            compact=True,
        )
        c_stk.setMinimumWidth(460)

        self.lbl_stock_status = QLabel("순정 상태 미점검 — 순정 ZUI로 부팅 후 ADB 연결 상태에서 점검하세요.")
        self.lbl_stock_status.setObjectName("BannerWarn")
        self.lbl_stock_status.setWordWrap(True)
        v_stk.addWidget(self.lbl_stock_status)

        v_stk.addWidget(QLabel("순정 ZUI QFIL 펌웨어 폴더 (압축 해제 폴더 또는 image 폴더 — persist 자동 보존)"))
        fw_row, self.ed_stock_fw_dir = self._path_picker_row(
            "순정 ZUI QFIL 펌웨어 폴더 선택 (예: TB371FC_ZUI_16.0.474)",
            is_dir=True,
        )
        v_stk.addLayout(fw_row)

        edl_guide_box = QFrame()
        edl_guide_box.setObjectName("SubCard")
        edl_guide_box.setAttribute(Qt.WA_StyledBackground, True)
        eg_v = QVBoxLayout(edl_guide_box)
        eg_v.setContentsMargins(12, 8, 12, 8)
        lbl_edl_guide = QLabel(
            "ADB 접근 불가 시 EDL 9008 수동 진입 방법 (TB371FC)\n"
            "① USB 분리 후 전원 완전 종료 (먹통 시 전원 길게 눌러 강제 종료)\n"
            "② 볼륨 상(+)을 누른 채 USB 연결 후, PC 연결음(3~5초)이 날 때까지 유지 후 떼기"
        )
        lbl_edl_guide.setObjectName("Muted")
        lbl_edl_guide.setWordWrap(True)
        eg_v.addWidget(lbl_edl_guide)
        v_stk.addWidget(edl_guide_box)
        v_stk.addStretch(1)

        a_stk = QHBoxLayout()
        a_stk.setSpacing(8)
        self.btn_check_stock = QPushButton("1. 순정 상태 점검")
        self.btn_check_stock.setObjectName("BtnBlack")
        self.btn_check_stock.clicked.connect(self._on_check_stock)
        self.btn_restore_stock = QPushButton("2. 순정 ZUI 복구 (ADB → EDL)")
        self.btn_restore_stock.setObjectName("BtnBlue")
        self.btn_restore_stock.clicked.connect(self._on_restore_stock)
        btn_next_lock = QPushButton("3. Lock 실행으로 →")
        btn_next_lock.setObjectName("BtnSoft")
        btn_next_lock.clicked.connect(lambda: self.switch_page(3))
        self._general_action_buttons.append(self.btn_check_stock)
        self._stock_restore_buttons.append(self.btn_restore_stock)
        a_stk.addWidget(self.btn_check_stock)
        a_stk.addWidget(self.btn_restore_stock)
        a_stk.addWidget(btn_next_lock)
        a_stk.addStretch(1)
        v_stk.addLayout(a_stk)
        row.addWidget(c_stk, 1)

        return page

    # ------------------------------------------------------------------
    # Page 3: Lock 실행 (Pure 2x2 Bento Step Grid matching 개요/Unlock height)
    # ------------------------------------------------------------------
    def _build_lock_exec_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TransparentPane")
        steps_grid = QGridLayout(page)
        steps_grid.setContentsMargins(0, 0, 0, 0)
        steps_grid.setSpacing(14)

        c1, v1 = _make_card(
            "실기기 ABL 검증 & 임시 proinfo GPT 적용",
            right_widget=_make_step_badge("1단계", blue=True),
            desc="ADB 연결 상태에서 실행하면 자동으로 EDL 9008로 진입해 실기기 abl을 검증하고 임시 proinfo GPT를 기록합니다. (수동 EDL 가능)",
            compact=True,
        )
        v1.addStretch(1)
        self.btn_lock_prepare = QPushButton("1단계: ABL 검증 + 임시 GPT 적용 (ADB → EDL)")
        self.btn_lock_prepare.setObjectName("BtnBlue")
        self.btn_lock_prepare.clicked.connect(self._on_relock_prepare)
        self._lock_tab_buttons.append(self.btn_lock_prepare)
        h1 = QHBoxLayout()
        h1.addWidget(self.btn_lock_prepare)
        h1.addStretch(1)
        v1.addLayout(h1)
        steps_grid.addWidget(c1, 0, 0)

        c2, v2 = _make_card(
            "부트로더 Lock 실행 (Fastboot)",
            right_widget=_make_step_badge("2단계"),
            desc="EDL에서 전원 + 볼륨 하(-) 8~10초로 재부팅해 Fastboot 진입 후 실행하고 태블릿 화면에서 승인합니다.",
            compact=True,
        )
        self.chk_relock_confirm = QCheckBox(
            "순정 ZUI 상태이며, Lock 시 내부 데이터가 공장 초기화됨을 확인했습니다."
        )
        v2.addWidget(self.chk_relock_confirm)
        v2.addStretch(1)
        h2 = QHBoxLayout()
        h2.setSpacing(8)
        self.btn_lock_fb = QPushButton("1. ADB → Fastboot(Bootloader)")
        self.btn_lock_fb.setObjectName("BtnSoft")
        self.btn_lock_fb.clicked.connect(
            lambda: self._run_simple_adb("reboot_bootloader", "bootloader", "1. ADB → Fastboot(Bootloader)")
        )
        self.btn_lock_execute = QPushButton("2. fastboot flashing lock 실행")
        self.btn_lock_execute.setObjectName("BtnDanger")
        self.btn_lock_execute.clicked.connect(self._on_relock_lock)
        self._lock_tab_buttons.extend([self.btn_lock_fb, self.btn_lock_execute])
        h2.addWidget(self.btn_lock_fb)
        h2.addWidget(self.btn_lock_execute)
        h2.addStretch(1)
        v2.addLayout(h2)
        steps_grid.addWidget(c2, 0, 1)

        self.badge_lock_step3 = _make_step_badge("3단계", blue=True)
        c3, v3 = _make_card(
            "원본 LUN 0 GPT 원복 (EDL 9008)",
            right_widget=self.badge_lock_step3,
            desc="잠금 후 순정 ZUI 부팅 및 ADB 연결 상태에서 실행하면 자동으로 EDL 9008로 진입해 원본 LUN 0 GPT(rawdump)를 복원합니다. (수동 EDL 가능)",
            compact=True,
        )
        v3.addStretch(1)
        self.btn_lock_restore = QPushButton("3단계: 원본 LUN 0 GPT 복원 (ADB → EDL)")
        self.btn_lock_restore.setObjectName("BtnBlue")
        self.btn_lock_restore.clicked.connect(self._on_relock_restore)
        self._lock_tab_buttons.append(self.btn_lock_restore)
        h3 = QHBoxLayout()
        h3.addWidget(self.btn_lock_restore)
        h3.addStretch(1)
        v3.addLayout(h3)
        steps_grid.addWidget(c3, 1, 0)

        c4, v4 = _make_card(
            "최종 잠금 상태 검증",
            right_widget=_make_step_badge("4단계"),
            desc="EDL/Fastboot에서 Android로 재부팅한 뒤 ADB 연결 상태에서 unlocked: no, verifiedbootstate: green 상태를 확인합니다.",
            compact=True,
        )
        v4.addStretch(1)
        h4 = QHBoxLayout()
        h4.setSpacing(8)
        self.btn_lock_fbr = QPushButton("1. Android 재부팅")
        self.btn_lock_fbr.setObjectName("BtnSoft")
        self.btn_lock_fbr.clicked.connect(lambda: self._on_reboot_to_system("1. Android 재부팅"))
        self.btn_lock_verify = QPushButton("2. 최종 잠금 상태 확인")
        self.btn_lock_verify.setObjectName("BtnBlack")
        self.btn_lock_verify.clicked.connect(lambda: self._on_verify("2. 최종 잠금 상태 확인"))
        self._lock_tab_buttons.extend([self.btn_lock_fbr, self.btn_lock_verify])
        h4.addWidget(self.btn_lock_fbr)
        h4.addWidget(self.btn_lock_verify)
        h4.addStretch(1)
        v4.addLayout(h4)
        steps_grid.addWidget(c4, 1, 1)

        for card in (c1, c2, c3, c4):
            card.setMinimumHeight(168)
        return page

    # ------------------------------------------------------------------
    # Page 3: 설정 (ScrollArea allowed; offline ABL card removed)
    # ------------------------------------------------------------------
    def _build_settings_page(self) -> QScrollArea:
        page = QWidget()
        page.setObjectName("TransparentPane")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 6, 4)
        lay.setSpacing(14)

        # Required files status card
        cf, vf = _make_card(
            "실행 폴더 기준 파일 인식 현황",
            right_widget=_make_step_badge("필수 파일", blue=True),
            desc="오픈소스 도구(adb, fastboot, qdl)는 앱에 내장되어 자동 인식됩니다. prog_firehose_ddr.elf와 기기 전용 sn.img만 실행 폴더에 배치하세요.",
        )
        self.txt_required_files = QPlainTextEdit()
        self.txt_required_files.setObjectName("LightList")
        self.txt_required_files.setReadOnly(True)
        self.txt_required_files.setMinimumHeight(130)
        self.txt_required_files.setMaximumHeight(145)
        self.txt_required_files.setFont(QFont("Monospace", 8.5))
        vf.addWidget(self.txt_required_files)
        lay.addWidget(cf)

        # Tool paths & backend settings
        cc, vc = _make_card(
            "도구 경로 및 EDL 백엔드 설정",
            right_widget=_make_step_badge("경로 설정"),
            desc="자동 감지된 경로를 그대로 쓰거나 필요 시 직접 지정할 수 있습니다.",
        )
        grid = QGridLayout()
        grid.setSpacing(8)
        self.cmb_backend = QComboBox()
        self.cmb_backend.addItem("자동 선택 (auto)", "auto")
        self.cmb_backend.addItem("qualcomm/qdl (오픈소스 단일 바이너리)", "qdl")
        self.cmb_backend.addItem("Windows Native (QSaharaServer + fh_loader)", "fh_loader")
        self.cmb_backend.addItem("bkerler/edl (Python EDL)", "bkerler_edl")

        grid.addWidget(QLabel("EDL 백엔드"), 0, 0)
        grid.addWidget(self.cmb_backend, 0, 1)

        self.cfg_edits: dict[str, QLineEdit] = {}
        fields = [
            ("backups_dir", "백업 저장 폴더", True, "All Files (*)"),
            ("loader_path", "Firehose 로더 (prog_firehose_ddr.elf)", False, "ELF (*.elf);;All Files (*)"),
            ("sn_img_path", "기기 전용 언락 토큰 (sn.img — Unlock 필수)", False, "IMG (*.img);;All Files (*)"),
            ("adb_path", "ADB 실행 파일 (adb / adb.exe)", False, "All Files (*)"),
            ("fastboot_path", "Fastboot 실행 파일 (fastboot / fastboot.exe)", False, "All Files (*)"),
            ("qdl_path", "qualcomm/qdl 실행 파일 (기본 내장)", False, "All Files (*)"),
            ("qsahara_path", "QSaharaServer.exe (Windows QFIL, 선택)", False, "EXE (*.exe);;All Files (*)"),
            ("fh_loader_path", "fh_loader.exe (Windows QFIL, 선택)", False, "EXE (*.exe);;All Files (*)"),
            ("edl_python_path", "bkerler/edl Python 경로 (선택 대안)", False, "All Files (*)"),
            ("edl_script_path", "bkerler/edl 스크립트 edl.py (선택 대안)", False, "Python (*.py);;All Files (*)"),
        ]
        for row_idx, (key, label, is_dir, ffilter) in enumerate(fields, start=1):
            grid.addWidget(QLabel(label), row_idx, 0)
            prow, edit = self._path_picker_row("", is_dir=is_dir, file_filter=ffilter)
            grid.addLayout(prow, row_idx, 1)
            self.cfg_edits[key] = edit
        vc.addLayout(grid)

        btn_save = QPushButton("설정 저장")
        btn_save.setObjectName("BtnBlack")
        btn_save.clicked.connect(self._on_save_config)
        hs = QHBoxLayout()
        hs.addWidget(btn_save)
        hs.addStretch(1)
        vc.addLayout(hs)
        lay.addWidget(cc)

        lay.addStretch(1)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(page)
        return sc

    # ------------------------------------------------------------------
    # Always-Open Terminal Log Panel & Full-width Bottom Status Bar
    # ------------------------------------------------------------------
    def _build_terminal_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("TerminalCard")
        frame.setAttribute(Qt.WA_StyledBackground, True)
        frame.setMinimumHeight(190)
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        v = QVBoxLayout(frame)
        v.setContentsMargins(14, 10, 14, 10)
        v.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title = QLabel("터미널 로그")
        title.setObjectName("TerminalTitle")
        sub = QLabel(f"·  {get_last_log_path().name} 누적 기록 · 종료 시 log/ 보관 후 초기화")
        sub.setStyleSheet("color: #9ca3af; font-size: 11.5px; background: transparent;")
        btn_open = QPushButton("로그 파일 열기")
        btn_open.setObjectName("BtnDarkGhost")
        btn_open.clicked.connect(self._open_log_file)
        btn_clr = QPushButton("지우기")
        btn_clr.setObjectName("BtnDarkGhost")
        btn_clr.clicked.connect(lambda: self.txt_log.clear())

        hdr.addWidget(title)
        hdr.addWidget(sub)
        hdr.addStretch(1)
        hdr.addWidget(btn_open)
        hdr.addWidget(btn_clr)
        v.addLayout(hdr)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setObjectName("TerminalView")
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QFont("Monospace", 8.5))
        self.txt_log.setPlainText(
            f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {__app_name__} v{__version__} 준비 완료 (실행 폴더: {get_app_root()})"
        )
        v.addWidget(self.txt_log, 1)
        return frame

    def _build_status_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("StatusBarFrame")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        h = QHBoxLayout(bar)
        h.setContentsMargins(24, 9, 24, 9)
        h.setSpacing(12)

        self.lbl_status_dot = QLabel("●")
        self.lbl_status_dot.setStyleSheet("color: #9ca3af; font-size: 11px; background: transparent;")
        self.lbl_status_text = QLabel("대기 중")
        self.lbl_status_text.setObjectName("BodyText")

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("StatusProgress")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedWidth(240)

        self.lbl_log_badge = QLabel(f"로그: {get_last_log_path().name}")
        self.lbl_log_badge.setObjectName("Muted")

        h.addWidget(self.lbl_status_dot)
        h.addWidget(self.lbl_status_text, 1)
        h.addWidget(self.progress_bar)
        h.addWidget(self.lbl_log_badge)
        return bar

    # ------------------------------------------------------------------
    # Navigation & Helpers
    # ------------------------------------------------------------------
    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.lbl_hero.setText(self.PAGE_TITLES[index])
        if 0 <= index < len(self.nav_buttons):
            self.nav_buttons[index].setChecked(True)
        self._refresh_warning_banner()

    def _on_lock_session_changed(self) -> None:
        sel_path = self.cmb_relock_session.currentData() or ""
        matched = next((s for s in self.sessions if s["path"] == sel_path), None)
        if matched and matched.get("has_lun0_gpt"):
            tag = " [DRY-RUN]" if matched.get("dry_run") else ""
            sn_note = "포함됨" if matched.get("has_sn_img") else "없음"
            if matched.get("gpt_restore_pending"):
                gpt_note = "임시 proinfo 적용 중 (3단계 원복 필요!)"
            elif matched.get("gpt_restored"):
                gpt_note = "원본 복원 완료"
            else:
                gpt_note = "확인됨"
            self.lbl_lock_session_info.setText(
                f"선택됨: {matched['name']}{tag}\n"
                f"• 파티션 백업: {matched['partition_count']}개   |   LUN 0 GPT: {gpt_note}   |   sn.img: {sn_note}\n"
                f"• 경로: {matched['path']}"
            )
        else:
            self.lbl_lock_session_info.setText(
                "유효한 백업 세션(LUN 0 GPT 포함)이 없습니다.\n"
                "먼저 Unlock 탭 1단계에서 원본 파티션 및 GPT 백업을 완료해 주세요."
            )

        # Update Step 3 restore-pending safeguard state, badge, and top warning banner
        if matched and matched.get("gpt_restore_pending"):
            self.badge_lock_step3.setText("3단계 · 원복 필요!")
            self._repolish(self.badge_lock_step3, "StepBadgeDanger")
        elif matched and matched.get("gpt_restored"):
            self.badge_lock_step3.setText("3단계 · 원복 완료")
            self._repolish(self.badge_lock_step3, "StepBadgeGreen")
        else:
            self.badge_lock_step3.setText("3단계")
            self._repolish(self.badge_lock_step3, "StepBadgeBlue")

        self._gpt_restore_pending = bool(matched and matched.get("gpt_restore_pending"))
        self._refresh_warning_banner()
        self._update_action_button_states()

    def _refresh_warning_banner(self) -> None:
        msgs: list[str] = []
        # Show GPT restore-pending warning banner ONLY on Lock 실행 tab (index 3)
        if self._gpt_restore_pending and self.stack.currentIndex() == 3:
            msgs.append(
                "임시 proinfo GPT가 적용된 상태입니다! 부트로더 잠금 완료 후 반드시 "
                "3단계(원본 LUN 0 GPT 복원)를 실행해 원본 rawdump를 원복하세요."
            )
        if self.last_device.warnings:
            msgs.extend(self.last_device.warnings)
        if msgs:
            self.lbl_device_warn.setText("주의: " + " | ".join(msgs))
            self.lbl_device_warn.setVisible(True)
        else:
            self.lbl_device_warn.setVisible(False)

    def append_log_raw(self, formatted_lines: str) -> None:
        self.txt_log.appendPlainText(formatted_lines)
        sb = self.txt_log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_status(self, text: str, *, dot_color: str = "#9ca3af", progress: int | None = None) -> None:
        self.lbl_status_text.setText(text)
        self.lbl_status_dot.setStyleSheet(f"color: {dot_color}; font-size: 11px; background: transparent;")
        if progress is not None:
            if progress < 0:
                self.progress_bar.setRange(0, 0)
            else:
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(max(0, min(100, progress)))

    def _open_log_file(self) -> None:
        log_path = get_last_log_path()
        if not log_path.is_file():
            QMessageBox.information(
                self, "로그 파일 없음", f"아직 실행된 작업 로그가 없습니다.\n생성 위치: {log_path}"
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_path)))

    def _update_action_button_states(self) -> None:
        # Check whether all required files (including sn.img) are ready for Unlock
        manual_sn = self.ed_unlock_sn.text().strip()
        manual_sn_ok = bool(manual_sn and Path(manual_sn).is_file())
        missing_for_unlock: list[str] = []
        for f in self.required_files:
            if f["key"] == "sn_img":
                if not (f["present"] or manual_sn_ok):
                    missing_for_unlock.append(f["label"])
            elif not f["present"]:
                missing_for_unlock.append(f["label"])
        unlock_ready = len(self.required_files) > 0 and not missing_for_unlock

        # Check whether common EDL tools (adb, fastboot, loader, qdl/fh_loader/edl) are ready for stock restore
        missing_common = [
            f["label"] for f in self.required_files if f.get("scope") == "common" and not f["present"]
        ]
        stock_restore_ready = len(self.required_files) > 0 and not missing_common

        # Check whether a valid LUN 0 GPT backup session exists & is selected for Lock
        selected_lock_session = self.cmb_relock_session.currentData() or ""
        valid_backup_paths = {s["path"] for s in self.sessions if s.get("has_lun0_gpt")}
        lock_ready = bool(selected_lock_session and selected_lock_session in valid_backup_paths)

        for b in self._general_action_buttons:
            b.setEnabled(not self._job_busy)

        stock_tip = (
            ""
            if stock_restore_ready
            else f"순정 ZUI 복구를 위해 공통 필수 파일이 필요합니다 (미준비: {', '.join(missing_common)})"
        )
        for b in self._stock_restore_buttons:
            b.setEnabled((not self._job_busy) and stock_restore_ready)
            b.setToolTip(stock_tip)

        unlock_tip = (
            ""
            if unlock_ready
            else f"필수 파일이 모두 준비되어야 실행할 수 있습니다 (미준비: {', '.join(missing_for_unlock)})"
        )
        for b in self._unlock_tab_buttons:
            b.setEnabled((not self._job_busy) and unlock_ready)
            b.setToolTip(unlock_tip)
        self.chk_unlock_confirm.setEnabled((not self._job_busy) and unlock_ready)
        self.chk_unlock_confirm.setToolTip(unlock_tip)
        if not unlock_ready:
            self.chk_unlock_confirm.setChecked(False)

        lock_tip = (
            ""
            if lock_ready
            else "유효한 파티션 백업 세션(LUN 0 GPT 포함)이 있어야 Lock을 진행할 수 있습니다."
        )
        for b in self._lock_tab_buttons:
            b.setEnabled((not self._job_busy) and lock_ready)
            b.setToolTip(lock_tip)
        self.chk_relock_confirm.setEnabled((not self._job_busy) and lock_ready)
        self.chk_relock_confirm.setToolTip(lock_tip)
        if not lock_ready:
            self.chk_relock_confirm.setChecked(False)

        self.btn_probe.setEnabled(not self._job_busy)

    def _set_busy(self, busy: bool, status_text: str, dot_color: str = "#3b5bfd") -> None:
        self._job_busy = busy
        self._on_lock_session_changed()
        self._set_status(status_text, dot_color=dot_color, progress=(-1 if busy else None))

    def _repolish(self, widget: QWidget, obj_name: str) -> None:
        widget.setObjectName(obj_name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    # ------------------------------------------------------------------
    # State Refresh & Rendering
    # ------------------------------------------------------------------
    def _refresh_local_state(self) -> None:
        refresh_missing_paths(self.cfg)
        self.required_files = check_required_files(self.cfg)
        self.sessions = list_backup_sessions(Path(self.cfg.backups_dir))
        self.lbl_ov_log_path.setText(str(get_last_log_path()))

        # Update Readiness summary, missing files list, and green ready highlight
        ready_cnt = sum(1 for f in self.required_files if f["present"])
        total_cnt = len(self.required_files)
        all_ready = total_cnt > 0 and ready_cnt == total_cnt
        self.lbl_ov_ready_count.setText(f"{ready_cnt} / {total_cnt} 준비됨")
        ready_names = [f["label"].removesuffix(".exe") for f in self.required_files if f["present"]]
        if all_ready:
            self.lbl_ov_ready_sub.setText("adb · fastboot · loader · qdl · sn.img 준비 완료")
        elif ready_names:
            self.lbl_ov_ready_sub.setText(f"준비 완료: {', '.join(ready_names)}")
        else:
            self.lbl_ov_ready_sub.setText("준비된 파일이 없습니다.")

        self._repolish(self.card_ready, "CardReady" if all_ready else "Card")
        self._repolish(self.inner_ready, "SubCardReady" if all_ready else "SubCard")
        self._repolish(self.lbl_ov_ready_count, "BigMetricGreen" if all_ready else "BigMetric")
        self._repolish(self.txt_ov_missing, "LightListGreen" if all_ready else "LightList")

        missing = [f for f in self.required_files if not f["present"]]
        if not missing:
            self.txt_ov_missing.setPlainText("✓ 모든 필수 파일이 준비되었습니다.")
        else:
            miss_lines = [
                f"• {f['label']}  [{f['required_for']}]\n  → {f['expected_rel']}"
                for f in missing
            ]
            self.txt_ov_missing.setPlainText("\n".join(miss_lines))

        # Auto-fill Unlock sn.img input when detected
        sn_item = next((f for f in self.required_files if f["key"] == "sn_img"), None)
        if sn_item and sn_item["present"] and not self.ed_unlock_sn.text().strip():
            self.ed_unlock_sn.setText(sn_item["path"])

        # Populate session combos & overview backup summary
        prev_u = self.cmb_unlock_session.currentData() or ""
        prev_r = self.cmb_relock_session.currentData() or ""

        self.cmb_unlock_session.clear()
        self.cmb_unlock_session.addItem("(선택 안 함 — 1단계 백업을 먼저 권장)", "")
        self.cmb_relock_session.clear()

        valid_sessions = [s for s in self.sessions if s.get("has_lun0_gpt")]
        if not valid_sessions:
            self.cmb_relock_session.addItem("(백업 파일 없음 — 먼저 Unlock 1단계에서 백업을 생성하세요)", "")

        for s in self.sessions:
            tag = " [DRY-RUN]" if s["dry_run"] else ""
            gpt = "LUN0 GPT OK" if s["has_lun0_gpt"] else "GPT 없음"
            sn_t = " · sn.img" if s.get("has_sn_img") else ""
            label = f"{s['name']}{tag} · 파티션 {s['partition_count']}개 · {gpt}{sn_t}"
            self.cmb_unlock_session.addItem(label, s["path"])
            if s.get("has_lun0_gpt"):
                self.cmb_relock_session.addItem(label, s["path"])

        def _restore_combo(cmb: QComboBox, prev_val: str, default_index: int) -> None:
            if prev_val:
                idx = cmb.findData(prev_val)
                if idx >= 0:
                    cmb.setCurrentIndex(idx)
                    return
            if cmb.count() > default_index:
                cmb.setCurrentIndex(default_index)

        _restore_combo(self.cmb_unlock_session, prev_u, 1 if self.sessions else 0)
        _restore_combo(self.cmb_relock_session, prev_r, 0)

        self.lbl_ov_sessions_count.setText(f"{len(self.sessions)}개 세션")
        if not self.sessions:
            self.txt_ov_sessions.setPlainText("저장된 백업 세션이 없습니다.\nUnlock 1단계에서 자동 생성됩니다.")
        else:
            lines = [
                f"• {s['name']} (파티션 {s['partition_count']}개"
                f"{', sn.img' if s.get('has_sn_img') else ''})"
                for s in self.sessions[:6]
            ]
            self.txt_ov_sessions.setPlainText("\n".join(lines))

        # Settings required-files table text
        req_lines = []
        for f in self.required_files:
            st = "[내장됨]" if f.get("bundled") else ("[준비됨]" if f["present"] else "[미배치]")
            loc = f["path"] if f["present"] else f"권장: {f['expected_rel']}"
            req_lines.append(f"{st:8s} {f['label']:22s} ({f['required_for']}) -> {loc}")
        self.txt_required_files.setPlainText("\n".join(req_lines))

        # Populate settings form
        idx = self.cmb_backend.findData(self.cfg.edl_backend)
        if idx >= 0:
            self.cmb_backend.setCurrentIndex(idx)
        for key, edit in self.cfg_edits.items():
            if not edit.hasFocus():
                edit.setText(str(getattr(self.cfg, key, "")))

        self._on_lock_session_changed()

    def _apply_device_card_theme(self, state: str) -> None:
        """Apply dynamic color theme to the device status card:
        'off' (black) | 'warn' (yellow) | 'ready' (green).
        """
        if state == "ready":
            self._repolish(self.card_device, "DevCardReady")
            self._repolish(self.lbl_ov_dev_title, "DevHeroTitle")
            self._repolish(self.lbl_ov_edl_port, "DevHeroSub")
            self._repolish(self.lbl_ov_dev_main, "DevHeroMetric")
            self._repolish(self.lbl_ov_dev_detail, "DevHeroSub")
        elif state == "warn":
            self._repolish(self.card_device, "DevCardWarn")
            self._repolish(self.lbl_ov_dev_title, "DevHeroTitleDark")
            self._repolish(self.lbl_ov_edl_port, "DevHeroSubDark")
            self._repolish(self.lbl_ov_dev_main, "DevHeroMetricDark")
            self._repolish(self.lbl_ov_dev_detail, "DevHeroSubDark")
        else:
            self._repolish(self.card_device, "DevCardOff")
            self._repolish(self.lbl_ov_dev_title, "DevHeroTitle")
            self._repolish(self.lbl_ov_edl_port, "DevHeroSub")
            self._repolish(self.lbl_ov_dev_main, "DevHeroMetric")
            self._repolish(self.lbl_ov_dev_detail, "DevHeroSub")

    def _render_device(self, snap: DeviceSnapshot, edl_devs: list[dict]) -> None:
        self.last_device = snap
        self.last_edl_devices = edl_devs

        full_edl_txt = (
            ", ".join(e.get("port") or e.get("name", "") for e in edl_devs)
            if edl_devs
            else (snap.edl_port or snap.edl_name or "")
        )
        short_ports = [
            e.get("port", "")
            for e in edl_devs
            if e.get("port") and len(str(e.get("port"))) <= 12
        ]
        if short_ports:
            edl_badge = ", ".join(short_ports)
        elif full_edl_txt:
            edl_badge = full_edl_txt if len(full_edl_txt) <= 12 else "감지됨 (USB)"
        else:
            edl_badge = "감지 안 됨"
        self.lbl_ov_edl_port.setText(f"EDL 9008: {edl_badge}")
        self.lbl_ov_edl_port.setToolTip(f"EDL 9008: {full_edl_txt}" if full_edl_txt else "")

        if snap.mode == "adb" and snap.is_tb371fc:
            self._apply_device_card_theme("ready")
            self.lbl_ov_dev_main.setText(f"{snap.model or 'TB371FC'} · ADB")
            self.lbl_ov_dev_detail.setText(
                f"시리얼: {snap.serial}\n"
                f"슬롯: {snap.slot_suffix or '?'}  |  "
                f"locked={snap.flash_locked or '?'} · {snap.verified_boot_state or '?'} · {snap.verity_mode or '?'}"
            )
        elif snap.mode == "adb":
            self._apply_device_card_theme("warn")
            self.lbl_ov_dev_main.setText(f"{snap.model or snap.serial} · 확인 필요")
            self.lbl_ov_dev_detail.setText(
                "연결되었지만 TB371FC 정상 기기로 확인되지 않았습니다. USB 연결 및 모델을 확인해 주세요."
            )
        elif snap.mode == "adb_unready":
            self._apply_device_card_theme("warn")
            self.lbl_ov_dev_main.setText(f"연결됨 · device 인식 안 됨 ({snap.adb_state})")
            if snap.adb_state == "unauthorized":
                hint = "태블릿 화면에 뜬 'USB 디버깅 허용' 팝업을 승인한 뒤 새로고침하세요."
            elif snap.adb_state == "no_permissions":
                hint = "리눅스 udev USB 권한이 없습니다. 케이블 재연결 또는 udev 규칙을 확인해 주세요."
            else:
                hint = "USB 케이블을 다시 연결하거나 개발자 옵션의 USB 디버깅을 껐다 켜 주세요."
            self.lbl_ov_dev_detail.setText(f"시리얼: {snap.serial or '-'}  |  {hint}")
        elif snap.mode == "usb_unready":
            self._apply_device_card_theme("warn")
            self.lbl_ov_dev_main.setText("USB 연결됨 · device 인식 안 됨")
            self.lbl_ov_dev_detail.setText(
                "USB 장치는 감지되었지만 ADB/Fastboot/EDL로 인식되지 않았습니다. "
                "USB 디버깅 또는 파일 전송(MTP) 모드를 확인해 주세요."
            )
        elif snap.mode == "fastboot":
            self._apply_device_card_theme("ready")
            self.lbl_ov_dev_main.setText(f"{snap.serial or 'TB371FC'} · Fastboot")
            self.lbl_ov_dev_detail.setText(
                f"시리얼: {snap.serial or '-'}\n"
                f"슬롯: {snap.slot_suffix or '?'}  |  unlocked={snap.fastboot_unlocked or '?'} · "
                f"secure={snap.fastboot_secure or '?'}"
            )
        elif snap.mode == "edl":
            self._apply_device_card_theme("ready")
            self.lbl_ov_dev_main.setText("EDL 9008 모드 연결됨")
            self.lbl_ov_dev_detail.setText(f"포트/장치: {snap.edl_port or snap.edl_name}")
        else:
            self._apply_device_card_theme("off")
            self.lbl_ov_dev_main.setText("기기 미연결")
            self.lbl_ov_dev_detail.setText(
                "USB 디버깅이 켜진 ADB, Fastboot, 또는 EDL 9008 모드로 TB371FC를 연결한 뒤 새로고침하세요."
            )

        self._refresh_warning_banner()

        # Reflect live ADB stock / veritymode status on Lock 준비 page
        if snap.mode == "adb" and snap.is_tb371fc:
            vm = (snap.verity_mode or "").strip().lower()
            if vm == "enforcing":
                self._repolish(self.lbl_stock_status, "BannerSuccess")
                self.lbl_stock_status.setText(
                    f"✓ 순정 ZUI 확인됨 — veritymode=enforcing · verifiedbootstate={snap.verified_boot_state or '?'} "
                    f"(슬롯: {snap.slot_suffix or '?'}). Lock 실행 탭으로 이동할 수 있습니다."
                )
            else:
                self._repolish(self.lbl_stock_status, "BannerDanger")
                self.lbl_stock_status.setText(
                    f"✗ 순정 서명 미충족 — veritymode={snap.verity_mode or '(알 수 없음)'} "
                    f"(enforcing 필요). 아래에서 순정 ZUI 펌웨어를 복구한 뒤 1회 정상 부팅해 주세요."
                )
        elif snap.mode == "edl":
            self._repolish(self.lbl_stock_status, "BannerWarn")
            self.lbl_stock_status.setText(
                "EDL 9008 연결됨 — 아래에서 순정 ZUI QFIL 복구를 실행하거나, 이미 순정 복구 후라면 정상 부팅 후 ADB에서 순정 상태를 점검하세요."
            )
        else:
            self._repolish(self.lbl_stock_status, "BannerWarn")
            self.lbl_stock_status.setText(
                "순정 상태 미점검 — 순정 ZUI로 1회 정상 부팅 후 ADB 연결 상태에서 '순정 상태 점검'을 눌러 확인하세요."
            )

    # ------------------------------------------------------------------
    # Actions & Worker Dispatch
    # ------------------------------------------------------------------
    def start_probe(self) -> None:
        self._refresh_local_state()
        if self._probe_worker and self._probe_worker.isRunning():
            return
        self._probe_worker = ProbeThread(self.cfg)
        self._probe_worker.probed.connect(self._render_device)
        self._probe_worker.start()

    def _start_job(
        self,
        name: str,
        fn: Callable[[Callable[[str], None], Callable[[int, str], None]], Any],
        *,
        feature_name: str = "",
    ) -> None:
        if self._worker and self._worker.isRunning():
            QMessageBox.warning(self, "작업 진행 중", f"이미 작업이 실행 중입니다: {self._worker.job_name}")
            return

        cur_idx = self.stack.currentIndex()
        tab_name = self.PAGE_TITLES[cur_idx] if 0 <= cur_idx < len(self.PAGE_TITLES) else ""
        feat = feature_name or name
        self._last_job_feature = feat
        self._set_busy(True, f"실행 중: {feat}...", dot_color="#3b5bfd")
        self._worker = WorkerThread(
            name,
            self.cfg.dry_run,
            fn,
            self.run_logger,
            tab_name=tab_name,
            feature_name=feat,
            append_log=True,
        )
        self._worker.log_signal.connect(self.append_log_raw)
        self._worker.progress_signal.connect(self._on_progress)
        self._worker.finished_signal.connect(self._on_job_finished)
        self._worker.start()

    def _on_progress(self, pct: int, stage: str) -> None:
        self._set_status(stage, dot_color="#3b5bfd", progress=pct)

    def _offer_system_reboot(
        self,
        *,
        window_title: str,
        heading: str,
        body_text: str,
        banner_text: str,
        banner_kind: str = "BannerWarn",
        reboot_btn_text: str = "지금 Android로 재부팅",
    ) -> bool:
        dlg = NextStepRebootDialog(
            window_title=window_title,
            heading=heading,
            body_text=body_text,
            banner_text=banner_text,
            banner_kind=banner_kind,
            reboot_btn_text=reboot_btn_text,
            parent=self,
        )
        if dlg.exec() == QDialog.Accepted:
            self._on_reboot_to_system("재부팅 (팝업 실행)")
            return True
        return False

    def _on_job_finished(self, ok: bool, name: str, result: Any) -> None:
        feat = getattr(self, "_last_job_feature", name)
        self._set_busy(
            False,
            f"완료: {feat}" if ok else f"오류 발생: {feat}",
            dot_color="#10b981" if ok else "#ef4444",
        )
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if ok else 0)
        edl_jobs = {"unlock_backup", "lock_prepare", "lock_restore", "restore_stock"}
        reboot_started = False

        if not ok:
            is_edl_timeout = isinstance(result, EdlTimeoutError) or (
                name in edl_jobs and is_edl_timeout_message(str(result))
            )
            if is_edl_timeout:
                reboot_started = self._offer_system_reboot(
                    window_title="EDL 9008 통신 타임아웃 — 재부팅 후 재시도",
                    heading="EDL 9008 통신이 응답하지 않아 타임아웃이 발생했습니다",
                    body_text=(
                        f"실행 단계: {feat}\n\n"
                        "EDL 9008 모드를 오래 유지하거나 USB 통신이 꼬이면 Sahara/Firehose 응답이 멈출 수 있습니다.\n"
                        "아래 버튼으로 태블릿을 한 번 Android로 재부팅해 EDL 상태를 초기화한 뒤,\n"
                        f"타임아웃이 발생한 [{feat}] 단계부터 다시 진행해 주세요.\n"
                        "(명령어로 재부팅되지 않으면 태블릿의 전원 + 볼륨 하(-) 버튼을 8~10초 길게 눌러 강제 재부팅하세요.)"
                    ),
                    banner_text=f"오류 상세: {str(result)[:220]}",
                    banner_kind="BannerDanger",
                    reboot_btn_text="지금 Android로 재부팅",
                )
            else:
                QMessageBox.critical(
                    self,
                    f"작업 오류 ({feat})",
                    f"{result}\n\n자세한 CLI 로그는 {get_last_log_path()}에 저장되었습니다.",
                )
        elif name == "check_stock" and isinstance(result, dict):
            if result.get("stock_ready"):
                self._repolish(self.lbl_stock_status, "BannerSuccess")
                self.lbl_stock_status.setText(
                    f"✓ 순정 ZUI 점검 통과 — veritymode={result.get('verity_mode', 'enforcing')} · "
                    f"verifiedbootstate={result.get('verified_boot_state', '?')}. Lock 실행 탭으로 이동할 수 있습니다."
                )
            else:
                self._repolish(self.lbl_stock_status, "BannerDanger")
                self.lbl_stock_status.setText(
                    f"✗ 순정 상태 미충족 — veritymode={result.get('verity_mode') or '(없음)'}. "
                    "순정 ZUI 복구 후 1회 정상 부팅해 다시 점검하세요."
                )
        elif name == "restore_stock" and isinstance(result, dict):
            self._repolish(self.lbl_stock_status, "BannerWarn")
            self.lbl_stock_status.setText(
                "✓ 순정 ZUI QFIL 플래싱 완료 (persist 보존됨). 태블릿을 순정 ZUI로 1회 정상 부팅하고 USB 디버깅을 켠 뒤 '1. 순정 상태 점검'을 실행하세요."
            )
        elif name == "unlock_backup" and not self.cfg.dry_run:
            reboot_started = self._offer_system_reboot(
                window_title="Unlock 1단계 완료 — 다음 단계(Fastboot) 준비",
                heading="전체 파티션 백업이 완료되었습니다!",
                body_text=(
                    "현재 태블릿은 EDL 9008 모드에 머물러 있습니다.\n"
                    "다음 2단계(Unlock)는 Fastboot(Bootloader) 모드에서 진행해야 합니다.\n\n"
                    "아래 버튼을 눌러 태블릿을 먼저 Android로 재부팅한 뒤,\n"
                    "ADB가 연결되면 Unlock 2단계의 '1. ADB → Fastboot(Bootloader)' 버튼으로 손쉽게 진입하세요."
                ),
                banner_text="버튼을 누르면 팝업이 닫히고 즉시 Android 재부팅 명령을 전송합니다.",
                banner_kind="BannerSuccess",
            )
        elif name == "lock_prepare" and not self.cfg.dry_run:
            reboot_started = self._offer_system_reboot(
                window_title="Lock 1단계 완료 — 2단계(Fastboot) 준비",
                heading="실기기 ABL 검증 및 임시 proinfo GPT 준비가 완료되었습니다!",
                body_text=(
                    "현재 태블릿은 EDL 9008 모드에 머물러 있습니다.\n"
                    "다음 2단계(fastboot flashing lock)는 Fastboot(Bootloader) 모드에서 진행해야 합니다.\n\n"
                    "아래 버튼을 눌러 먼저 Android로 재부팅한 뒤,\n"
                    "ADB가 연결되면 Lock 2단계의 '1. ADB → Fastboot(Bootloader)' → '2. fastboot flashing lock 실행' 순으로 진행하세요."
                ),
                banner_text="버튼을 누르면 팝업이 닫히고 즉시 Android 재부팅 명령을 전송합니다.",
                banner_kind="BannerSuccess",
            )
        elif name == "lock_execute" and isinstance(result, dict) and not result.get("already_locked"):
            self.switch_page(3)
            dlg = PostLockGuideDialog(self.cfg, self)
            dlg.exec()
        elif name == "lock_restore" and not self.cfg.dry_run:
            reboot_started = self._offer_system_reboot(
                window_title="Lock 3단계 완료 — 최종 4단계 검증 준비",
                heading="원본 LUN 0 GPT(rawdump) 복원이 100% 완료되었습니다!",
                body_text=(
                    "현재 태블릿은 EDL 9008 모드에 머물러 있습니다.\n"
                    "아래 버튼을 눌러 순정 ZUI(Android)로 재부팅한 뒤,\n"
                    "4단계의 '2. 최종 잠금 상태 확인' 버튼으로 locked=1 · green · enforcing 상태를 검증하세요."
                ),
                banner_text="버튼을 누르면 팝업이 닫히고 즉시 Android 재부팅 명령을 전송합니다.",
                banner_kind="BannerSuccess",
            )

        if not reboot_started:
            self.start_probe()

    def _run_simple_adb(self, job_name: str, target: str, feature_name: str = "") -> None:
        self._start_job(
            job_name,
            lambda log, prog: (
                prog(50, f"ADB 재부팅 전송 중 ({target})..."),
                AdbFastbootClient(self.cfg, log=log).adb_reboot(target),
                prog(100, f"재부팅 명령 전송 완료 ({target})"),
            )[1],
            feature_name=feature_name or f"ADB → {target}",
        )

    def _on_unlock_backup(self) -> None:
        port = self.ed_unlock_port.text().strip()
        slot = self.cmb_unlock_slot.currentData() or ""
        sn = self.ed_unlock_sn.text().strip()
        self._start_job(
            "unlock_backup",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).unlock_backup(
                port_override=port, slot_override=slot, sn_img_path=sn
            ),
            feature_name="1. 기기 확인 & 전체 백업 (ADB → EDL)",
        )

    def _on_unlock_execute(self) -> None:
        if not self.chk_unlock_confirm.isChecked():
            QMessageBox.warning(
                self, "확인 필요", "먼저 백업 완료 및 데이터 초기화 확인 체크박스를 체크해 주세요."
            )
            return
        sn = self.ed_unlock_sn.text().strip()
        has_sn = any(f["key"] == "sn_img" and f["present"] for f in self.required_files)
        if not sn and not has_sn:
            QMessageBox.warning(
                self, "sn.img 필요", "실행 폴더에 기기 전용 sn.img를 배치하거나 경로를 선택해 주세요."
            )
            return
        ans = QMessageBox.question(
            self,
            "부트로더 Unlock 확인",
            "부트로더 Unlock을 실행하면 내부 데이터가 공장 초기화됩니다.\n\n"
            "※ 승인 후 1회 재부팅되어 리커버리 화면이 나타나면, 볼륨 버튼으로 'Factory data reset'을 진행해 주세요.\n\n"
            "계속할까요?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        sdir = self.cmb_unlock_session.currentData() or ""
        self._start_job(
            "unlock_execute",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).unlock_execute(
                sn_img_path=sn, session_dir=sdir
            ),
            feature_name="2. 부트로더 Unlock 실행",
        )

    def _on_check_stock(self) -> None:
        self._start_job(
            "check_stock",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).check_stock_status(),
            feature_name="1. 순정 상태 점검",
        )

    def _on_restore_stock(self) -> None:
        fw_dir = self.ed_stock_fw_dir.text().strip()
        if not fw_dir:
            QMessageBox.warning(
                self,
                "순정 펌웨어 폴더 필요",
                "먼저 압축을 푼 순정 ZUI QFIL 펌웨어 폴더(또는 내부 image 폴더)를 선택해 주세요.",
            )
            return
        if not Path(fw_dir).is_dir():
            QMessageBox.warning(
                self,
                "폴더를 찾을 수 없음",
                f"선택한 순정 펌웨어 폴더가 존재하지 않습니다:\n{fw_dir}",
            )
            return
        ans = QMessageBox.question(
            self,
            "순정 ZUI QFIL 복구 확인",
            "선택한 순정 ZUI QFIL 펌웨어를 EDL 9008 모드로 플래싱합니다.\n\n"
            "• persist(기기 고유 보정·Widevine L1)는 자동으로 보존됩니다.\n"
            "• 내부 저장소(userdata) 및 루팅/커스텀 롬은 초기화되어 순정 상태로 복구됩니다.\n"
            "• 복구 완료 후 순정 ZUI로 1회 정상 부팅해 '1. 순정 상태 점검'(veritymode=enforcing)을 확인한 뒤 Lock을 실행하세요.\n\n"
            "계속할까요?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        port = self.ed_relock_port.text().strip()
        self._start_job(
            "restore_stock",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).restore_stock_firmware(
                firmware_dir=fw_dir,
                port_override=port,
            ),
            feature_name="2. 순정 ZUI 복구 (ADB → EDL)",
        )

    def _on_relock_prepare(self) -> None:
        ans = QMessageBox.question(
            self,
            "Lock 1단계 확인",
            "실기기 ABL 검증 후 LUN 0에 임시 proinfo GPT를 적용합니다. 계속할까요?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        sdir = self.cmb_relock_session.currentData() or ""
        port = self.ed_relock_port.text().strip()
        self._start_job(
            "lock_prepare",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).relock_prepare(
                session_dir=sdir,
                port_override=port,
                allow_digest_mismatch=True,
            ),
            feature_name="1단계: ABL 검증 + 임시 GPT 적용 (ADB → EDL)",
        )

    def _on_relock_lock(self) -> None:
        if not self.chk_relock_confirm.isChecked():
            QMessageBox.warning(
                self, "확인 필요", "먼저 순정 ZUI 상태 및 공장 초기화 확인 체크박스를 체크해 주세요."
            )
            return
        ans = QMessageBox.question(
            self,
            "Lock 2단계 확인",
            "`fastboot flashing lock`을 실행합니다. 반드시 100% 순정 ZUI 상태여야 합니다. 계속할까요?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        self._start_job(
            "lock_execute",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).relock_lock(),
            feature_name="2. fastboot flashing lock 실행",
        )

    def _on_relock_restore(self) -> None:
        sdir = self.cmb_relock_session.currentData() or ""
        if not sdir:
            QMessageBox.warning(self, "백업 세션 필요", "복원할 백업 세션을 먼저 선택해 주세요.")
            return
        ans = QMessageBox.question(
            self,
            "Lock 3단계 확인",
            "선택한 백업 세션의 원본 LUN 0 GPT(rawdump)를 복원합니다. 계속할까요?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        port = self.ed_relock_port.text().strip()
        self._start_job(
            "lock_restore",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).relock_restore(
                session_dir=sdir, port_override=port
            ),
            feature_name="3단계: 원본 LUN 0 GPT 복원 (ADB → EDL)",
        )

    def _on_verify(self, feature_name: str = "상태 검증") -> None:
        self._start_job(
            "verify",
            lambda log, prog: (
                prog(50, "부트로더 잠금 / Verified Boot 상태 조회 중..."),
                BootloaderWorkflows(self.cfg, log=log, progress=prog).verify_device(),
            )[1],
            feature_name=feature_name,
        )

    def _on_reboot_to_system(self, feature_name: str = "Android 재부팅") -> None:
        port = self.ed_relock_port.text().strip() or self.ed_unlock_port.text().strip()
        self._start_job(
            "reboot_to_system",
            lambda log, prog: BootloaderWorkflows(self.cfg, log=log, progress=prog).reboot_to_system(
                port_override=port
            ),
            feature_name=feature_name,
        )

    def _on_save_config(self) -> None:
        self.cfg.edl_backend = self.cmb_backend.currentData() or "auto"
        for key, edit in self.cfg_edits.items():
            setattr(self.cfg, key, edit.text().strip())
        save_config(self.cfg)
        self._refresh_local_state()
        self._set_status("설정이 저장되었습니다.", dot_color="#10b981", progress=100)
        QMessageBox.information(self, "저장 완료", "설정이 저장되었습니다.")


def launch_desktop_ui(*, dry_run: bool = False) -> int:
    ensure_app_directories()
    cfg = load_config()
    cfg.dry_run = bool(dry_run)

    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(__app_name__)
    win = MainWindow(cfg)
    win.show()
    return app.exec()
