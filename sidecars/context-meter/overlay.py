"""Always-on-top floating Context Meter capsule for Antigravity (PySide6)."""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFontMetrics, QIcon, QPainter, QPixmap, QScreen
from PySide6.QtNetwork import QHostAddress, QTcpServer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from overlay_core import (
    analyze_transcript,
    fmt_cost,
    fmt_tok,
    is_valid_conv_id,
    list_recent_conversations,
    short_codex_model,
    short_model,
    summarize_recent_conversations,
)
from win_dock import DockTarget, find_agy_window

IPC_PORT = 58731
STATE_DIR = Path.home() / ".gemini" / "antigravity" / "sidecar_data" / "context-meter"
STATE_FILE = STATE_DIR / "overlay_state.json"
MIN_FONT, MAX_FONT, DEFAULT_FONT = 11, 22, 14
DEFAULT_DOCK_RIGHT_OFFSET = 268
DOCK_TOP_OFFSET = 4
RECENT_SUMMARY_LIMIT = 8
POLL_INTERVAL_MS = 650
SUMMARY_REFRESH_INTERVAL_SEC = 2.5


def system_is_light() -> bool:
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            winreg.CloseKey(key)
            return int(val) != 0
        except OSError:
            pass
    return True


def status_color(pct: float, is_light: bool) -> str:
    if is_light:
        return "#cb3d3d" if pct >= 80 else "#c2820a" if pct >= 60 else "#1e8e4e"
    return "#f87171" if pct >= 80 else "#fbbf24" if pct >= 60 else "#4ade80"


def _local_hhmm(iso_ts: str) -> str:
    if not iso_ts:
        return "--:--"
    try:
        return datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    except ValueError:
        return "--:--"


def _trunc_cols(text: str, max_cols: int) -> str:
    cols, out = 0, []
    for ch in text:
        w = 2 if ord(ch) > 127 else 1
        if cols + w > max_cols:
            return "".join(out).rstrip() + "…"
        out.append(ch)
        cols += w
    return text


def _pad_cols(text: str, width: int) -> str:
    cols = sum(2 if ord(ch) > 127 else 1 for ch in text)
    return text + (" " * max(0, width - cols))


