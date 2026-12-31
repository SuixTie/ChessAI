"""Full-featured Settings window (8 sections, draft/apply workflow)."""
from __future__ import annotations

import logging
import os
import platform
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QShortcut, QKeySequence, QDesktopServices, QFont, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.controller import AppController
from app.paths import APP_VERSION, data_dir, logs_dir
from app.settings import (
    DIFFICULTY_PRESETS,
    MAX_CPU_THREADS,
    AppSettings,
    apply_preset,
    detect_preset_for_engine,
    sanitize_settings,
)
from core.game_state import EngineStatus
from engine.engine_settings import describe_difficulty
from engine.stockfish_manager import find_engine, probe_engine
from ui.calibration_dialog import CalibrationDialog
from ui.dialogs import MessageDialog
from ui.frameless import FramelessWindow
from ui.icons import icon, icon_pixmap
from ui.styles.theme import ACCENTS, make_transparent, qc, theme_manager, tokens
from ui.widgets.analysis_panel import AnalysisCard
from ui.widgets.controls import (
    AccentPicker,
    ElidedLabel,
    GlassCard,
    GlassComboBox,
    InsetPanel,
    SegmentedControl,
    StepperSpinBox,
    ToggleSwitch,
    hline,
)
from ui.widgets.titlebar import TitleBar
from vision.screen_capture import CaptureError, list_monitors

log = logging.getLogger(__name__)

PAGES = [
    ("general", "General", "Startup, tray behaviour and quick shortcuts.", "layers"),
    ("engine", "Engine", "Stockfish installation, UCI options and resource limits.", "cpu"),
    ("difficulty", "Difficulty", "Choose how strong Stockfish should play — no chess theory required.", "crown"),
    ("move_behavior", "Move Behavior", "Modes, confirmation, timing and allowed mouse automation.", "move"),
    ("capture", "Screen Capture", "Monitor, board region and how often the screen is scanned.", "scan"),
    ("recognition", "Board Recognition", "Orientation, confidence thresholds and template calibration.", "target"),
    ("appearance", "Appearance", "Theme, accent colour and board styling.", "sun"),
    ("advanced", "Advanced", "Logging, diagnostics, engine recovery and maintenance.", "settings"),
]