def _repolish(widget: QWidget, obj_name: str) -> None:
    if widget.objectName() != obj_name:
        widget.setObjectName(obj_name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def build_qss(is_light: bool, fs: int) -> str:
    sub = max(10, fs - 2)
    hero = fs + 5
    btn_fs = max(10, fs - 2)
    row_fs = max(10, fs - 2)
    if is_light:
        p = {
            "root": "rgba(255, 255, 255, 246)",
            "root_bd": "rgba(0, 0, 0, 0.14)",
            "fg": "#1d1f21",
            "hero_fg": "#111315",
            "muted": "#5d676f",
            "saved": "#1e8e4e",
            "card": "#f4f5f7",
            "card_bd": "rgba(0, 0, 0, 0.08)",
            "ctrl_bg": "#ffffff",
            "ctrl_bd": "rgba(0, 0, 0, 0.16)",
            "ctrl_fg": "#1d1f21",
            "hover": "#007acc",
            "icon_hover": "rgba(0, 0, 0, 0.07)",
            "popup_bg": "#ffffff",
            "popup_sel": "#dbeafe",
            "popup_sel_fg": "#1d1f21",
            "track": "rgba(0, 0, 0, 0.09)",
            "bar": "#1e8e4e",
            "row_hover": "rgba(0, 0, 0, 0.045)",
            "row_hover_bd": "rgba(0, 0, 0, 0.09)",
            "row_act": "rgba(0, 122, 204, 0.12)",
            "row_act_bd": "rgba(0, 122, 204, 0.40)",
            "sb_handle": "rgba(0, 0, 0, 0.22)",
            "sb_hover": "rgba(0, 0, 0, 0.38)",
            "follow_bg": "rgba(30, 142, 78, 0.12)",
            "follow_bd": "rgba(30, 142, 78, 0.34)",
            "follow_fg": "#1e8e4e",
        }
    else:
        p = {
            "root": "rgba(24, 26, 31, 242)",
            "root_bd": "rgba(255, 255, 255, 0.14)",
            "fg": "#e8eaed",
            "hero_fg": "#ffffff",
            "muted": "#9aa0a6",
            "saved": "#4ade80",
            "card": "rgba(255, 255, 255, 0.05)",
            "card_bd": "rgba(255, 255, 255, 0.09)",
            "ctrl_bg": "rgba(255, 255, 255, 0.07)",
            "ctrl_bd": "rgba(255, 255, 255, 0.14)",
            "ctrl_fg": "#e8eaed",
            "hover": "#60a5fa",
            "icon_hover": "rgba(255, 255, 255, 0.10)",
            "popup_bg": "#1f2228",
            "popup_sel": "#2563eb",
            "popup_sel_fg": "#ffffff",
            "track": "rgba(255, 255, 255, 0.11)",
            "bar": "#4ade80",
            "row_hover": "rgba(255, 255, 255, 0.06)",
            "row_hover_bd": "rgba(255, 255, 255, 0.11)",
            "row_act": "rgba(96, 165, 250, 0.16)",
            "row_act_bd": "rgba(96, 165, 250, 0.45)",
            "sb_handle": "rgba(255, 255, 255, 0.22)",
            "sb_hover": "rgba(255, 255, 255, 0.38)",
            "follow_bg": "rgba(74, 222, 128, 0.14)",
            "follow_bd": "rgba(74, 222, 128, 0.36)",
            "follow_fg": "#4ade80",
        }
    return f"""
QFrame#root {{ background-color: {p['root']}; border: 1px solid {p['root_bd']}; border-radius: 12px; }}
QLabel {{ color: {p['fg']}; font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif; font-size: {fs}px; }}
QLabel#mono {{ font-family: Consolas, "Cascadia Mono", monospace; font-weight: 600; font-size: {fs}px; color: {p['fg']}; }}
QLabel#hero {{ font-family: Consolas, "Cascadia Mono", monospace; font-weight: 700; font-size: {hero}px; color: {p['hero_fg']}; }}
QLabel#muted {{ color: {p['muted']}; font-size: {sub}px; }}
QLabel#monoMuted {{ font-family: Consolas, "Cascadia Mono", monospace; color: {p['muted']}; font-size: {sub}px; }}
QLabel#saved {{ font-family: Consolas, "Cascadia Mono", monospace; color: {p['saved']}; font-weight: 600; font-size: {sub}px; }}
QLabel#rowTitle {{ color: {p['fg']}; font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif; font-size: {row_fs}px; }}
QLabel#rowMono {{ font-family: Consolas, "Cascadia Mono", monospace; font-weight: 600; font-size: {row_fs}px; color: {p['fg']}; }}
QLabel#rowMonoMuted {{ font-family: Consolas, "Cascadia Mono", monospace; font-size: {row_fs}px; color: {p['muted']}; }}
QLabel#rowSaved {{ font-family: Consolas, "Cascadia Mono", monospace; font-weight: 600; font-size: {row_fs}px; color: {p['saved']}; }}
QFrame#card {{ background-color: {p['card']}; border: 1px solid {p['card_bd']}; border-radius: 8px; }}
QFrame#sessionRow {{ background: transparent; border: 1px solid transparent; border-radius: 6px; }}
QFrame#sessionRow:hover {{ background-color: {p['row_hover']}; border: 1px solid {p['row_hover_bd']}; }}
QFrame#sessionRow[active="true"] {{ background-color: {p['row_act']}; border: 1px solid {p['row_act_bd']}; }}
QScrollArea#recentScroll, QWidget#recentContainer {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 0; }}
QScrollBar::handle:vertical {{ background: {p['sb_handle']}; border-radius: 3px; min-height: 20px; }}
QScrollBar::handle:vertical:hover {{ background: {p['sb_hover']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; height: 0px; border: none; }}
QPushButton {{ background-color: {p['ctrl_bg']}; color: {p['ctrl_fg']}; border: 1px solid {p['ctrl_bd']}; border-radius: 5px; padding: 2px 7px; font-size: {btn_fs}px; }}
QPushButton:hover {{ border-color: {p['hover']}; }}
QPushButton#followBtn {{ background-color: {p['ctrl_bg']}; color: {p['hover']}; border: 1px solid {p['hover']}; border-radius: 5px; padding: 1px 7px; font-size: {max(10, sub - 1)}px; }}
QPushButton#followBtn[following="true"] {{ background-color: {p['follow_bg']}; color: {p['follow_fg']}; border: 1px solid {p['follow_bd']}; }}
QPushButton#iconBtn {{ background: transparent; border: none; color: {p['muted']}; font-size: {fs}px; padding: 1px 5px; }}
QPushButton#iconBtn:hover {{ color: {p['fg']}; background: {p['icon_hover']}; border-radius: 4px; }}
QComboBox {{ background-color: {p['ctrl_bg']}; color: {p['ctrl_fg']}; border: 1px solid {p['ctrl_bd']}; border-radius: 5px; padding: 2px 6px; font-size: {btn_fs}px; }}
QComboBox QAbstractItemView {{ background-color: {p['popup_bg']}; color: {p['ctrl_fg']}; selection-background-color: {p['popup_sel']}; selection-color: {p['popup_sel_fg']}; border: 1px solid {p['ctrl_bd']}; }}
QProgressBar {{ background-color: {p['track']}; border: none; border-radius: 3px; max-height: 7px; min-height: 7px; }}
QProgressBar::chunk {{ border-radius: 3px; background-color: {p['bar']}; }}
"""


def _make_tray_icon(color_hex: str, is_light: bool) -> QIcon:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#ffffff" if is_light else "#181a1f"))
    p.setPen(QColor(color_hex))
    p.drawRoundedRect(2, 2, 28, 28, 8, 8)
    p.setBrush(QColor(color_hex))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(10, 10, 12, 12)
    p.end()
    return QIcon(pm)


def _try_notify_existing(conv_id: str, pin: bool = False) -> bool:
    try:
        verb = "SHOW_PIN" if (pin and conv_id) else "SHOW"
        with socket.create_connection(("127.0.0.1", IPC_PORT), timeout=0.35) as s:
            s.sendall(f"{verb} {conv_id}\n".encode("utf-8"))
        return True
    except OSError:
        return False


class _ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self._update_elide()

    def setFullText(self, text: str) -> None:
        if text != self._full_text:
            self._full_text = text
        self._update_elide()

    def sizeHint(self) -> QSize:
        sh = super().sizeHint()
        return QSize(min(180, max(60, sh.width())), sh.height())

    def _update_elide(self) -> None:
        w = max(24, self.contentsRect().width())
        fm = QFontMetrics(self.font())
        super().setText(fm.elidedText(self._full_text, Qt.TextElideMode.ElideRight, w))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._update_elide()

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._update_elide()


class _RecentSessionRow(QFrame):
    clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.conv_id = ""
        self.setObjectName("sessionRow")
        self.setProperty("active", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(6)

        self._dot = QLabel("●")
        self._title = _ElidedLabel("")
        self._title.setObjectName("rowTitle")
        self._ctx = QLabel("--")
        self._ctx.setObjectName("rowMono")
        self._pct = QLabel("--")
        self._pct.setObjectName("rowMono")
        self._cost = QLabel("")
        self._cost.setObjectName("rowMonoMuted")
        self._cdx = QLabel("")
        self._cdx.setObjectName("rowMonoMuted")
        self._cdx.setVisible(False)

        lay.addWidget(self._dot)
        lay.addWidget(self._title, 1)
        lay.addWidget(self._ctx)
        lay.addWidget(self._pct)
        lay.addWidget(self._cost)
        lay.addWidget(self._cdx)

    def update_row(
        self,
        item: dict[str, Any],
        active: bool,
        limit_mode: str,
        currency: str,
        is_light: bool,
        font_size: int,
    ) -> None:
        self.conv_id = str(item.get("convId") or "")
        act_str = "true" if active else "false"
        if self.property("active") != act_str:
            self.setProperty("active", act_str)
            self.style().unpolish(self)
            self.style().polish(self)

        title = str(item.get("title") or self.conv_id.rsplit("/", 1)[-1][:8] or "无标题")
        self._title.setFullText(title)

        dot_sz = max(9, font_size - 3)
        muted_col = "#5d676f" if is_light else "#9aa0a6"
        has_cur = bool(item.get("hasCurrent"))
        pending_cp = bool(item.get("pendingCompaction"))
        measured_cp = bool(item.get("measuredPostCompaction"))
        limit = int(item.get("defaultLimit") or 1_000_000) if limit_mode == "auto" else int(limit_mode)
        ok_col = "#1e8e4e" if is_light else "#4ade80"

        if pending_cp and not measured_cp:
            cost_str = fmt_cost(float(item.get("costUsd") or 0.0), currency)
            self._dot.setStyleSheet(f"color: {ok_col}; font-size: {dot_sz}px;")
            self._ctx.setText("✂ 已压缩")
            self._pct.setText("待确认")
            self._pct.setStyleSheet(f"color: {ok_col};")
            self._cost.setText(cost_str)
            tip_ctx = f"刚执行 /compact，下轮对话后更新精确值 · {cost_str}"
        elif has_cur:
            ctx = int(item.get("contextTokens") or 0)
            pct = min(100.0, (ctx / limit) * 100.0) if limit > 0 else 0.0
            col = status_color(pct, is_light)
            cost_str = fmt_cost(float(item.get("costUsd") or 0.0), currency)
            prefix = "✂ " if pending_cp else ""
            self._dot.setStyleSheet(f"color: {col}; font-size: {dot_sz}px;")
            self._ctx.setText(f"{prefix}{fmt_tok(ctx)}/{fmt_tok(limit)}")
            self._pct.setText(f"{pct:.1f}%")
            self._pct.setStyleSheet(f"color: {col};")
            self._cost.setText(cost_str)
            tip_ctx = f"{prefix}{fmt_tok(ctx)}/{fmt_tok(limit)} ({pct:.1f}%) · {cost_str}"
        else:
            self._dot.setStyleSheet(f"color: {muted_col}; font-size: {dot_sz}px;")
            self._ctx.setText("--")
            self._pct.setText("--")
            self._pct.setStyleSheet(f"color: {muted_col};")
            self._cost.setText("")
            tip_ctx = "暂无 Gemini 轮次"

        cdx_r = int(item.get("codexRoots") or 0)
        cdx_s = int(item.get("codexSubs") or 0)
        cdx_run = int(item.get("codexRunning") or 0)
        if (cdx_r + cdx_s) > 0:
            if cdx_run > 0:
                self._cdx.setText(f"⚡Cdx {cdx_run}/{cdx_r + cdx_s}")
                _repolish(self._cdx, "rowSaved")
            elif cdx_s > 0:
                self._cdx.setText(f"Cdx {cdx_r}+{cdx_s}")
                _repolish(self._cdx, "rowMonoMuted")
            else:
                self._cdx.setText(f"Cdx {cdx_r}")
                _repolish(self._cdx, "rowMonoMuted")
            self._cdx.setVisible(True)
            tip_cdx = f" · Codex {cdx_r}+{cdx_s}子" if cdx_s > 0 else f" · Codex {cdx_r}次"
        else:
            self._cdx.setVisible(False)
            tip_cdx = ""

        model = str(item.get("model") or "-")
        updated = str(item.get("updatedAt") or "")
        short_id = self.conv_id.rsplit("/", 1)[-1][:8]
        self.setToolTip(f"{title} ({short_id})\n{tip_ctx}{tip_cdx}\n模型: {model} · 更新: {updated}")

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.conv_id:
            self.clicked.emit(self.conv_id)
            e.accept()
            return
        super().mousePressEvent(e)


class PollSignals(QObject):
    done = Signal(int, object, object, object)


class PollTask(QRunnable):
    def __init__(
        self,
        poll_seq: int,
        pinned_conv: str | None,
        include_summaries: bool,
        active_title: str,
        own_pid: int,
        signals: PollSignals,
    ) -> None:
        super().__init__()
        self.poll_seq = poll_seq
        self.pinned_conv = pinned_conv
        self.include_summaries = include_summaries
        self.active_title = active_title
        self.own_pid = own_pid
        self.signals = signals

    def run(self) -> None:
        convs: list[Any] = []
        data: dict[str, Any] | None = None
        summaries: list[dict[str, Any]] | None = None
        try:
            title = self.active_title
            if not title and not self.pinned_conv:
                t, _show = find_agy_window(self.own_pid)
                title = t.title if t is not None else ""
            convs = list_recent_conversations(15, active_title=title)
            target = self.pinned_conv or (convs[0].conv_id if convs else "")
            data = analyze_transcript(target) if target else {"found": False, "turns": []}
            if self.include_summaries:
                summaries = summarize_recent_conversations(convs, limit=RECENT_SUMMARY_LIMIT)
        except Exception:
            convs, data, summaries = [], None, None
        finally:
            try:
                self.signals.done.emit(self.poll_seq, convs, data, summaries)
            except RuntimeError:
                pass


class ContextOverlay(QWidget):
    def __init__(self, initial_conv: str = "", pin_initial: bool = False, screenshot_mode: bool = False) -> None:
        super().__init__(
            None,
            Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._screenshot_mode = screenshot_mode
        self._state = self._load_state()
        self._expanded: bool = bool(self._state.get("expanded", False))
        self._currency: str = str(self._state.get("currency", "USD"))
        self._limit_mode: str = str(self._state.get("limit", "auto"))
        self._theme_mode: str = str(self._state.get("theme", "auto"))
        raw_fs = self._state.get("font_size", DEFAULT_FONT)
        self._font_size: int = max(MIN_FONT, min(MAX_FONT, int(raw_fs))) if isinstance(raw_fs, (int, float)) else DEFAULT_FONT
        self._is_light: bool = self._resolve_is_light()

        self._dock_mode: bool = False if screenshot_mode else bool(self._state.get("dock_mode", True))
        raw_off = self._state.get("dock_right_offset", DEFAULT_DOCK_RIGHT_OFFSET)
        self._dock_right_offset: int = (
            max(140, min(1200, int(raw_off))) if isinstance(raw_off, (int, float)) else DEFAULT_DOCK_RIGHT_OFFSET
        )
        self._dock_hidden = False
        self._user_hidden = False
        self._last_dock_target: DockTarget | None = None
        sx, sy = self._state.get("x"), self._state.get("y")
        self._float_pos: QPoint | None = QPoint(sx, sy) if isinstance(sx, int) and isinstance(sy, int) else None

        # Only pin on explicit --pin; launching from sidecar with --conv stays in auto-follow mode.
        self._pinned_conv: str | None = (
            initial_conv if (pin_initial and is_valid_conv_id(initial_conv)) else None
        )
        self._has_codex = False
        self._last_data: dict[str, Any] | None = None
        self._last_summaries: list[dict[str, Any]] = []
        self._last_summary_ts: float = 0.0
        self._last_top_conv: str = ""
        self._last_agy_title: str = ""
        self._recent_rows: list[_RecentSessionRow] = []
        self._convs: list[Any] = []
        self._drag_pos: QPoint | None = None
        self._drag_start_gx = 0
        self._drag_start_offset = self._dock_right_offset
        self._drag_moved = False
        self._polling = False
        self._poll_pending = False
        self._poll_seq = 0
        self._active_poll_seq = 0
        self._signals = PollSignals()
        self._signals.done.connect(self._on_poll_done)

        self._build_ui()
        self._setup_tray()
        self._setup_ipc()
        self._apply_appearance()
        self._restore_position()

        self._dock_timer = QTimer(self)
        self._dock_timer.setInterval(150)
        self._dock_timer.timeout.connect(self._dock_tick)
        if self._dock_mode and not self._screenshot_mode:
            self._dock_timer.start()

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.trigger_poll)
        if not self._screenshot_mode:
            self._timer.start()
            self.trigger_poll()

    def _resolve_is_light(self) -> bool:
        if self._theme_mode == "light":
            return True
        if self._theme_mode == "dark":
            return False
        return system_is_light()

    def _load_state(self) -> dict[str, Any]:
        try:
            if STATE_FILE.is_file():
                return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_state(self) -> None:
        if self._screenshot_mode:
            return
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            pos = self._float_pos if (self._dock_mode and self._float_pos is not None) else self.pos()
            payload = {
                "x": pos.x(),
                "y": pos.y(),
                "expanded": self._expanded,
                "currency": self._currency,
                "limit": self._limit_mode,
                "theme": self._theme_mode,
                "font_size": self._font_size,
                "dock_mode": self._dock_mode,
                "dock_right_offset": self._dock_right_offset,
            }
            STATE_FILE.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._root = QFrame()
        self._root.setObjectName("root")
        outer.addWidget(self._root)

        lay = QVBoxLayout(self._root)
        lay.setContentsMargins(11, 8, 11, 8)
        lay.setSpacing(7)
        self._root_lay = lay

        bar = QHBoxLayout()
        bar.setSpacing(7)
        self._dot = QLabel("●")
        self._pill_ctx = QLabel("Context …")
        self._pill_ctx.setObjectName("mono")
        self._pill_pct = QLabel("0%")
        self._pill_pct.setObjectName("mono")
        self._pill_cost = QLabel("$0.00")
        self._pill_cost.setObjectName("monoMuted")
        self._pill_codex = QLabel("")
        self._pill_codex.setObjectName("monoMuted")
        self._pill_codex.setVisible(False)
        self._toggle_btn = QPushButton("▾")
        self._toggle_btn.setObjectName("iconBtn")
        self._toggle_btn.setToolTip("展开/收起明细")
        self._toggle_btn.clicked.connect(self.toggle_expanded)
        self._hide_btn = QPushButton("×")
        self._hide_btn.setObjectName("iconBtn")
        self._hide_btn.setToolTip("隐藏到托盘")
        self._hide_btn.clicked.connect(self._on_user_hide)
        for w in (self._dot, self._pill_ctx, self._pill_pct, self._pill_cost, self._pill_codex):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self._toggle_btn)
        bar.addWidget(self._hide_btn)
        lay.addLayout(bar)

        self._detail = QWidget()
        dlay = QVBoxLayout(self._detail)
        dlay.setContentsMargins(0, 4, 0, 2)
        dlay.setSpacing(7)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(5)
        self._limit_combo = QComboBox()
        for label, val in (("自动", "auto"), ("200K", "200000"), ("1M", "1000000"), ("2M", "2000000")):
            self._limit_combo.addItem(label, val)
        idx = self._limit_combo.findData(self._limit_mode)
        if idx >= 0:
            self._limit_combo.setCurrentIndex(idx)
        self._limit_combo.currentIndexChanged.connect(self._on_limit_changed)
        self._dock_btn = QPushButton()
        self._dock_btn.setToolTip("切换吸附 AGY 顶栏 / 全局自由悬浮")
        self._dock_btn.clicked.connect(self._toggle_dock_mode)
        self._theme_btn = QPushButton()
        self._theme_btn.setToolTip("切换主题（自动跟随系统 / 浅色 / 深色）")
        self._theme_btn.clicked.connect(self._cycle_theme)
        self._curr_btn = QPushButton("¥CNY" if self._currency == "CNY" else "$USD")
        self._curr_btn.clicked.connect(self._toggle_currency)
        self._font_dec = QPushButton("A-")
        self._font_dec.setToolTip("减小字号")
        self._font_dec.clicked.connect(lambda: self._adjust_font(-1))
        self._font_lbl = QLabel(f"{self._font_size}px")
        self._font_lbl.setObjectName("monoMuted")
        self._font_inc = QPushButton("A+")
        self._font_inc.setToolTip("增大字号")
        self._font_inc.clicked.connect(lambda: self._adjust_font(1))
        ctrl.addWidget(self._limit_combo)
        ctrl.addWidget(self._dock_btn)
        ctrl.addWidget(self._theme_btn)
        ctrl.addWidget(self._curr_btn)
        ctrl.addStretch(1)
        ctrl.addWidget(self._font_dec)
        ctrl.addWidget(self._font_lbl)
        ctrl.addWidget(self._font_inc)
        dlay.addLayout(ctrl)

        self._recent_card = QFrame()
        self._recent_card.setObjectName("card")
        rlay = QVBoxLayout(self._recent_card)
        rlay.setContentsMargins(8, 6, 8, 6)
        rlay.setSpacing(4)
        rhdr = QHBoxLayout()
        rhdr.setSpacing(6)
        self._recent_hdr = QLabel("近期会话")
        self._recent_hdr.setObjectName("muted")
        self._follow_btn = QPushButton("⟳ 自动跟随中")
        self._follow_btn.setObjectName("followBtn")
        self._follow_btn.setProperty("following", "true")
        self._follow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._follow_btn.clicked.connect(self._resume_auto_follow)
        rhdr.addWidget(self._recent_hdr)
        rhdr.addStretch(1)
        rhdr.addWidget(self._follow_btn)
        rlay.addLayout(rhdr)

        self._recent_scroll = QScrollArea()
        self._recent_scroll.setObjectName("recentScroll")
        self._recent_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._recent_scroll.setWidgetResizable(True)
        self._recent_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._recent_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._recent_container = QWidget()
        self._recent_container.setObjectName("recentContainer")
        self._recent_list_lay = QVBoxLayout(self._recent_container)
        self._recent_list_lay.setContentsMargins(0, 0, 2, 0)
        self._recent_list_lay.setSpacing(2)
        self._recent_empty = QLabel("暂无近期会话")
        self._recent_empty.setObjectName("monoMuted")
        self._recent_list_lay.addWidget(self._recent_empty)
        self._recent_list_lay.addStretch(1)
        self._recent_scroll.setWidget(self._recent_container)
        rlay.addWidget(self._recent_scroll)
        dlay.addWidget(self._recent_card)

        hero_card = QFrame()
        hero_card.setObjectName("card")
        hlay = QVBoxLayout(hero_card)
        hlay.setContentsMargins(10, 8, 10, 8)
        hlay.setSpacing(5)
        hrow = QHBoxLayout()
        self._hero_num = QLabel("-- / --")
        self._hero_num.setObjectName("hero")
        self._hero_pct = QLabel("0%")
        self._hero_pct.setObjectName("mono")
        hrow.addWidget(self._hero_num)
        hrow.addStretch(1)
        hrow.addWidget(self._hero_pct)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 1000)
        self._hero_sub = QLabel("新输入 0 + 缓存 0 · 命中 0%")
        self._hero_sub.setObjectName("monoMuted")
        hlay.addLayout(hrow)
        hlay.addWidget(self._bar)
        hlay.addWidget(self._hero_sub)
        dlay.addWidget(hero_card)

        cost_card = QFrame()
        cost_card.setObjectName("card")
        clay = QVBoxLayout(cost_card)
        clay.setContentsMargins(10, 8, 10, 8)
        clay.setSpacing(3)
        crow = QHBoxLayout()
        self._cost_total = QLabel("$0.00")
        self._cost_total.setObjectName("mono")
        self._cost_saved = QLabel("缓存省 $0.00")
        self._cost_saved.setObjectName("saved")
        crow.addWidget(self._cost_total)
        crow.addStretch(1)
        crow.addWidget(self._cost_saved)
        self._cost_sub = QLabel("按逐轮模型计价")
        self._cost_sub.setObjectName("monoMuted")
        self._models_lbl = QLabel("")
        self._models_lbl.setObjectName("monoMuted")
        self._models_lbl.setWordWrap(True)
        self._models_lbl.setVisible(False)
        clay.addLayout(crow)
        clay.addWidget(self._cost_sub)
        clay.addWidget(self._models_lbl)
        dlay.addWidget(cost_card)

        turns_card = QFrame()
        turns_card.setObjectName("card")
        tlay = QVBoxLayout(turns_card)
        tlay.setContentsMargins(10, 7, 10, 7)
        tlay.setSpacing(3)
        self._turns_hdr = QLabel("最近轮次")
        self._turns_hdr.setObjectName("muted")
        self._turns_lbl = QLabel("暂无记录")
        self._turns_lbl.setObjectName("monoMuted")
        tlay.addWidget(self._turns_hdr)
        tlay.addWidget(self._turns_lbl)
        dlay.addWidget(turns_card)

        self._codex_card = QFrame()
        self._codex_card.setObjectName("card")
        self._codex_card.setVisible(False)
        cdxlay = QVBoxLayout(self._codex_card)
        cdxlay.setContentsMargins(10, 7, 10, 7)
        cdxlay.setSpacing(3)
        cdxhdr = QHBoxLayout()
        cdxhdr.setSpacing(6)
        self._codex_hdr = QLabel("Codex 委派")
        self._codex_hdr.setObjectName("muted")
        self._codex_badge = QLabel("")
        self._codex_badge.setObjectName("monoMuted")
        cdxhdr.addWidget(self._codex_hdr)
        cdxhdr.addStretch(1)
        cdxhdr.addWidget(self._codex_badge)
        self._codex_sum = QLabel("")
        self._codex_sum.setObjectName("monoMuted")
        self._codex_sum.setWordWrap(True)
        self._codex_models = QLabel("")
        self._codex_models.setObjectName("monoMuted")
        self._codex_models.setWordWrap(True)
        self._codex_models.setVisible(False)
        self._codex_sessions = QLabel("")
        self._codex_sessions.setObjectName("monoMuted")
        cdxlay.addLayout(cdxhdr)
        cdxlay.addWidget(self._codex_sum)
        cdxlay.addWidget(self._codex_models)
        cdxlay.addWidget(self._codex_sessions)
        dlay.addWidget(self._codex_card)

        self._foot = QLabel("")
        self._foot.setObjectName("monoMuted")
        self._foot.setAlignment(Qt.AlignmentFlag.AlignRight)
        dlay.addWidget(self._foot)
        lay.addWidget(self._detail)

    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(_make_tray_icon(status_color(0, self._is_light), self._is_light), self)
        self._tray.setToolTip("AGY Context Meter 悬浮窗")
        menu = QMenu()
        self._tray_menu = menu
        for text, fn in (
            ("显示 / 隐藏", self._toggle_visible),
            ("展开 / 收起明细", self.toggle_expanded),
            ("吸附 AGY 顶栏 / 自由悬浮", self._toggle_dock_mode),
            ("重置顶栏位置", self._reset_dock_position),
            ("切换主题 (自动/浅/深)", self._cycle_theme),
            ("增大字体 (A+)", lambda: self._adjust_font(1)),
            ("减小字体 (A-)", lambda: self._adjust_font(-1)),
            ("切换 USD / CNY", self._toggle_currency),
            ("重置自由悬浮位置", self._reset_position),
        ):
            act = QAction(text, self)
            act.triggered.connect(fn)
            menu.addAction(act)
        menu.addSeparator()
        act_quit = QAction("退出悬浮窗", self)
        act_quit.triggered.connect(QApplication.instance().quit)
        menu.addAction(act_quit)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _setup_ipc(self) -> None:
        self._server = QTcpServer(self)
        if self._server.listen(QHostAddress.SpecialAddress.LocalHost, IPC_PORT):
            self._server.newConnection.connect(self._on_ipc_conn)

    def _on_ipc_conn(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            sock.waitForReadyRead(200)
            msg = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
            sock.close()
            if msg.startswith("SHOW"):
                parts = msg.split(None, 1)
                if msg.startswith("SHOW_PIN") and len(parts) > 1:
                    cid = parts[1].strip()
                    if cid and is_valid_conv_id(cid):
                        self._pinned_conv = cid
                else:
                    # Launching/showing without explicit pin keeps or restores auto-follow.
                    self._pinned_conv = None
                self._user_hidden = False
                self._dock_hidden = False
                if self._dock_mode:
                    self._dock_tick()
                if not self.isVisible():
                    self.show()
                self.raise_()
                self.trigger_poll(force=True)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_visible()

    def _on_user_hide(self) -> None:
        self._user_hidden = True
        self.hide()

    def _toggle_visible(self) -> None:
        if self.isVisible():
            self._user_hidden = True
            self.hide()
        else:
            self._user_hidden = False
            self._dock_hidden = False
            if self._dock_mode:
                self._dock_tick()
            if not self.isVisible():
                self.show()
            self.raise_()
            self.trigger_poll(force=True)

    def _update_dock_button(self) -> None:
        self._dock_btn.setText("📌 顶栏" if self._dock_mode else "❐ 自由")

    def _update_root_margins(self) -> None:
        if self._dock_mode and not self._expanded:
            self._root_lay.setContentsMargins(10, 5, 10, 5)
        else:
            self._root_lay.setContentsMargins(11, 8, 11, 8)

    def _toggle_dock_mode(self) -> None:
        self._dock_mode = not self._dock_mode
        self._dock_hidden = False
        self._update_dock_button()
        self._update_root_margins()
        if self._dock_mode and not self._screenshot_mode:
            self._dock_timer.start()
            self._dock_tick()
        else:
            self._dock_timer.stop()
            self._restore_position()
            if not self._user_hidden:
                self.show()
                self.raise_()
        self._sync_window_bounds()
        self._save_state()

    def _reset_dock_position(self) -> None:
        self._dock_right_offset = DEFAULT_DOCK_RIGHT_OFFSET
        if not self._dock_mode and not self._screenshot_mode:
            self._dock_mode = True
            self._dock_timer.start()
        self._dock_hidden = False
        self._user_hidden = False
        self._update_dock_button()
        self._update_root_margins()
        if self._dock_mode and not self._screenshot_mode:
            self._dock_tick()
        self._save_state()

    def _map_dock_target_to_logical(self, target: DockTarget) -> tuple[int, int, int, int, QScreen | None]:
        screens = QApplication.screens()
        matched: QScreen | None = None
        if target.monitor_name:
            for s in screens:
                if s.name() == target.monitor_name:
                    matched = s
                    break
        if matched is None and screens and target.mon_right > target.mon_left and target.mon_bottom > target.mon_top:
            mon_w = target.mon_right - target.mon_left
            mon_h = target.mon_bottom - target.mon_top
            is_prim = target.mon_left == 0 and target.mon_top == 0
            best_score: float | None = None
            for s in screens:
                dpr = float(s.devicePixelRatio()) or 1.0
                g = s.geometry()
                size_err = abs(round(mon_w / dpr) - g.width()) + abs(round(mon_h / dpr) - g.height())
                prim_pen = 0 if ((g.left() == 0 and g.top() == 0) == is_prim) else 500
                pos_err = abs(target.mon_left / dpr - g.left()) + abs(target.mon_top / dpr - g.top())
                score = size_err * 10.0 + prim_pen + pos_err * 0.1
                if best_score is None or score < best_score:
                    best_score = score
                    matched = s
        if matched is None:
            matched = self.screen() or QApplication.primaryScreen()

        dpr = float(matched.devicePixelRatio()) if matched and matched.devicePixelRatio() > 0 else (
            target.dpi / 96.0 if target.dpi > 0 else 1.0
        )
        if matched is not None and target.mon_right > target.mon_left and target.mon_bottom > target.mon_top:
            sg = matched.geometry()
            left = sg.left() + round((target.left - target.mon_left) / dpr)
            top = sg.top() + round((target.top - target.mon_top) / dpr)
            right = sg.left() + round((target.right - target.mon_left) / dpr)
            bottom = sg.top() + round((target.bottom - target.mon_top) / dpr)
        else:
            left = round(target.left / dpr)
            top = round(target.top / dpr)
            right = round(target.right / dpr)
            bottom = round(target.bottom / dpr)
        return (left, top, right, bottom, matched)

    def _compute_dock_pos(self, target: DockTarget) -> QPoint:
        agy_left, agy_top, agy_right, _agy_bottom, screen = self._map_dock_target_to_logical(target)
        geo = screen.availableGeometry() if screen is not None else None
        top_edge = agy_top
        if target.zoomed and geo is not None:
            top_edge = max(top_edge, geo.top())
        x = agy_right - self._dock_right_offset - self.width()
        min_x = agy_left + 80
        max_x = agy_right - 140 - self.width()
        if min_x <= max_x:
            x = max(min_x, min(x, max_x))
        else:
            x = max(agy_left + 8, agy_right - self.width() - 8)
        y = top_edge + DOCK_TOP_OFFSET
        if geo is not None:
            x = max(geo.left() + 4, min(x, geo.right() - self.width() - 4))
            y = max(geo.top(), min(y, geo.bottom() - self.height() - 4))
        return QPoint(int(x), int(y))

    def _dock_tick(self) -> None:
        if not self._dock_mode or self._screenshot_mode:
            return
        target, should_show = find_agy_window(os.getpid())
        self._last_dock_target = target
        if target is not None and target.title != self._last_agy_title:
            self._last_agy_title = target.title
            if self._pinned_conv is None and not self._user_hidden:
                self.trigger_poll(force=False)
        busy = (
            self._drag_pos is not None
            or self._tray_menu.isVisible()
            or self._limit_combo.view().isVisible()
        )
        if not should_show or target is None:
            if self.isVisible() and not busy:
                self._dock_hidden = True
                self.hide()
            return
        if self._user_hidden:
            return
        if not busy:
            pos = self._compute_dock_pos(target)
            if self.pos() != pos:
                self.move(pos)
        if self._dock_hidden or not self.isVisible():
            self._dock_hidden = False
            self.show()
            self.raise_()

    def _apply_appearance(self) -> None:
        self._is_light = self._resolve_is_light()
        self.setStyleSheet(build_qss(self._is_light, self._font_size))
        theme_labels = {"auto": "◐ 自动", "light": "☀ 浅色", "dark": "☾ 深色"}
        self._theme_btn.setText(theme_labels.get(self._theme_mode, "◐ 自动"))
        self._update_dock_button()
        self._font_lbl.setText(f"{self._font_size}px")
        self._tray.setIcon(_make_tray_icon(status_color(0, self._is_light), self._is_light))
        self._apply_expanded_state()
        if self._last_data:
            self._render(self._last_data)

    def _cycle_theme(self) -> None:
        order = ("auto", "light", "dark")
        self._theme_mode = order[(order.index(self._theme_mode) + 1) % len(order)] if self._theme_mode in order else "auto"
        self._apply_appearance()
        self._save_state()

    def _adjust_font(self, delta: int) -> None:
        new_fs = max(MIN_FONT, min(MAX_FONT, self._font_size + delta))
        if new_fs != self._font_size:
            self._font_size = new_fs
            self._apply_appearance()
            self._save_state()

    def _restore_position(self) -> None:
        x = self._float_pos.x() if self._float_pos is not None else self._state.get("x")
        y = self._float_pos.y() if self._float_pos is not None else self._state.get("y")
        self.adjustSize()
        if isinstance(x, int) and isinstance(y, int):
            screen = QApplication.screenAt(QPoint(x, y)) or self.screen() or QApplication.primaryScreen()
            geo = screen.availableGeometry() if screen else None
            if geo:
                x = max(geo.left(), min(x, geo.right() - self.width()))
                y = max(geo.top(), min(y, geo.bottom() - self.height()))
                self.move(x, y)
                self._float_pos = QPoint(x, y)
                return
        self._reset_position()

    def _reset_position(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        pt = QPoint(geo.right() - self.width() - 22, geo.top() + 52)
        self._float_pos = pt
        if not self._dock_mode:
            self.move(pt)
        self._save_state()

    def _target_width(self) -> int:
        if self._expanded:
            return max(480, int(self._font_size * 34.5))
        return max(350, int(self._font_size * 27.5)) if self._has_codex else max(295, int(self._font_size * 22.5))

    def _sync_window_bounds(self) -> None:
        w = self._target_width()
        if self.width() != w:
            self.setFixedWidth(w)
        self.adjustSize()
        if self._dock_mode and self._last_dock_target is not None and not self._screenshot_mode:
            pos = self._compute_dock_pos(self._last_dock_target)
            if self.pos() != pos:
                self.move(pos)
            return
        screen = QApplication.screenAt(self.frameGeometry().center()) or self.screen() or QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            nx = min(self.x(), geo.right() - self.width() - 8)
            ny = min(self.y(), geo.bottom() - self.height() - 8)
            self.move(max(geo.left() + 8, nx), max(geo.top() + 8, ny))

    def _apply_expanded_state(self) -> None:
        self._detail.setVisible(self._expanded)
        self._toggle_btn.setText("▴" if self._expanded else "▾")
        self._update_root_margins()
        self._sync_window_bounds()

    def toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self._apply_expanded_state()
        self._save_state()
        if self._expanded:
            self.trigger_poll(force=True)

    def _toggle_currency(self) -> None:
        self._currency = "CNY" if self._currency == "USD" else "USD"
        self._curr_btn.setText("¥CNY" if self._currency == "CNY" else "$USD")
        self._save_state()
        if self._last_data:
            self._render(self._last_data)

    def _on_limit_changed(self) -> None:
        self._limit_mode = str(self._limit_combo.currentData() or "auto")
        self._save_state()
        if self._last_data:
            self._render(self._last_data)

    def _on_recent_row_clicked(self, conv_id: str) -> None:
        if not is_valid_conv_id(conv_id):
            return
        self._pinned_conv = conv_id
        self._render_recent_list()
        self.trigger_poll(force=True)

    def _resume_auto_follow(self) -> None:
        if self._pinned_conv is None:
            return
        self._pinned_conv = None
        self._render_recent_list()
        self.trigger_poll(force=True)

    def trigger_poll(self, force: bool = False) -> None:
        if self._theme_mode == "auto":
            now_light = system_is_light()
            if now_light != self._is_light:
                self._apply_appearance()
        if self._polling and not force:
            self._poll_pending = True
            return
        self._poll_pending = False
        self._poll_seq += 1
        self._active_poll_seq = self._poll_seq
        self._polling = True
        now = time.monotonic()
        need_summaries = self._expanded and (
            force or (now - self._last_summary_ts) >= SUMMARY_REFRESH_INTERVAL_SEC
        )
        if need_summaries:
            self._last_summary_ts = now
        active_title = (
            self._last_dock_target.title
            if (self._dock_mode and self._last_dock_target is not None)
            else ""
        )
        QThreadPool.globalInstance().start(
            PollTask(
                self._active_poll_seq,
                self._pinned_conv,
                need_summaries,
                active_title,
                os.getpid(),
                self._signals,
            )
        )

    def _on_poll_done(
        self,
        seq: int,
        convs: list[Any],
        data: dict[str, Any] | None,
        summaries: list[dict[str, Any]] | None,
    ) -> None:
        self._polling = False
        if seq < self._active_poll_seq or data is None:
            if self._poll_pending:
                self.trigger_poll(force=False)
            return
        self._convs = convs
        top_cid = str(data.get("conversationId") or "")
        switched = bool(top_cid and self._last_top_conv and top_cid != self._last_top_conv)
        if top_cid:
            self._last_top_conv = top_cid
        if summaries is not None:
            self._last_summaries = summaries
            self._last_summary_ts = time.monotonic()
        self._render(data)
        if self._poll_pending:
            self.trigger_poll(force=False)
        elif switched and self._expanded and summaries is None:
            self._last_summary_ts = 0.0
            self.trigger_poll(force=False)

    def _render_recent_list(self) -> None:
        active_cid = (
            self._pinned_conv
            or (str(self._last_data.get("conversationId") or "") if self._last_data else "")
            or (self._convs[0].conv_id if self._convs else "")
        )
        following = self._pinned_conv is None
        self._follow_btn.setText("⟳ 自动跟随中" if following else "⟳ 恢复跟随")
        self._follow_btn.setEnabled(not following)
        self._follow_btn.setToolTip(
            "当前自动跟随最近活跃会话" if following else "已锁定所选会话，点击恢复自动跟随"
        )
        f_str = "true" if following else "false"
        if self._follow_btn.property("following") != f_str:
            self._follow_btn.setProperty("following", f_str)
            self._follow_btn.style().unpolish(self._follow_btn)
            self._follow_btn.style().polish(self._follow_btn)

        items = self._last_summaries
        self._recent_hdr.setText(f"近期会话 ({len(items)})" if items else "近期会话")
        self._recent_empty.setVisible(not items)

        while len(self._recent_rows) < len(items):
            row = _RecentSessionRow(self._recent_container)
            row.clicked.connect(self._on_recent_row_clicked)
            self._recent_list_lay.insertWidget(len(self._recent_rows), row)
            self._recent_rows.append(row)

        for idx, row in enumerate(self._recent_rows):
            if idx < len(items):
                item = items[idx]
                row.update_row(
                    item=item,
                    active=(str(item.get("convId") or "") == active_cid),
                    limit_mode=self._limit_mode,
                    currency=self._currency,
                    is_light=self._is_light,
                    font_size=self._font_size,
                )
                row.setVisible(True)
            else:
                row.setVisible(False)

        n = len(items)
        max_h = min(210, max(130, self._font_size * 12))
        row_h = max(24, self._font_size + 12)
        desired_h = min(max_h, max(32, n * row_h + max(0, n - 1) * 2 + 4)) if n > 0 else 28
        if self._recent_scroll.height() != desired_h:
            self._recent_scroll.setFixedHeight(desired_h)

    def _render(self, data: dict[str, Any]) -> None:
        self._last_data = data
        cur = data.get("current") if data.get("found") else None
        cdx = data.get("codex") or {}
        cdx_roots = int(cdx.get("sessionCount") or 0)
        cdx_subs = int(cdx.get("subagentCount") or 0)
        has_codex = (cdx_roots + cdx_subs) > 0
        self._has_codex = has_codex

        title_text = str(data.get("title") or (data.get("conversationId") or "").rsplit("/", 1)[-1][:8] or "")
        tray_lines: list[str] = [title_text or "AGY Context Meter"]

        if cur:
            limit = int(data.get("defaultLimit") or 1_000_000) if self._limit_mode == "auto" else int(self._limit_mode)
            pending_cp = data.get("pendingCompaction")
            measured_cp = (
                int(pending_cp["measuredPostTokens"])
                if (isinstance(pending_cp, dict) and pending_cp.get("measuredPostTokens") is not None)
                else None
            )
            pin_prefix = "📌 " if self._pinned_conv else ""
            tot = data["totals"]
            cost = tot["cost"]
            cost_str = fmt_cost(cost["totalUsd"], self._currency)
            ok_col = "#1e8e4e" if self._is_light else "#4ade80"

            if isinstance(pending_cp, dict) and measured_cp is None:
                pre_ctx = int(pending_cp.get("preContextTokens") or cur["contextTokens"])
                sum_out = int(pending_cp.get("summaryOutputTokens") or 0)
                self._dot.setStyleSheet(f"color: {ok_col}; font-size: {max(10, self._font_size - 2)}px;")
                self._pill_ctx.setText(f"{pin_prefix}✂ 已压缩")
                self._pill_pct.setText("待确认")
                self._pill_pct.setStyleSheet(f"color: {ok_col};")
                self._pill_cost.setText(cost_str)
                tray_lines.append(f"刚执行 /compact（原 {fmt_tok(pre_ctx)}，摘要 {fmt_tok(sum_out)} tok），下轮更新精确值 · {cost_str}")

                self._hero_num.setText("已压缩 · 待下轮确认")
                self._hero_pct.setText("✂")
                self._hero_pct.setStyleSheet(f"color: {ok_col}; font-size: {self._font_size + 2}px;")
                self._bar.setValue(0)
                self._bar.setStyleSheet(f"QProgressBar::chunk {{ border-radius: 3px; background-color: {ok_col}; }}")
                self._hero_sub.setText(
                    f"原 {fmt_tok(pre_ctx)} · 摘要 {fmt_tok(sum_out)} tok · 发下条消息后刷新精确值"
                )
            else:
                ctx = measured_cp if measured_cp is not None else cur["contextTokens"]
                pct = min(100.0, (ctx / limit) * 100.0) if limit > 0 else 0.0
                col = status_color(pct, self._is_light)
                cp_prefix = "✂ " if measured_cp is not None else ""

                self._dot.setStyleSheet(f"color: {col}; font-size: {max(10, self._font_size - 2)}px;")
                self._pill_ctx.setText(f"{pin_prefix}{cp_prefix}{fmt_tok(ctx)}/{fmt_tok(limit)}")
                self._pill_pct.setText(f"{pct:.1f}%")
                self._pill_pct.setStyleSheet(f"color: {col};")
                self._pill_cost.setText(cost_str)
                tray_lines.append(f"Context: {cp_prefix}{fmt_tok(ctx)}/{fmt_tok(limit)} ({pct:.1f}%) · {cost_str}")

                self._hero_num.setText(f"{cp_prefix}{fmt_tok(ctx)} / {fmt_tok(limit)}")
                self._hero_pct.setText(f"{pct:.1f}%")
                self._hero_pct.setStyleSheet(f"color: {col}; font-size: {self._font_size + 2}px;")
                self._bar.setValue(int(round(pct * 10)))
                self._bar.setStyleSheet(f"QProgressBar::chunk {{ border-radius: 3px; background-color: {col}; }}")
                if measured_cp is not None and isinstance(pending_cp, dict):
                    pre_ctx = int(pending_cp.get("preContextTokens") or cur["contextTokens"])
                    sum_out = int(pending_cp.get("summaryOutputTokens") or 0)
                    self._hero_sub.setText(
                        f"已压缩（原 {fmt_tok(pre_ctx)} → 实测 {fmt_tok(ctx)} · 摘要 {fmt_tok(sum_out)} tok）"
                    )
                else:
                    self._hero_sub.setText(
                        f"新输入 {fmt_tok(cur['inputTokens'])} + 缓存 {fmt_tok(cur['cacheReadTokens'])} · 命中 {cur['cacheHitPct']:.1f}%"
                    )

            self._cost_total.setText(f"API {cost_str}  (本轮 {fmt_cost(cur['costUsd'], self._currency)})")
            self._cost_saved.setText(f"缓存省 {fmt_cost(cost['cacheSavedUsd'], self._currency)}")
            by_model = tot.get("byModel") or []
            if len(by_model) > 1:
                self._cost_sub.setText(f"本会话切换 {len(by_model)} 个模型 · 已逐轮计价")
                lines = [f"{m['model']}: {m['calls']}轮 · {fmt_cost(m['costUsd'], self._currency)}" for m in by_model]
                self._models_lbl.setText("\n".join(lines))
                self._models_lbl.setVisible(True)
            else:
                pr = data.get("pricing") or {}
                self._cost_sub.setText(f"{data.get('model') or '-'} · {pr.get('label', '')}")
                self._models_lbl.setVisible(False)

            turns = data.get("turns") or []
            multi = len(by_model) > 1
            self._turns_hdr.setText(f"最近轮次 (共 {len(turns)} 轮 · 压缩 {tot['compactionCount']} 次)")
            recent_lines = []
            for t in reversed(turns[-6:]):
                d = f"+{fmt_tok(t['delta'])}" if t["delta"] >= 0 else fmt_tok(t["delta"])
                m_tag = f" {short_model(t['model'])}" if multi else ""
                c_tag = " ✂" if t["compacted"] else ""
                recent_lines.append(
                    f"#{t['step']:<3}{c_tag}{m_tag}  {fmt_tok(t['contextTokens']):>6} ({d:>6})  {t['cacheHitPct']:>3.0f}%  {fmt_cost(t['costUsd'], self._currency)}"
                )
            self._turns_lbl.setText("\n".join(recent_lines) if recent_lines else "暂无记录")
        else:
            muted_col = "#5d676f" if self._is_light else "#9aa0a6"
            self._dot.setStyleSheet(f"color: {muted_col}; font-size: {max(10, self._font_size - 2)}px;")
            self._pill_ctx.setText("暂无 Gemini 轮次" if has_codex else "无会话记录")
            self._pill_pct.setText("--")
            self._pill_pct.setStyleSheet(f"color: {muted_col};")
            self._pill_cost.setText("")
            self._hero_num.setText("-- / --")
            self._hero_pct.setText("--")
            self._hero_pct.setStyleSheet(f"color: {muted_col}; font-size: {self._font_size + 2}px;")
            self._bar.setValue(0)
            self._bar.setStyleSheet(f"QProgressBar::chunk {{ border-radius: 3px; background-color: {muted_col}; }}")
            self._hero_sub.setText("暂无 Gemini 轮次")
            self._cost_total.setText("--")
            self._cost_saved.setText("")
            self._cost_sub.setText("暂无 Gemini 轮次")
            self._models_lbl.setText("")
            self._models_lbl.setVisible(False)
            self._turns_hdr.setText("最近轮次")
            self._turns_lbl.setText("暂无 Gemini 轮次")
            tray_lines.append("暂无 Gemini 轮次")

        if has_codex:
            cdx_run = int(cdx.get("runningCount") or 0)
            cdx_calls = int(cdx.get("totalCalls") or 0)
            cdx_tot = cdx.get("totals") or {}
            cdx_total_sess = cdx_roots + cdx_subs
            if cdx_run > 0:
                self._pill_codex.setText(f"⚡Cdx {cdx_run}/{cdx_total_sess}")
                _repolish(self._pill_codex, "saved")
            else:
                self._pill_codex.setText(f"Cdx {cdx_roots}+{cdx_subs}" if cdx_subs > 0 else f"Cdx {cdx_roots}次")
                _repolish(self._pill_codex, "monoMuted")
            self._pill_codex.setVisible(True)

            sub_part = f"+{cdx_subs}子" if cdx_subs > 0 else ""
            self._codex_hdr.setText(f"Codex 委派 · {cdx_roots}次{sub_part} · {cdx_calls}轮")
            if cdx_run > 0:
                self._codex_badge.setText(f"● {cdx_run}运行中")
                _repolish(self._codex_badge, "saved")
            elif int(cdx_tot.get("pricedSessionCount") or 0) > 0:
                ref_str = fmt_cost(float(cdx_tot.get("knownCostUsd") or 0.0), self._currency)
                extra = " (部分)" if int(cdx_tot.get("unpricedSessionCount") or 0) > 0 else ""
                self._codex_badge.setText(f"参考 {ref_str}{extra}")
                _repolish(self._codex_badge, "monoMuted")
            else:
                self._codex_badge.setText("订阅/无公开单价")
                _repolish(self._codex_badge, "monoMuted")

            self._codex_sum.setText(
                f"新入 {fmt_tok(cdx_tot.get('inputTokens', 0))} · 缓存 {fmt_tok(cdx_tot.get('cachedInputTokens', 0))} "
                f"({float(cdx_tot.get('overallCacheHitPct') or 0.0):.0f}%) · 输出 {fmt_tok(cdx_tot.get('outputTokens', 0))} "
                f"(思 {fmt_tok(cdx_tot.get('reasoningTokens', 0))})"
            )

            cdx_models = cdx.get("byModel") or []
            if cdx_models:
                mlines = []
                for m in cdx_models:
                    mlbl = short_codex_model(m.get("model", ""), m.get("effort", ""))
                    ms, msub = int(m.get("sessions") or 0), int(m.get("subagents") or 0)
                    cnt_s = f"{ms}+{msub}子" if msub > 0 else f"{ms}次"
                    c_part = f" · {fmt_cost(float(m['costUsd']), self._currency)}" if m.get("pricingKnown") and m.get("costUsd") is not None else ""
                    mlines.append(
                        f"{mlbl}: {cnt_s} · {m.get('calls', 0)}轮 · 新{fmt_tok(m.get('inputTokens', 0))}/出{fmt_tok(m.get('outputTokens', 0))}{c_part}"
                    )
                self._codex_models.setText("\n".join(mlines))
                self._codex_models.setVisible(True)
            else:
                self._codex_models.setVisible(False)

            all_sessions = cdx.get("sessions") or []
            expanded_w = max(480, int(self._font_size * 34.5))
            max_px = max(240, expanded_w - 48)
            fm = QFontMetrics(self._codex_sessions.font())
            slines = []
            for s in all_sessions[:6]:
                st_ch = "●" if s.get("status") == "running" else ("✓" if s.get("status") == "completed" else "–")
                depth = int(s.get("depth") or 0)
                m_s = short_codex_model(s.get("model", ""), s.get("effort", ""))
                calls_n = int(s.get("calls") or 0)
                ctx_s = fmt_tok(s.get("lastContextTokens", 0))
                io_s = f"{fmt_tok(s.get('inputTokens', 0))}/{fmt_tok(s.get('outputTokens', 0))}"
                t_s = _local_hhmm(str(s.get("startedAt") or s.get("updatedAt") or ""))
                if depth > 0:
                    nick = str(s.get("subagentNickname") or s.get("title") or s.get("sessionId", "")[:8])
                    nick_col = _pad_cols(_trunc_cols(nick, 10), 10)
                    row_txt = f"↳ {st_ch} {nick_col} {m_s} {calls_n}轮 {ctx_s} {io_s} {t_s}"
                else:
                    title_s = str(s.get("title") or "").strip()
                    head = f"{st_ch} {m_s} {calls_n}轮 {ctx_s} {io_s} {t_s}"
                    row_txt = f"{head} {title_s}" if title_s else head
                slines.append(fm.elidedText(row_txt, Qt.TextElideMode.ElideRight, max_px))
            self._codex_sessions.setText("\n".join(slines))

            tip_lines = []
            for s in all_sessions[:20]:
                depth = int(s.get("depth") or 0)
                indent = "  " * depth + ("↳ " if depth > 0 else "")
                nick = str(s.get("subagentNickname") or "")
                title_full = str(s.get("title") or "")
                label = f"{nick}: {title_full}" if (nick and title_full and nick not in title_full) else (title_full or nick or s.get("sessionId", "")[:8])
                m_s = short_codex_model(s.get("model", ""), s.get("effort", ""))
                tip_lines.append(
                    f"{indent}[{s.get('status', '')}] {label} | {m_s} · {s.get('calls', 0)}轮 · "
                    f"新{fmt_tok(s.get('inputTokens', 0))}/出{fmt_tok(s.get('outputTokens', 0))} | {s.get('sessionId', '')}"
                )
            self._codex_sessions.setToolTip("\n".join(tip_lines))
            self._codex_card.setVisible(True)
            tray_lines.append(
                f"Codex: {cdx_roots}次{sub_part} · {cdx_calls}轮 · 新入 {fmt_tok(cdx_tot.get('inputTokens', 0))} / 输出 {fmt_tok(cdx_tot.get('outputTokens', 0))}"
            )
        else:
            self._pill_codex.setVisible(False)
            self._codex_card.setVisible(False)
            self._codex_sessions.setToolTip("")

        self._tray.setToolTip("\n".join(tray_lines))
        mode_tag = "自动跟随" if not self._pinned_conv else "已锁定"
        updated = str(data.get("updatedAt") or "--:--:--")
        self._foot.setText(f"{mode_tag} · {(title_text or '无会话')[:16]} · {updated}")
        if self._expanded:
            self._render_recent_list()
        self._sync_window_bounds()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            gpos = e.globalPosition().toPoint()
            self._drag_pos = gpos - self.frameGeometry().topLeft()
            self._drag_start_gx = gpos.x()
            self._drag_start_offset = self._dock_right_offset
            self._drag_moved = False
            e.accept()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_pos is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            gpos = e.globalPosition().toPoint()
            if self._dock_mode and self._last_dock_target is not None:
                dx = gpos.x() - self._drag_start_gx
                if abs(dx) > 4:
                    self._drag_moved = True
                agy_left, _, agy_right, _, _ = self._map_dock_target_to_logical(self._last_dock_target)
                agy_width = max(480, agy_right - agy_left)
                max_off = max(200, agy_width - self.width() - 60)
                self._dock_right_offset = int(max(140, min(max_off, self._drag_start_offset - dx)))
                self.move(self._compute_dock_pos(self._last_dock_target))
            else:
                target = gpos - self._drag_pos
                if (target - self.pos()).manhattanLength() > 4:
                    self._drag_moved = True
                self.move(target)
            e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            moved = self._drag_moved
            self._drag_pos = None
            if moved:
                if not self._dock_mode:
                    self._float_pos = self.pos()
                self._save_state()
            elif e.position().y() <= self._font_size + 24:
                self.toggle_expanded()
            e.accept()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--conv", default="")
    parser.add_argument("--pin", action="store_true", help="Lock overlay to --conv instead of auto-following")
    parser.add_argument("--screenshot", default="")
    parser.add_argument("--expanded", action="store_true")
    parser.add_argument("--theme", choices=("auto", "light", "dark"), default="")
    parser.add_argument("--font-size", type=int, default=0)
    args = parser.parse_args()

    if not args.screenshot and _try_notify_existing(args.conv, pin=args.pin):
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = ContextOverlay(initial_conv=args.conv, pin_initial=args.pin, screenshot_mode=bool(args.screenshot))
    if args.theme:
        win._theme_mode = args.theme
    if args.font_size:
        win._font_size = max(MIN_FONT, min(MAX_FONT, args.font_size))
    if args.screenshot:
        win._dock_mode = False
        win._expanded = args.expanded
        win._apply_appearance()
        convs = list_recent_conversations(15)
        target = args.conv or (convs[0].conv_id if convs else "")
        data = analyze_transcript(target) if target else {"found": False, "turns": []}
        summaries = summarize_recent_conversations(convs, limit=RECENT_SUMMARY_LIMIT) if args.expanded else None
        win._active_poll_seq += 1
        win._on_poll_done(win._active_poll_seq, convs, data, summaries)
        win.show()
        app.processEvents()
        win.adjustSize()
        app.processEvents()
        win.grab().save(args.screenshot)
        win._tray.hide()
        return 0

    if win._dock_mode:
        win._dock_tick()
    else:
        win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