class SettingsWindow(FramelessWindow):
    applied = Signal(object)

    def __init__(self, controller: AppController, main_window=None, parent: QWidget | None = None) -> None:
        super().__init__(parent, dialog=True, resizable=False, radius=26.0, outer_shadow=18, titlebar_height=64)
        self.controller = controller
        self._main_window = main_window
        self._draft: AppSettings = controller.settings.copy()
        self._current_page = 0
        self._nav_buttons: list[tuple[QPushButton, str, str]] = []
        self._page_keys: list[str] = []
        self._monitors_cache: list = []
        self._updating = False

        # Widget references refreshed on every page rebuild.
        self._path_edit: QLineEdit | None = None
        self._engine_info: QLabel | None = None
        self._engine_info_role = "secondary"
        self._download_btn: QPushButton | None = None
        self._cancel_download_btn: QPushButton | None = None
        self._download_progress: QProgressBar | None = None
        self._download_status: QLabel | None = None
        self._preset_buttons: dict[str, QPushButton] = {}
        self._difficulty_summary: QLabel | None = None
        self._difficulty_summary_role = "secondary"
        self._skill_stepper: StepperSpinBox | None = None
        self._elo_toggle: ToggleSwitch | None = None
        self._elo_stepper: StepperSpinBox | None = None
        self._depth_stepper: StepperSpinBox | None = None
        self._time_stepper: StepperSpinBox | None = None
        self._var_stepper: StepperSpinBox | None = None
        self._monitor_combo: GlassComboBox | None = None
        self._region_label: ElidedLabel | None = None
        self._region_clear_btn: QPushButton | None = None
        self._fps_stepper: StepperSpinBox | None = None
        self._auto_update_toggle: ToggleSwitch | None = None
        self._calibration_summary: ElidedLabel | None = None
        self._orientation_control: GlassComboBox | None = None
        self._fps_note: QLabel | None = None

        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setFixedSize(1152, 724)
        self._build_shell()
        self._build_pages()
        self._set_page(0, force=True)

        # Transient notifications from the controller appear in the footer strip.
        self._footer_timer = QTimer(self)
        self._footer_timer.setSingleShot(True)
        self._footer_timer.timeout.connect(self._restore_footer_msg)

        # Live update from background engine download and engine state.
        self.controller.state.toast.connect(self._on_state_toast)
        self.controller.state.engineStatusChanged.connect(self._on_engine_status_changed)
        self.controller.state.engineDownloadFinished.connect(self._on_download_finished)
        theme_manager.changed.connect(self._refresh_nav_icons)
        self._refresh_nav_icons()
        self._on_engine_status_changed(self.controller.state.engine_status)

    # ------------------------------------------------------------------- shell
    def _build_shell(self) -> None:
        self.header = TitleBar(self, show_pills=False)
        self.header.title_label.setText("Settings")
        self.header.subtitle_label.setText("Preferences, engine & board recognition")
        self.header.settings_btn.hide()
        self.header.theme_btn.hide()
        self.header.min_btn.hide()
        self.header.max_btn.hide()
        self.header.close_btn.setToolTip("Close settings")
        self.header.close_btn.clicked.connect(self.close)
        self.root_layout.addWidget(self.header)

        body = make_transparent(QWidget())
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(14, 2, 14, 14)
        body_lay.setSpacing(14)
        self.root_layout.addWidget(body, 1)

        # Sidebar -------------------------------------------------------------
        self.sidebar = GlassCard(radius=20, padding=12, spacing=3, shadow=False)
        self.sidebar.setFixedWidth(238)
        body_lay.addWidget(self.sidebar)
        eyebrow = QLabel("PREFERENCES")
        eyebrow.setProperty("role", "eyebrow")
        self.sidebar.body.addWidget(eyebrow)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a setting  Ctrl+F")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Find a setting")
        self.search.textChanged.connect(self._filter_pages)
        self.sidebar.body.addWidget(self.search)
        self.no_matches = QLabel("No matching settings")
        self.no_matches.setProperty("role", "secondary")
        self.no_matches.hide()
        self.sidebar.body.addWidget(self.no_matches)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self.search.setFocus)
        self.sidebar.body.addSpacing(4)
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        for index, (key, title, _desc, icon_name) in enumerate(PAGES):
            btn = QPushButton(f"  {title}")
            btn.setProperty("variant", "nav")
            btn.setCheckable(True)
            btn.setFixedHeight(40)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIconSize(QSize(17, 17))
            btn.clicked.connect(lambda _=False, i=index: self._set_page(i))
            self._nav_group.addButton(btn, index)
            self._nav_buttons.append((btn, icon_name, key))
            self.sidebar.body.addWidget(btn)
        self.sidebar.body.addStretch(1)
        divider = hline()
        self.sidebar.body.addWidget(divider)
        ver = QLabel(f"ChessAI {APP_VERSION}")
        ver.setProperty("role", "tertiary")
        self.sidebar.body.addWidget(ver)
        note = QLabel("JSON settings · stored per user")
        note.setProperty("role", "tertiary")
        note.setWordWrap(True)
        self.sidebar.body.addWidget(note)

        # Main column ---------------------------------------------------------
        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(8)
        body_lay.addLayout(main_col, 1)

        self.page_card = GlassCard(radius=22, padding=18, spacing=10, shadow=False)
        self.page_card.body.setContentsMargins(22, 16, 22, 10)
        self.page_title = QLabel("General")
        self.page_title.setProperty("role", "pagetitle")
        self.page_desc = QLabel("")
        self.page_desc.setProperty("role", "pagedesc")
        self.page_desc.setWordWrap(True)
        self.page_card.body.addWidget(self.page_title)
        self.page_card.body.addWidget(self.page_desc)
        self.page_card.body.addWidget(hline())
        self.stack = QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self.page_card.body.addWidget(self.stack, 1)
        main_col.addWidget(self.page_card, 1)

        footer = make_transparent(QWidget())
        footer.setFixedHeight(44)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(2, 0, 2, 0)
        fl.setSpacing(8)
        self.restore_btn = QPushButton("Restore Defaults")
        self.restore_btn.setProperty("variant", "ghost")
        self.restore_btn.setIcon(QIcon(icon_pixmap("refresh", controller_color("secondary"), 15)))
        self.restore_btn.setIconSize(QSize(15, 15))
        self.restore_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore_btn.clicked.connect(self._restore_defaults)
        fl.addWidget(self.restore_btn)
        fl.addStretch(1)
        self._footer_base = "Changes apply after pressing Apply"
        self.footer_msg = QLabel(self._footer_base)
        self.footer_msg.setProperty("role", "secondary")
        self.footer_msg.setMinimumWidth(0)
        self.footer_msg.setMaximumWidth(520)
        fl.addWidget(self.footer_msg)
        fl.addSpacing(8)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setProperty("variant", "secondary")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.close)
        fl.addWidget(self.cancel_btn)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setProperty("variant", "primary")
        self.apply_btn.setIcon(QIcon(icon_pixmap("check", tokens().accent_fg, 15)))
        self.apply_btn.setIconSize(QSize(15, 15))
        self.apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._apply)
        fl.addWidget(self.apply_btn)
        main_col.addWidget(footer)
        self.restore_btn.setIcon(QIcon(icon_pixmap("refresh", tokens().palette.text_secondary, 15)))
        self.apply_btn.setIcon(QIcon(icon_pixmap("check", tokens().accent_fg, 15)))

    def _filter_pages(self, text: str) -> None:
        query = text.strip().casefold()
        matches = []
        for i, (button, _, _) in enumerate(self._nav_buttons):
            content = self.stack.widget(i).widget()
            labels = content.findChildren(QLabel)
            hit = next((label for label in labels if query in label.text().casefold()), None)
            visible = not query or query in button.text().casefold() or hit is not None
            button.setVisible(visible)
            if visible:
                matches.append(i)
                if query and hit is not None:
                    self.stack.widget(i).ensureWidgetVisible(hit, 8, 30)
        self.no_matches.setVisible(not matches)
        if matches and self._current_page not in matches:
            self._set_page(matches[0])

    def _refresh_nav_icons(self) -> None:
        t = tokens()
        for i, (btn, icon_name, _key) in enumerate(self._nav_buttons):
            active = i == self._current_page
            color = t.accent if active else t.palette.text_secondary
            if active and t.is_dark and t.accent_name not in ("blue", "violet"):
                color = t.accent
            btn.setIcon(icon(icon_name, color, 17))
        self.apply_btn.setIcon(QIcon(icon_pixmap("check", t.accent_fg, 15)))
        self.restore_btn.setIcon(QIcon(icon_pixmap("refresh", t.palette.text_secondary, 15)))

    def show_page(self, key: str = "general") -> None:
        self.search.clear()
        if key in self._page_keys:
            self._set_page(self._page_keys.index(key))
        self.show()
        self.raise_()
        self.activateWindow()

    def _set_page(self, index: int, force: bool = False) -> None:
        if index < 0 or index >= len(self._page_keys):
            return
        if index == self._current_page and not force:
            self._nav_buttons[index][0].setChecked(True)
            return
        self._current_page = index
        self._nav_buttons[index][0].setChecked(True)
        self.stack.setCurrentIndex(index)
        _key, title, desc, _icon = PAGES[[p[0] for p in PAGES].index(self._page_keys[index])]
        self.page_title.setText(title)
        self.page_desc.setText(desc)
        self._refresh_nav_icons()

    def _dirty(self, text: str = "Unsaved changes — press Apply to save") -> None:
        self._set_footer(text)

    def _set_footer(self, text: str) -> None:
        """Update the persistent footer hint (kept under any transient message)."""
        self._footer_base = text
        if not getattr(self, "_footer_timer", None) or not self._footer_timer.isActive():
            self.footer_msg.setText(text)
            self.footer_msg.setToolTip("")

    def _on_state_toast(self, level: str, message: str) -> None:
        """Show controller notifications inline in the footer (never over content)."""
        if not message:
            return
        t = tokens()
        p = t.palette
        lvl = (level or "info").lower()
        color = {
            "success": p.success, "ok": p.success,
            "warning": p.warning, "warn": p.warning,
            "error": p.danger, "danger": p.danger,
        }.get(lvl, t.accent)
        fm = self.footer_msg.fontMetrics()
        self.footer_msg.setText(fm.elidedText(message, Qt.TextElideMode.ElideRight, max(120, self.footer_msg.maximumWidth() - 8)))
        self.footer_msg.setToolTip(message)
        self.footer_msg.setStyleSheet(f"color: {qc(color)}; font-weight: 600;")
        duration = max(2600, min(7000, 1500 + 55 * len(message)))
        self._footer_timer.start(int(duration))

    def _restore_footer_msg(self) -> None:
        self.footer_msg.setStyleSheet("")
        self.footer_msg.setText(self._footer_base)
        self.footer_msg.setToolTip("")

    # -------------------------------------------------------------- UI helpers
    def _make_scroll(self, content: QWidget) -> QScrollArea:
        content.setObjectName("pageContent")
        content.setStyleSheet("QWidget#pageContent { background: transparent; }")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.setWidget(content)
        return scroll

    def _new_page(self) -> tuple[QWidget, QVBoxLayout]:
        content = make_transparent(QWidget())
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 4, 6, 6)
        lay.setSpacing(12)
        return content, lay

    def _section(self, page_lay: QVBoxLayout, title: str, subtitle: str = "") -> tuple[InsetPanel, QVBoxLayout]:
        panel = InsetPanel()
        v = QVBoxLayout(panel)
        v.setContentsMargins(14, 11, 14, 12)
        v.setSpacing(9)
        head = QVBoxLayout()
        head.setSpacing(2)
        t = QLabel(title)
        t.setProperty("role", "subheading")
        head.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setProperty("role", "secondary")
            s.setWordWrap(True)
            head.addWidget(s)
        v.addLayout(head)
        page_lay.addWidget(panel)
        return panel, v

    def _row(self, sec_lay: QVBoxLayout, title: str, desc: str, control=None, first: bool = False) -> None:
        if not first:
            sec_lay.addWidget(hline())
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(2)
        tl = QLabel(title)
        tl.setProperty("role", "rowtitle")
        tl.setWordWrap(True)
        left.addWidget(tl)
        if desc:
            dl = QLabel(desc)
            dl.setProperty("role", "secondary")
            dl.setWordWrap(True)
            dl.setMaximumWidth(470)
            left.addWidget(dl)
        row.addLayout(left, 1)
        if isinstance(control, QWidget):
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif isinstance(control, QLayout):
            row.addLayout(control, 0)
        sec_lay.addLayout(row)

    def _toggle(self, checked: bool, callback, enabled: bool = True) -> ToggleSwitch:
        sw = ToggleSwitch(checked)
        sw.setEnabled(enabled)
        def _changed(value: bool):
            if self._updating:
                return
            callback(value)
            self._dirty()
        sw.toggled.connect(_changed)
        return sw

    def _combo(self, options: list[tuple[str, object]], value, callback) -> GlassComboBox:
        cb = GlassComboBox()
        cb.set_options(options, value)
        cb.setMinimumWidth(190 if max(len(lbl) for lbl, _ in options) < 22 else 220)
        def _changed(_index: int):
            if self._updating:
                return
            callback(cb.value())
            self._dirty()
        cb.currentIndexChanged.connect(_changed)
        return cb

    def _stepper(self, lo: float, hi: float, step: float, decimals: int, suffix: str, value: float, callback, width: int = 142) -> StepperSpinBox:
        sp = StepperSpinBox(lo, hi, step, decimals, suffix, value, width=width)
        def _changed(v: float):
            if self._updating:
                return
            callback(v)
            self._dirty()
        sp.valueChanged.connect(_changed)
        return sp

    def _mini_button(self, text: str, icon_name: str, variant: str = "secondary", callback=None) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("variant", variant)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setIconSize(QSize(14, 14))
        color = tokens().accent_fg if variant == "primary" else (tokens().palette.text if variant == "secondary" else tokens().palette.text_secondary)
        btn.setIcon(QIcon(icon_pixmap(icon_name, color, 14)))
        if callback is not None:
            btn.clicked.connect(callback)
        return btn

    def _set_label_role(self, lbl: QLabel | None, text: str, role: str) -> None:
        if lbl is None:
            return
        lbl.setText(text)
        lbl.setProperty("role", role)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)
        lbl.update()

    # ------------------------------------------------------------------- pages
    def _build_pages(self) -> None:
        self._reset_widget_refs()
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()
        self.search.clear()
        self._page_keys = []
        builders = {
            "general": self._build_general,
            "engine": self._build_engine,
            "difficulty": self._build_difficulty,
            "move_behavior": self._build_move_behavior,
            "capture": self._build_capture,
            "recognition": self._build_recognition,
            "appearance": self._build_appearance,
            "advanced": self._build_advanced,
        }
        for key, _title, _desc, _icon_name in PAGES:
            content, lay = self._new_page()
            builders[key](lay)
            lay.addStretch(1)
            scroll = self._make_scroll(content)
            self.stack.addWidget(scroll)
            self._page_keys.append(key)
        self._refresh_updated_widgets()

    def _reset_widget_refs(self) -> None:
        self._path_edit = None
        self._engine_info = None
        self._download_btn = None
        self._cancel_download_btn = None
        self._download_progress = None
        self._download_status = None
        self._preset_buttons = {}
        self._difficulty_summary = None
        self._skill_stepper = None
        self._elo_toggle = None
        self._elo_stepper = None
        self._depth_stepper = None
        self._time_stepper = None
        self._var_stepper = None
        self._monitor_combo = None
        self._region_label = None
        self._region_clear_btn = None
        self._fps_stepper = None
        self._auto_update_toggle = None
        self._calibration_summary = None
        self._orientation_control = None
        self._fps_note = None

    def _refresh_updated_widgets(self) -> None:
        """Called after building pages to sync stateful widgets (download, summary)."""
        self._on_engine_status_changed(self.controller.state.engine_status)
        self._refresh_difficulty_view()
        self._refresh_capture_region()
        self._refresh_calibration_summary()

    # ---- General -----------------------------------------------------------
    def _build_general(self, lay: QVBoxLayout) -> None:
        g = self._draft.general
        _, sec = self._section(lay, "Startup & window", "How ChessAI behaves when it starts and when its window is hidden.")
        self._row(sec, "Start minimized", "Launch ChessAI minimized to the Windows taskbar.", self._toggle(g.start_minimized, lambda v: setattr(g, "start_minimized", v)), first=True)
        self._row(sec, "Minimize to system tray", "Minimizing hides the window into the notification area so tracking can continue.", self._toggle(g.minimize_to_tray, lambda v: setattr(g, "minimize_to_tray", v)))
        self._row(sec, "Close to system tray", "The window close button hides ChessAI instead of quitting. Use the tray menu to exit.", self._toggle(g.close_to_tray, lambda v: setattr(g, "close_to_tray", v)))

        _, sec2 = self._section(lay, "Data & storage", "All preferences, calibration samples, logs and the downloaded engine are stored per Windows user.")
        path_box = QVBoxLayout()
        path_box.setSpacing(5)
        path_label = ElidedLabel(str(data_dir()), "mono")
        path_label.setMinimumWidth(430)
        path_box.addWidget(path_label)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addWidget(self._mini_button("Open data folder", "folder", "secondary", lambda: self._open_folder(data_dir())))
        btns.addWidget(self._mini_button("Open logs", "file", "secondary", lambda: self._open_folder(logs_dir())))
        path_box.addLayout(btns)
        self._row(sec2, "Application data", "settings.json, calibration/, engine/ and logs/ live here.", path_box)
        self._row(sec2, "Reset everything", "To return every setting to its default value use “Restore Defaults” at the bottom of this window.")

    def _open_folder(self, path: Path) -> None:
        try:
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception as exc:
            MessageDialog.show_message(self, "Cannot open folder", str(exc), "warning", [("ok", "OK", "primary")])

    # ---- Engine ------------------------------------------------------------
    def _build_engine(self, lay: QVBoxLayout) -> None:
        e = self._draft.engine
        _, sec = self._section(lay, "Stockfish executable", "ChessAI runs Stockfish locally over the UCI protocol in its own worker process.")
        path_box = QVBoxLayout()
        path_box.setSpacing(6)
        self._path_edit = QLineEdit()
        self._path_edit.setReadOnly(True)
        self._path_edit.setProperty("role", "path")
        self._path_edit.setMinimumWidth(420)
        self._path_edit.setToolTip("Path to the Stockfish executable used by ChessAI")
        path_box.addWidget(self._path_edit)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(7)
        btn_row.addStretch(1)
        btn_row.addWidget(self._mini_button("Browse…", "folder", "secondary", self._browse_engine))
        btn_row.addWidget(self._mini_button("Auto-detect", "search", "ghost", self._auto_detect_engine) if has_icon("search") else self._mini_button("Auto-detect", "target", "ghost", self._auto_detect_engine))
        btn_row.addWidget(self._mini_button("Test Engine", "zap", "secondary", self._test_engine))
        path_box.addLayout(btn_row)
        self._row(sec, "Engine binary", "Leave automatic to use the bundled engine, a previously downloaded Stockfish, or one found in PATH.", path_box, first=True)
        self._engine_info = QLabel("")
        self._engine_info.setProperty("role", "secondary")
        self._engine_info.setWordWrap(True)
        sec.addWidget(self._engine_info)

        _, sec_dl = self._section(lay, "Stockfish auto-download", "Downloads the latest official Windows release from github.com/official-stockfish/Stockfish, verifies it with a UCI handshake and stores it in your user data folder.")
        dl_row = QHBoxLayout()
        dl_row.setSpacing(8)
        self._download_btn = self._mini_button("Download Stockfish", "download", "primary", self.controller.download_stockfish)
        self._cancel_download_btn = self._mini_button("Cancel", "close", "secondary", self.controller.cancel_stockfish_download)
        self._cancel_download_btn.setVisible(False)
        dl_row.addWidget(self._download_btn)
        dl_row.addWidget(self._cancel_download_btn)
        dl_row.addStretch(1)
        sec_dl.addLayout(dl_row)
        self._download_progress = QProgressBar()
        self._download_progress.setRange(0, 100)
        self._download_progress.setValue(0)
        self._download_progress.setTextVisible(False)
        self._download_progress.setFixedHeight(10)
        self._download_progress.setVisible(False)
        sec_dl.addWidget(self._download_progress)
        self._download_status = QLabel("")
        self._download_status.setProperty("role", "secondary")
        self._download_status.setWordWrap(True)
        self._download_status.setVisible(False)
        sec_dl.addWidget(self._download_status)

        _, sec2 = self._section(lay, "Performance", "CPU threads and hash memory are passed directly to Stockfish. MultiPV controls how many candidate lines are analysed.")
        self._row(sec2, "CPU threads", "More threads search deeper in the same time. 1–2 threads are plenty while you use the computer.", self._stepper(1, MAX_CPU_THREADS, 1, 0, " thr", e.threads, lambda v: setattr(e, "threads", int(v))), first=True)
        self._row(sec2, "Hash memory", "Transposition table size in megabytes. Larger values remember more positions between moves.", self._stepper(16, 16384, 32, 0, " MB", e.hash_mb, lambda v: setattr(e, "hash_mb", int(v))))
        self._row(sec2, "Analysis lines (MultiPV)", "Number of alternative moves shown in the analysis panel and considered for variability.", self._stepper(1, 8, 1, 0, "", e.multi_pv, lambda v: setattr(e, "multi_pv", int(v))))
        self._row(sec2, "Move overhead", "Extra time reserved for GUI/mouse latency. Stockfish manages its own clock with this margin.", self._stepper(0, 1000, 5, 0, " ms", e.move_overhead_ms, lambda v: setattr(e, "move_overhead_ms", int(v))))

    def _browse_engine(self) -> None:
        start_dir = str(Path(self._draft.engine.path).parent) if self._draft.engine.path else str(data_dir())
        path, _ = QFileDialog.getOpenFileName(self, "Select Stockfish executable", start_dir, "Executable files (*.exe);;All files (*)")
        if not path:
            return
        self._draft.engine.path = path
        if self._path_edit is not None:
            self._path_edit.setText(path)
            self._path_edit.setCursorPosition(0)
            self._path_edit.setToolTip(path)
        self._set_label_role(self._engine_info, "Selected executable. Press “Test Engine” to verify it.", "secondary")
        self._dirty()

    def _auto_detect_engine(self) -> None:
        found = find_engine("")
        if found is None:
            self._set_label_role(self._engine_info, "No working Stockfish was found in the app folder, user data folder or PATH.", "warning")
            return
        self._draft.engine.path = str(found)
        if self._path_edit is not None:
            self._path_edit.setText(str(found))
            self._path_edit.setCursorPosition(0)
            self._path_edit.setToolTip(str(found))
        self._test_engine()
        self._dirty()

    def _test_engine(self) -> None:
        configured = self._draft.engine.path.strip()
        path = configured or self.controller.runtime.engine_path
        if not path:
            self._set_label_role(self._engine_info, "No engine path is configured yet. Download Stockfish or use auto-detect.", "warning")
            return
        probe = probe_engine(path)
        if probe.ok:
            self._set_label_role(self._engine_info, f"✓ {probe.name} — UCI handshake successful\n{path}", "success")
        else:
            self._set_label_role(self._engine_info, f"✕ {probe.error}\n{path}", "danger")

    def _on_engine_status_changed(self, status: EngineStatus) -> None:
        if self._path_edit is not None:
            if self._draft.engine.path:
                self._path_edit.setText(self._draft.engine.path)
            elif self.controller.settings.engine.path:
                self._path_edit.setText(self.controller.settings.engine.path)
            elif self.controller.runtime.engine_path:
                self._path_edit.setText(f"Automatic — {self.controller.runtime.engine_path}")
            else:
                self._path_edit.setText("Automatic — Stockfish not found")
            self._path_edit.setCursorPosition(0)
            self._path_edit.setToolTip(self._path_edit.text())
        downloading = status.state == "downloading"
        if self._download_btn is not None:
            self._download_btn.setEnabled(not downloading)
            self._download_btn.setText("Downloading…" if downloading else "Download Stockfish")
        if self._cancel_download_btn is not None:
            self._cancel_download_btn.setVisible(downloading)
        if self._download_progress is not None:
            self._download_progress.setVisible(downloading)
            if downloading:
                if status.progress < 0:
                    self._download_progress.setRange(0, 0)
                else:
                    self._download_progress.setRange(0, 100)
                    self._download_progress.setValue(max(0, min(100, status.progress)))
        if self._download_status is not None:
            self._download_status.setVisible(downloading)
            if downloading:
                self._download_status.setText(status.message)
        if not downloading and self._engine_info is not None:
            if self.controller.settings.engine.path and self._draft.engine.path == self.controller.settings.engine.path:
                pass  # don't overwrite explicit test results
            elif status.state == "ready":
                self._set_label_role(self._engine_info, f"{status.name} is ready · {status.path}", "success")
            elif status.state == "missing":
                self._set_label_role(self._engine_info, "Stockfish is not installed. Download the official build or browse for stockfish.exe.", "warning")
            elif status.state == "error":
                self._set_label_role(self._engine_info, status.message, "danger")
            elif status.state == "starting":
                self._set_label_role(self._engine_info, "Starting Stockfish…", "secondary")

    def _on_download_finished(self, success: bool, message: str) -> None:
        if success:
            self._draft.engine.path = message
            if self._path_edit is not None:
                self._path_edit.setText(message)
            self._set_label_role(self._engine_info, f"Stockfish installed successfully\n{message}", "success")
            self._dirty()
        else:
            if self._engine_info is not None:
                self._set_label_role(self._engine_info, f"Download did not complete: {message}", "warning")
        self._on_engine_status_changed(self.controller.state.engine_status)

    # ---- Difficulty --------------------------------------------------------
    def _build_difficulty(self, lay: QVBoxLayout) -> None:
        _, sec = self._section(lay, "Playing strength", "Pick a preset that matches your level. Stockfish parameters are set automatically; choose Custom to fine-tune them.")
        grid_wrap = make_transparent(QWidget())
        grid = QGridLayout(grid_wrap)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setSpacing(8)
        entries: list[tuple[str, str, str]] = []
        for key, p in DIFFICULTY_PRESETS.items():
            entries.append((key, p.label, p.tagline))
        entries.append(("custom", "Custom", "Full control over every parameter"))
        for i, (key, label_text, tagline) in enumerate(entries):
            btn = QPushButton(f"{label_text}\n{tagline}")
            btn.setProperty("variant", "preset")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(62)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _=False, k=key: self._on_preset_clicked(k))
            grid.addWidget(btn, i // 3, i % 3)
            self._preset_buttons[key] = btn
        for col in range(3):
            grid.setColumnStretch(col, 1)
        sec.addWidget(grid_wrap)
        self._difficulty_summary = QLabel("")
        self._difficulty_summary.setWordWrap(True)
        sec.addWidget(self._difficulty_summary)

        _, sec2 = self._section(lay, "Stockfish parameters", "These values are sent as UCI options and search limits. Editing any value switches the preset to Custom.")
        e = self._draft.engine
        def field_changed(attr, value, is_int=False):
            if self._updating:
                return
            setattr(e, attr, int(value) if is_int else float(value))
            self._after_difficulty_edit()
        self._skill_stepper = self._stepper(0, 20, 1, 0, "", e.skill_level, lambda v: field_changed("skill_level", v, True))
        self._row(sec2, "Skill Level", "0 (beginner) to 20 (full strength). Stockfish deliberately weakens its search at lower levels.", self._skill_stepper, first=True)
        self._elo_toggle = self._toggle(e.use_elo_limit, self._on_elo_toggle_changed)
        self._row(sec2, "Limit rating (UCI_Elo)", "Ask Stockfish to imitate a target Elo rating. Supported by official Stockfish builds (range 1320–3190).", self._elo_toggle)
        self._elo_stepper = self._stepper(1320, 3190, 10, 0, " Elo", e.elo_limit, lambda v: field_changed("elo_limit", v, True))
        self._row(sec2, "Target Elo", "Only used when rating limiting is enabled.", self._elo_stepper)
        self._depth_stepper = self._stepper(1, 40, 1, 0, " ply", e.depth, lambda v: field_changed("depth", v, True))
        self._row(sec2, "Analysis depth", "Maximum search depth in plies. The engine also stops at whichever comes first: depth or time.", self._depth_stepper)
        self._time_stepper = self._stepper(0.05, 30.0, 0.05, 2, " s", e.move_time, lambda v: field_changed("move_time", v))
        self._row(sec2, "Time per move", "Maximum thinking time for a single analysis or move.", self._time_stepper)

    def _on_elo_toggle_changed(self, value: bool) -> None:
        self._draft.engine.use_elo_limit = bool(value)
        if self._elo_stepper is not None:
            self._elo_stepper.setEnabled(bool(value))
        self._after_difficulty_edit()

    def _on_preset_clicked(self, key: str) -> None:
        if key == "custom":
            self._draft.difficulty.preset = "custom"
        else:
            apply_preset(self._draft, key)
        self._refresh_difficulty_view()
        self._dirty()

    def _after_difficulty_edit(self) -> None:
        if self._updating:
            return
        self._draft.difficulty.preset = detect_preset_for_engine(self._draft.engine)
        self._refresh_difficulty_view(update_controls=False)
        self._dirty()

    def _refresh_difficulty_view(self, update_controls: bool = True) -> None:
        if not self._preset_buttons:
            return
        e = self._draft.engine
        key = self._draft.difficulty.preset
        self._updating = True
        try:
            if update_controls:
                if self._skill_stepper is not None:
                    self._skill_stepper.setValue(e.skill_level, emit=False)
                if self._depth_stepper is not None:
                    self._depth_stepper.setValue(e.depth, emit=False)
                if self._time_stepper is not None:
                    self._time_stepper.setValue(e.move_time, emit=False)
                if self._elo_toggle is not None:
                    self._elo_toggle.setChecked(e.use_elo_limit, emit=False)
                if self._elo_stepper is not None:
                    self._elo_stepper.setValue(e.elo_limit, emit=False)
                    self._elo_stepper.setEnabled(e.use_elo_limit)
                if self._var_stepper is not None:
                    self._var_stepper.setValue(self._draft.move_behavior.variability, emit=False)
            for k, btn in self._preset_buttons.items():
                btn.setProperty("active", "true" if k == key else "false")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
                btn.update()
        finally:
            self._updating = False
        if self._difficulty_summary is not None:
            self._difficulty_summary.setText("Current profile:  " + describe_difficulty(e, key))
            self._difficulty_summary.setProperty("role", "secondary")
            self._difficulty_summary.style().unpolish(self._difficulty_summary)
            self._difficulty_summary.style().polish(self._difficulty_summary)

    # ---- Move Behavior -----------------------------------------------------
    def _build_move_behavior(self, lay: QVBoxLayout) -> None:
        mb = self._draft.move_behavior
        _, sec0 = self._section(lay, "Mode", "Analysis never touches the mouse. Assist suggests moves and executes only after you confirm. Automatic plays on its own for allowed local/offline scenarios.")
        self._row(sec0, "Operation mode", "You can also switch modes from the top toolbar on the main screen.", self._combo(
            [("Analysis — suggest only", "analysis"), ("Assist — confirm each move", "assist"), ("Automatic — play automatically", "automatic")],
            mb.mode, lambda v: setattr(mb, "mode", v)
        ), first=True)
        self._row(sec0, "Auto-play side", "Auto plays only the colour at the bottom. If the board orientation is unclear, moves are paused.", self._combo(
            [("Auto (bottom side)", "auto"), ("Side to move (both)", "turn"), ("White only", "white"), ("Black only", "black")],
            mb.auto_side, lambda v: setattr(mb, "auto_side", v)
        ))
        notice = QLabel(
            "Fair play: Automatic Mode uses mouse clicks on your screen. Use it only in local or offline games "
            "(for example against a friend on the same PC or a local analysis board). Online chess services may "
            "prohibit engine assistance and automation — never use it to bypass their rules or anti-cheat systems."
        )
        notice.setProperty("role", "warning")
        notice.setWordWrap(True)
        sec0.addWidget(notice)

        _, sec = self._section(lay, "Safety & confirmation", "Execution is blocked whenever the recognised position is uncertain or does not match the analysed position.")
        self._row(sec, "Allow mouse control", "Master switch for all mouse automation. When disabled, Analysis and Assist still work but no clicks are ever sent.", self._toggle(mb.mouse_control_enabled, lambda v: setattr(mb, "mouse_control_enabled", v)), first=True)
        self._row(sec, "Confirm before executing", "In Automatic Mode show a confirmation dialog before each move. Assist Mode always requires your explicit confirmation.", self._toggle(mb.require_confirmation, lambda v: setattr(mb, "require_confirmation", v)))
        self._row(sec, "Verify executed moves", "After clicking, wait until the captured board shows the expected position. A failed verification stops play.", self._toggle(mb.verify_moves, lambda v: setattr(mb, "verify_moves", v)))
        self._row(sec, "Verification timeout", "How long to wait for the board to change after a move is executed.", self._stepper(1.0, 20.0, 0.5, 1, " s", mb.move_timeout, lambda v: setattr(mb, "move_timeout", float(v))))
        self._row(sec, "Auto-stop on errors", "Pause scanning and automation if recognition fails persistently, mouse execution fails, or verification times out.", self._toggle(mb.auto_stop_on_error, lambda v: setattr(mb, "auto_stop_on_error", v)))

        _, sec2 = self._section(lay, "Timing & natural play", "Delays make automatic play less mechanical. Variability occasionally chooses a close alternative from the analysed MultiPV lines.")
        delay_box = QHBoxLayout()
        delay_box.setSpacing(6)
        self._delay_min = self._stepper(0.0, 15.0, 0.05, 2, " s", mb.move_delay_min, lambda v: setattr(mb, "move_delay_min", float(v)), 124)
        self._delay_max = self._stepper(0.0, 20.0, 0.05, 2, " s", mb.move_delay_max, lambda v: setattr(mb, "move_delay_max", float(v)), 124)
        delay_box.addWidget(self._delay_min)
        to_lbl = QLabel("to")
        to_lbl.setProperty("role", "secondary")
        delay_box.addWidget(to_lbl)
        delay_box.addWidget(self._delay_max)
        self._row(sec2, "Delay before a move", "Random wait between the minimum and maximum before executing an automatic move.", delay_box, first=True)
        self._var_stepper = self._stepper(0, 100, 1, 0, " %", mb.variability, lambda v: setattr(mb, "variability", int(v)))
        self._row(sec2, "Variability", "0% always plays the engine's top line. Higher values may pick a nearby alternative (within a bounded centipawn window) for a more natural game.", self._var_stepper)
        self._row(sec2, "Click method", "Click-click selects the piece then the destination. Drag moves the piece with a smooth animated drag.", self._combo(
            [("Click source, then destination", "click"), ("Drag piece to destination", "drag")], mb.click_method, lambda v: setattr(mb, "click_method", v)
        ))
        self._row(sec2, "Drag duration", "Duration of the simulated drag when the Drag method is selected.", self._stepper(0.05, 1.5, 0.05, 2, " s", mb.drag_duration, lambda v: setattr(mb, "drag_duration", float(v))))
        self._row(sec2, "Promotion piece", "Used when a pawn reaches the last rank. Promotions click the overlay column on common boards (Queen, Knight, Rook, Bishop from the edge inward); the result is verified on screen.", self._combo(
            [("Queen", "q"), ("Knight", "n"), ("Rook", "r"), ("Bishop", "b")], mb.promotion_piece, lambda v: setattr(mb, "promotion_piece", v)
        ))

    # ---- Screen Capture ----------------------------------------------------
    def _load_monitors(self) -> None:
        try:
            self._monitors_cache = list_monitors()
        except Exception as exc:
            self._monitors_cache = []
            log.warning("Could not enumerate monitors: %s", exc)

    def _build_capture(self, lay: QVBoxLayout) -> None:
        c = self._draft.capture
        self._load_monitors()
        _, sec = self._section(lay, "Monitor & board region", "Pick the display that shows the chess board, then drag a rectangle tightly around the 8 × 8 squares. Coordinates are stored as fractions of the monitor so DPI scaling and mixed monitor setups work correctly.")
        options = [(m.label, m.index) for m in self._monitors_cache]
        if not options:
            options = [(f"Display {c.monitor + 1}", c.monitor)]
        self._monitor_combo = self._combo(options, c.monitor, self._on_monitor_changed)
        self._monitor_combo.setMinimumWidth(260)
        self._row(sec, "Monitor", "The display containing the chess board. Select a new monitor after moving the board to another screen.", self._monitor_combo, first=True)

        region_box = QVBoxLayout()
        region_box.setSpacing(5)
        self._region_label = ElidedLabel("", "secondary")
        self._region_label.setMinimumWidth(330)
        region_box.addWidget(self._region_label)
        rb = QHBoxLayout()
        rb.setSpacing(7)
        rb.addStretch(1)
        rb.addWidget(self._mini_button("Select Region…", "scan", "soft", self._select_region_clicked))
        self._region_clear_btn = self._mini_button("Clear", "trash", "ghost", self._clear_region_clicked)
        rb.addWidget(self._region_clear_btn)
        region_box.addLayout(rb)
        self._row(sec, "Board region", "The overlay shows a dimmed screen; drag around the board only. Press Enter or “Use Selection” to confirm.", region_box)

        _, sec2 = self._section(lay, "Tracking", "Balance responsiveness against CPU usage. Capture and recognition run in a background thread.")
        self._auto_update_toggle = self._toggle(c.auto_update, self._on_auto_update_changed)
        self._row(sec2, "Auto-update position", "Continuously recognise moves while scanning. When disabled, Scan Board captures a single snapshot and automatic play is unavailable.", self._auto_update_toggle, first=True)
        self._fps_stepper = self._stepper(0.5, 10.0, 0.5, 1, " fps", c.fps, lambda v: setattr(c, "fps", float(v)))
        self._row(sec2, "Scan frequency", "Snapshots per second. 2 fps is responsive and light; raise it for fast blitz or bullet boards.", self._fps_stepper)
        self._fps_note = QLabel("")
        self._fps_note.setProperty("role", "tertiary")
        self._fps_note.setWordWrap(True)
        sec2.addWidget(self._fps_note)
        self._row(sec2, "Auto-detect board grid", "Locate the 8 × 8 grid inside the selected region using gradient projections. Disable to treat the region itself as the inner board.", self._toggle(c.auto_detect_board, lambda v: setattr(c, "auto_detect_board", v)))
        self._refresh_capture_region()

    def _on_monitor_changed(self, value) -> None:
        self._draft.capture.monitor = int(value)
        self._draft.capture.region_norm = None
        self._refresh_capture_region()

    def _on_auto_update_changed(self, value: bool) -> None:
        self._draft.capture.auto_update = bool(value)
        self._refresh_capture_region()

    def _refresh_capture_region(self) -> None:
        c = self._draft.capture
        if self._region_label is None:
            return
        if not c.region_norm:
            self._region_label.setText("No region selected")
        else:
            mon_label = next((m.label for m in self._monitors_cache if m.index == c.monitor), f"Display {c.monitor + 1}")
            x, y, w, h = c.region_norm
            self._region_label.setText(f"{w * 100:.0f}% × {h * 100:.0f}% of {mon_label}")
        if self._region_clear_btn is not None:
            self._region_clear_btn.setEnabled(bool(c.region_norm))
        if self._fps_stepper is not None:
            self._fps_stepper.setEnabled(bool(c.auto_update))
        if self._fps_note is not None:
            if c.auto_update:
                self._fps_note.setText("Live tracking is enabled: the board is re-checked after every move.")
            else:
                self._fps_note.setText("Auto-update is off: Scan Board captures one snapshot at a time and automatic mouse play is disabled.")

    def _select_region_clicked(self) -> None:
        if self._main_window is None or not hasattr(self._main_window, "start_region_selection"):
            MessageDialog.show_message(self, "Region selection", "Region selection is only available from the main application window.", "info")
            return
        # Hide settings so the non-modal overlay is not blocked by modality.
        self.hide()

        def done(accepted: bool, monitor_index: int, region_norm: list | None) -> None:
            if accepted and region_norm is not None:
                self._draft.capture.monitor = int(monitor_index)
                self._draft.capture.region_norm = [float(v) for v in region_norm]
                if self._monitor_combo is not None:
                    idx = self._monitor_combo.findData(int(monitor_index))
                    if idx >= 0:
                        self._updating = True
                        self._monitor_combo.setCurrentIndex(idx)
                        self._updating = False
                self._dirty("Board region changed — press Apply to save")
            self._refresh_capture_region()
            self.show()
            self.raise_()
            self.activateWindow()

        self._main_window.start_region_selection(on_done=done, hide_main=True)

    def _clear_region_clicked(self) -> None:
        self._draft.capture.region_norm = None
        self._refresh_capture_region()
        self._dirty()

    # ---- Board Recognition -------------------------------------------------
    def _build_recognition(self, lay: QVBoxLayout) -> None:
        r = self._draft.recognition
        _, sec = self._section(lay, "Board orientation", "ChessAI can detect orientation from the starting layout and pawn direction. If a mid-game board is flipped, set it explicitly here or flip it during calibration.")
        self._orientation_control = self._combo(
            [("Auto-detect", "auto"), ("White at the bottom", "white"), ("Black at the bottom (flipped)", "black")],
            r.orientation, lambda v: setattr(r, "orientation", v),
        )
        self._row(sec, "Orientation", "For flipped boards choose “Black at the bottom”. Calibration writes the confirmed orientation back here.", self._orientation_control, first=True)

        _, sec2 = self._section(lay, "Recognition safety", "Moves are never executed automatically when the position is uncertain, invalid, or below your confidence threshold.")
        self._row(sec2, "Use piece templates", "Compare each square against calibrated or bundled piece templates. Disable only if you want to test the heuristic fallback.", self._toggle(r.use_templates, lambda v: setattr(r, "use_templates", v)), first=True)
        self._row(sec2, "Heuristic fallback", "If templates are disabled or unavailable, classify pieces with bundled shape/colour heuristics. Heuristic positions always require your confirmation.", self._toggle(r.fallback_heuristic, lambda v: setattr(r, "fallback_heuristic", v)))
        self._row(sec2, "Confidence threshold", "Minimum overall recognition confidence required to trust a position without confirmation.", self._stepper(0.20, 0.98, 0.05, 2, "", r.min_confidence, lambda v: setattr(r, "min_confidence", float(v))))
        self._row(sec2, "Stable frames", "Number of consecutive identical scans required before a new position is accepted. Higher values reject transient animation frames.", self._stepper(1, 6, 1, 0, "", r.stable_frames, lambda v: setattr(r, "stable_frames", int(v))))
        self._row(sec2, "Grid detection sensitivity", "Lower values fall back to the selected ROI as the board more readily; higher values require stronger grid lines.", self._stepper(0.0, 1.0, 0.05, 2, "", r.detection_sensitivity, lambda v: setattr(r, "detection_sensitivity", float(v))))

        _, sec3 = self._section(lay, "Piece calibration", "The bundled Cburnett-style templates work well on matching themes. For custom piece sets capture templates directly from your screen: label a mid-game board with Load FEN, use Auto-learn from the starting position, or correct individual squares with the palette.")
        cal_box = QVBoxLayout()
        cal_box.setSpacing(5)
        self._calibration_summary = ElidedLabel("", "secondary")
        self._calibration_summary.setMinimumWidth(360)
        cal_box.addWidget(self._calibration_summary)
        cal_btns = QHBoxLayout()
        cal_btns.setSpacing(8)
        cal_btns.addStretch(1)
        cal_btns.addWidget(self._mini_button("Open Calibration…", "target", "soft", self._open_calibration))
        cal_box.addLayout(cal_btns)
        self._row(sec3, "Calibrate pieces", "Opens the captured board region so you can fix wrong pieces and learn templates from a loaded FEN or the starting layout. A region must be saved on the Screen Capture page.", cal_box)

    def _refresh_calibration_summary(self) -> None:
        if self._calibration_summary is None:
            return
        summary = self.controller.calibration_summary()
        if summary["has_user"]:
            self._calibration_summary.setText(
                f"Custom templates active · {summary['samples']} samples across {len(summary['classes'])}/12 piece types"
            )
        else:
            self._calibration_summary.setText("Bundled templates active · no custom calibration yet")

    def _open_calibration(self) -> None:
        if self._main_window is not None:
            self._main_window._hidden_capture(self.controller.capture_for_calibration, self._show_calibration)
        else:
            self._set_footer("Open calibration from the main window.")

    def _show_calibration(self, ctx):
        dlg = CalibrationDialog(self, self.controller, ctx)
        dlg.exec()
        # Calibration persists orientation immediately; keep the draft in sync.
        self._draft.recognition.orientation = self.controller.settings.recognition.orientation
        if self._orientation_control is not None:
            self._updating = True
            self._orientation_control.set_value(self._draft.recognition.orientation)
            self._updating = False
        self._refresh_calibration_summary()
        self.raise_()
        self.activateWindow()

    # ---- Appearance --------------------------------------------------------
    def _build_appearance(self, lay: QVBoxLayout) -> None:
        a = self._draft.appearance
        _, sec = self._section(lay, "Theme & colour", "Choose a theme and adjust the window background.")
        self._row(sec, "Theme", "Switch between charcoal and chalk.", self._combo([("Dark", "dark"), ("Light", "light")], a.theme, lambda v: setattr(a, "theme", v)), first=True)
        self._row(sec, "Background opacity", "Only the main window background changes. Set 100% for full contrast.", self._stepper(60, 100, 1, 0, "%", a.surface_opacity, lambda v: setattr(a, "surface_opacity", int(v))))
        accent_row = QHBoxLayout()
        accent_row.setSpacing(10)
        self._accent_picker = AccentPicker(a.accent)
        self._accent_label = QLabel(a.accent.capitalize())
        self._accent_label.setProperty("role", "secondary")
        def _accent_changed(value: str):
            if self._updating:
                return
            a.accent = value
            self._accent_label.setText(value.capitalize())
            self._dirty()
        self._accent_picker.changed.connect(_accent_changed)
        accent_row.addWidget(self._accent_picker)
        accent_row.addWidget(self._accent_label)
        self._row(sec, "Accent colour", "Subtle tint used throughout the interface.", accent_row)

        _, sec2 = self._section(lay, "Board & motion", "Tune the chess board and optional visual guidance.")
        self._row(sec2, "Board palette", "Sage is a calm green-grey, Slate a cool blue-grey, Walnut a classic warm wood look.", self._combo([("Sage", "sage"), ("Slate", "slate"), ("Walnut", "walnut")], a.board_style, lambda v: setattr(a, "board_style", v)), first=True)
        self._row(sec2, "Show board coordinates", "Draw file letters and rank numbers inside the board edge squares.", self._toggle(a.show_coordinates, lambda v: setattr(a, "show_coordinates", v)))
        self._row(sec2, "Show best move arrow", "Draw an arrow for the recommended move on the board preview.", self._toggle(a.show_best_move_arrow, lambda v: setattr(a, "show_best_move_arrow", v)))
        self._row(sec2, "Animations", "Enable smooth indicator, toggle and arrow animations. Turn off for an instant, reduced-motion interface.", self._toggle(a.animations, lambda v: setattr(a, "animations", v)))
        note = QLabel("Theme and accent changes are applied when you press Apply.")
        note.setProperty("role", "tertiary")
        note.setWordWrap(True)
        sec2.addWidget(note)

    # ---- Advanced ----------------------------------------------------------
    def _build_advanced(self, lay: QVBoxLayout) -> None:
        ad = self._draft.advanced
        _, sec = self._section(lay, "Diagnostics", "Logs help troubleshoot engine or recognition issues. They are written to the logs folder with automatic rotation.")
        self._row(sec, "Log level", "DEBUG is verbose and intended for troubleshooting only.", self._combo(
            [("DEBUG — verbose", "DEBUG"), ("INFO — normal", "INFO"), ("WARNING — problems only", "WARNING"), ("ERROR — errors only", "ERROR")],
            ad.log_level, lambda v: setattr(ad, "log_level", v)
        ), first=True)
        self._row(sec, "Save debug frames", "When recognition errors occur, save the captured ROI image to data/debug for inspection (at most one frame every 5 seconds).", self._toggle(ad.save_debug_frames, lambda v: setattr(ad, "save_debug_frames", v)))

        _, sec2 = self._section(lay, "Reliability & maintenance", "Recovery options for the engine process and resource monitor.")
        self._row(sec2, "Auto-restart Stockfish", "If the engine process exits unexpectedly, restart it automatically and re-run the current analysis.", self._toggle(ad.auto_restart_engine, lambda v: setattr(ad, "auto_restart_engine", v)), first=True)
        self._row(sec2, "Resource poll interval", "How often CPU and RAM meters in the Move History card are refreshed.", self._stepper(1.0, 10.0, 0.5, 1, " s", ad.resource_poll_interval, lambda v: setattr(ad, "resource_poll_interval", float(v))))
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self._mini_button("Restart Engine", "refresh", "secondary", self._restart_engine))
        actions.addWidget(self._mini_button("Copy Diagnostics", "copy", "secondary", self._copy_diagnostics))
        actions.addWidget(self._mini_button("Open Logs", "file", "ghost", lambda: self._open_folder(logs_dir())))
        self._row(sec2, "Maintenance", "Restart the local engine process or copy a short diagnostics report for bug reports.", actions)

    def _restart_engine(self) -> None:
        self.controller.restart_engine()
        self.controller.state.emit_toast("Restarting Stockfish…", "info")
        self._dirty("Engine restart requested — press Apply to save any other changes")

    def _copy_diagnostics(self) -> None:
        st = self.controller.state.engine_status
        try:
            import PySide6

            qt_version = PySide6.__version__
        except Exception:
            qt_version = "unknown"
        lines = [
            f"ChessAI {APP_VERSION}",
            f"OS: {platform.platform()}",
            f"Python: {sys.version.split()[0]}",
            f"Qt: {qt_version}",
            f"Data dir: {data_dir()}",
            f"Settings file: {self.controller.settings_manager.path}",
            f"Engine state: {st.state} — {st.message}",
            f"Engine name: {st.name or self.controller.runtime.engine_name}",
            f"Engine path: {self.controller.runtime.engine_path or '(not resolved)'}",
            f"Mode: {self.controller.settings.move_behavior.mode}",
            f"Monitor: {self.controller.settings.capture.monitor}",
            f"Region: {self.controller.settings.capture.region_norm}",
            f"Templates: {self.controller.calibration_summary()}",
            f"Difficulty: {describe_difficulty(self.controller.settings.engine, self.controller.settings.difficulty.preset)}",
        ]
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.controller.state.emit_toast("Diagnostics copied to clipboard", "success")

    # --------------------------------------------------------------- footer ops
    def _restore_defaults(self) -> None:
        self._draft = AppSettings()
        sanitize_settings(self._draft)
        self._build_pages()
        self._set_page(self._current_page, force=True)
        self._set_footer("Defaults restored — press Apply to save")
        self.controller.state.emit_toast("Default settings loaded into the form", "info")

    def _apply(self) -> None:
        try:
            sanitize_settings(self._draft)
            self.controller.apply_settings(self._draft.copy())
        except Exception as exc:
            log.exception("Failed to apply settings")
            MessageDialog.show_message(self, "Could not apply settings", str(exc), "error", [("ok", "OK", "primary")])
            return
        self.applied.emit(self._draft.copy())
        self.accept()

    def accept(self) -> None:
        """Close the settings window as accepted (called after a successful Apply)."""
        self.close()

    def reject(self) -> None:
        """Close the settings window without applying the draft."""
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        # Disconnect controller signals implicitly through QObject lifetime when deleted.
        super().closeEvent(event)


def controller_color(role: str) -> str:
    t = tokens()
    return getattr(t.palette, role, t.palette.text_secondary)


def has_icon(name: str) -> bool:
    try:
        from app.paths import icon_path

        return icon_path(name).exists()
    except Exception:
        return False
