"""Main application window — Live Board, Engine Analysis, Move History and controls."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QPoint, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from app.controller import AppController
from app.paths import APP_NAME, APP_VERSION, resource_path
from app.settings import AppSettings
from core.game_state import (
    AnalysisSnapshot,
    AutomationStatus,
    BoardSnapshot,
    CaptureStatus,
    EngineStatus,
    MoveRecord,
    PlannedMove,
)
from engine.stockfish_manager import probe_engine
from ui.board_widget import BoardWidget
from ui.calibration_dialog import CalibrationDialog
from ui.capture_overlay import RegionSelector
from ui.dialogs import ConfirmMoveDialog, DownloadDialog, FenDialog, MessageDialog
from ui.frameless import FramelessWindow
from ui.icons import icon_pixmap
from ui.settings_window import SettingsWindow
from ui.styles.theme import make_transparent, qc, theme_manager, tokens
from ui.widgets.analysis_panel import AnalysisCard, HistoryCard
from ui.widgets.controls import (
    ElidedLabel,
    GlassCard,
    IconButton,
    SegmentedControl,
    StatusPill,
    TurnIndicator,
    hline,
)
from ui.widgets.titlebar import TitleBar
from vision.screen_capture import CaptureError, get_monitor

log = logging.getLogger(__name__)

MIN_WIDTH = 1040
MIN_HEIGHT = 700
DEFAULT_WIDTH = 1260
DEFAULT_HEIGHT = 920

AUTO_MODE_NOTICE = (
    "Automatic Mode moves pieces by simulating mouse clicks on the captured board. "
    "Use it only in local or offline games where automation is permitted "
    "(for example against a friend on this PC or a local analysis board). "
    "Engine assistance and mouse automation are often forbidden on online chess services — "
    "follow their rules."
)


class MainWindow(FramelessWindow):
    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            dialog=False,
            resizable=True,
            radius=22.0,
            outer_shadow=0,
            edge_margin=6,
            titlebar_height=64,
        )
        self.controller = controller
        self.controller.live_overlap = self._covers_live_region
        self._live_area = None
        self._capture_pending = False
        self.surface_opacity = controller.settings.appearance.surface_opacity
        self.state = controller.state
        self.setWindowTitle(f"{APP_NAME} — Vision Chess Assistant")
        try:
            self.setWindowIcon(QIcon(str(resource_path("icons", "app.ico"))))
        except Exception:
            pass
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.resize(DEFAULT_WIDTH, DEFAULT_HEIGHT)

        # Runtime UI state -----------------------------------------------------
        self._settings_window: SettingsWindow | None = None
        self._overlay: RegionSelector | None = None
        self._overlay_launch_timer: QTimer | None = None
        self._region_callback = None
        self._region_hide_main = False
        self._download_dialog: DownloadDialog | None = None
        self._engine_prompted = False
        self._auto_mode_ack = False
        self._confirm_dialog_open = False
        self._force_quit = False
        self._tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_tip_shown = False
        self._first_show_done = False
        # Transient notifications are shown inline in the dock status row instead
        # of a floating overlay, so they never cover the glass cards.
        self._toast_level: str | None = None
        self._toast_message = ""

        self._build_ui()
        self._setup_shortcuts()
        self._connect_signals()
        self._setup_tray()
        self._sync_all()
        self.header.set_theme_icon(self.controller.settings.appearance.theme)
        theme_manager.changed.connect(self._on_theme_changed)

    # ================================================================== UI build
    def _build_ui(self) -> None:
        self.header = TitleBar(self, show_pills=True)
        self.header.engineClicked.connect(lambda: self._open_settings("engine"))
        self.header.boardClicked.connect(lambda: self._open_settings("recognition"))
        self.header.settingsClicked.connect(lambda: self._open_settings("general"))
        self.header.themeClicked.connect(self.controller.toggle_theme)
        self.header.minimizeClicked.connect(self._minimize_window)
        self.header.maximizeClicked.connect(self.toggle_maximize)
        self.header.closeClicked.connect(self.close)
        self.root_layout.addWidget(self.header)

        body = make_transparent(QWidget())
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(18, 2, 18, 16)
        body_lay.setSpacing(14)
        self.root_layout.addWidget(body, 1)

        # ------------------------------------------------------------ left column
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)
        body_lay.addLayout(left, 1)

        self.board_card = GlassCard(radius=24, padding=18, spacing=9)
        left.addWidget(self.board_card, 1)
        bl = self.board_card.body

        # Board header
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(9)
        board_title = QLabel("Position")
        board_title.setProperty("role", "heading")
        head.addWidget(board_title)
        self.turn_indicator = TurnIndicator()
        self.turn_indicator.setToolTip("Side to move — click to switch it manually")
        self.turn_indicator.clicked.connect(self._on_turn_clicked)
        head.addWidget(self.turn_indicator)
        self.last_move_chip = QLabel("")
        self.last_move_chip.setProperty("role", "chip")
        self.last_move_chip.setVisible(False)
        head.addWidget(self.last_move_chip)
        head.addStretch(1)

        self.copy_fen_btn = IconButton("copy", "Copy FEN to clipboard", size=32, icon_size=16, variant="ghost")
        self.load_fen_btn = IconButton("upload", "Load FEN position…", size=32, icon_size=16, variant="ghost")
        self.open_pgn_btn = IconButton("file", "Open PGN file…", size=32, icon_size=16, variant="ghost")
        self.analyze_btn = IconButton("sparkles", "Analyze this position now", size=32, icon_size=16, variant="ghost")
        self.reset_btn = IconButton("refresh", "Reset to starting position", size=32, icon_size=16, variant="ghost")
        self.copy_fen_btn.clicked.connect(self._copy_fen)
        self.load_fen_btn.clicked.connect(self._load_fen_dialog)
        self.open_pgn_btn.clicked.connect(self._open_pgn_dialog)
        self.analyze_btn.clicked.connect(self._analyze_now)
        self.reset_btn.clicked.connect(self._reset_position)
        for b in (self.copy_fen_btn, self.load_fen_btn, self.open_pgn_btn, self.analyze_btn, self.reset_btn):
            head.addWidget(b)
        bl.addLayout(head)

        # Review / invalid banner
        self.review_banner = QFrame()
        self.review_banner.setProperty("role", "banner-warning")
        self.review_banner.setVisible(False)
        rb = QHBoxLayout(self.review_banner)
        rb.setContentsMargins(12, 6, 8, 6)
        rb.setSpacing(8)
        self.banner_icon = QLabel()
        self.banner_icon.setFixedSize(18, 18)
        rb.addWidget(self.banner_icon)
        self.banner_text = ElidedLabel("", "warning")
        rb.addWidget(self.banner_text, 1)
        self.banner_confirm_btn = QPushButton("Confirm")
        self.banner_confirm_btn.setProperty("variant", "soft")
        self.banner_confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner_confirm_btn.setFixedHeight(30)
        self.banner_confirm_btn.clicked.connect(self.controller.confirm_position)
        rb.addWidget(self.banner_confirm_btn)
        self.banner_calibrate_btn = QPushButton("Calibrate")
        self.banner_calibrate_btn.setProperty("variant", "secondary")
        self.banner_calibrate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner_calibrate_btn.setFixedHeight(30)
        self.banner_calibrate_btn.clicked.connect(self._calibrate_from_banner)
        rb.addWidget(self.banner_calibrate_btn)
        bl.addWidget(self.review_banner)

        # Board
        self.board_widget = BoardWidget()
        bl.addWidget(self.board_widget, 1)

        # Footer: recognition badge + FEN
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(8)
        self.recognition_label = QLabel("Ready")
        self.recognition_label.setProperty("role", "badge")
        foot.addWidget(self.recognition_label)
        self.fen_label = ElidedLabel("", "mono")
        self.fen_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        foot.addWidget(self.fen_label, 1)
        bl.addLayout(foot)

        # Bottom control dock
        self.dock = GlassCard(radius=6, padding=10, spacing=5)
        self.root_layout.insertWidget(1, self.dock)
        dl = self.dock.body

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(10)
        self.scan_btn = QPushButton("Scan Board")
        self.scan_btn.setProperty("variant", "secondary")
        self.scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_btn.setIcon(QIcon(icon_pixmap("scan", tokens().palette.text, 17)))
        self.scan_btn.setIconSize(QSize(17, 17))
        self.scan_btn.setMinimumHeight(44)
        self.scan_btn.setToolTip("Select the 8×8 board manually for one snapshot")
        self.scan_btn.clicked.connect(self._on_scan_clicked)
        controls.addWidget(self.scan_btn)

        self.start_btn = QPushButton("Start")
        self.start_btn.setProperty("variant", "primary")
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setIcon(QIcon(icon_pixmap("play", tokens().accent_fg, 16)))
        self.start_btn.setIconSize(QSize(16, 16))
        self.start_btn.setMinimumHeight(44)
        self.start_btn.setMinimumWidth(105)
        self.start_btn.setToolTip("Start or pause live board tracking (F6)")
        self.start_btn.clicked.connect(self._on_start_clicked)
        controls.addWidget(self.start_btn)

        self.mode_seg = SegmentedControl(
            [("analysis", "Analysis"), ("assist", "Assist"), ("automatic", "Auto")],
            value=self.controller.settings.move_behavior.mode,
        )
        self.mode_seg.setToolTip(
            "Analysis — suggest only · Assist — confirm each move · Automatic — play automatically (local/offline only)"
        )
        self.mode_seg.changed.connect(self._on_mode_changed)
        controls.addStretch(1)
        controls.addWidget(self.mode_seg, 0, Qt.AlignmentFlag.AlignVCenter)
        controls.addStretch(1)

        self.stop_btn = QPushButton("Stop  F8")
        self.stop_btn.setProperty("variant", "stop")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setIcon(QIcon(icon_pixmap("stop", "#FFFFFF", 18)))
        self.stop_btn.setIconSize(QSize(18, 18))
        self.stop_btn.setMinimumWidth(112)
        self.stop_btn.setMinimumHeight(46)
        self.stop_btn.setToolTip("Emergency stop — halts automatic execution immediately (F8)")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        controls.addWidget(self.stop_btn)
        dl.addLayout(controls)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(2, 0, 2, 0)
        status_row.setSpacing(7)
        self.status_dot = QLabel("●")
        self.status_dot.setFixedWidth(12)
        status_row.addWidget(self.status_dot)
        self.status_text = ElidedLabel("Ready", "secondary")
        status_row.addWidget(self.status_text, 1)
        self.resources_label = QLabel("")
        self.resources_label.setProperty("role", "tertiary")
        status_row.addWidget(self.resources_label)
        status_row.setContentsMargins(24, 6, 24, 12)
        self.root_layout.addLayout(status_row)

        # ----------------------------------------------------------- right column
        self.right_scroll = QScrollArea()
        self.right_scroll.setWidgetResizable(True)
        self.right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.right_scroll.setFixedWidth(388)
        self.right_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        right_container = make_transparent(QWidget())
        right_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        rl = QVBoxLayout(right_container)
        rl.setContentsMargins(0, 0, 2, 0)
        rl.setSpacing(0)
        self.analysis_card = AnalysisCard()
        self.analysis_card.playRequested.connect(self._on_play_requested)
        rl.addWidget(self.analysis_card)
        self.history_card = HistoryCard()
        self.history_card.setMinimumHeight(194)
        rl.addWidget(self.history_card, 1)
        self.right_scroll.setWidget(right_container)
        body_lay.addWidget(self.right_scroll)
        self.focus_btn = QPushButton("Board only")
        self.focus_btn.setProperty("variant", "secondary")
        self.focus_btn.setCheckable(True)
        self.focus_btn.setToolTip("Toggle analysis and move list (F9)")
        self.focus_btn.toggled.connect(self._focus_board)
        controls.insertWidget(2, self.focus_btn)
        self.calibrate_btn = QPushButton("Calibrate")
        self.calibrate_btn.setProperty("variant", "secondary")
        self.calibrate_btn.clicked.connect(lambda: self._calibrate_from_banner())
        controls.insertWidget(1, self.calibrate_btn)
        for button in (self.focus_btn, self.calibrate_btn, self.scan_btn, self.start_btn, self.stop_btn):
            button.setFixedHeight(40)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        foot.addWidget(self.copy_fen_btn)
        self.copy_fen_btn.setAccessibleName("Copy FEN")
        self.load_fen_btn.setAccessibleName("Load FEN")
        self.open_pgn_btn.setAccessibleName("Open PGN")

        # Timer that clears a transient dock status message.
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._expire_toast)

    # ------------------------------------------------------------- shortcut setup
    def _focus_board(self, enabled: bool) -> None:
        self.right_scroll.setVisible(not enabled)
        self.focus_btn.setText("Show panel" if enabled else "Board only")

    def _setup_shortcuts(self) -> None:
        for key, action in (("F9", self.focus_btn.click), ("Ctrl+O", self._open_pgn_dialog),
                            ("Ctrl+L", self._load_fen_dialog), ("Ctrl+Shift+C", self._copy_fen),
                            ("Ctrl+Return", self._analyze_now)):
            QShortcut(QKeySequence(key), self).activated.connect(action)
        self._sc_stop = QShortcut(QKeySequence("F8"), self)
        self._sc_stop.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._sc_stop.activated.connect(self._on_stop_clicked)
        self._sc_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        self._sc_settings.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._sc_settings.activated.connect(lambda: self._open_settings("general"))
        self._sc_start = QShortcut(QKeySequence("F6"), self)
        self._sc_start.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._sc_start.activated.connect(self._on_start_clicked)

    # --------------------------------------------------------------- signal wiring
    def _connect_signals(self) -> None:
        st = self.state
        st.engineStatusChanged.connect(self._on_engine_status_changed)
        st.captureStatusChanged.connect(self._on_capture_status_changed)
        st.boardChanged.connect(self._on_board_changed)
        st.analysisChanged.connect(self._on_analysis_changed)
        st.historyChanged.connect(self._on_history_changed)
        st.runningChanged.connect(self._on_running_changed)
        st.modeChanged.connect(self._on_mode_changed_signal)
        st.automationChanged.connect(self._on_automation_changed)
        st.resourcesChanged.connect(self._on_resources_changed)
        st.settingsChanged.connect(self._on_settings_changed)
        st.toast.connect(self._on_toast)
        st.confirmationRequested.connect(self._on_confirmation_requested)
        st.engineDownloadFinished.connect(self._on_download_finished)

    def _sync_all(self) -> None:
        self._refresh_engine_pill()
        self._refresh_board_pill()
        self._on_board_changed(self.state.board, animate=False)
        self._update_analysis_ui()
        self.history_card.set_history(self.state.history)
        self._on_running_changed(self.state.running)
        self.mode_seg.blockSignals(True)
        self.mode_seg.set_value(self.state.mode)
        self.mode_seg.blockSignals(False)
        self._on_automation_changed(self.state.automation)
        self._on_resources_changed(self.state.resources)
        self._refresh_status()
        self.header.set_theme_icon(self.controller.settings.appearance.theme)

    # ================================================================== helpers
    def _status_color(self, level: str) -> str:
        t = tokens()
        p = t.palette
        return {
            "ok": p.success, "success": p.success,
            "warn": p.warning, "warning": p.warning,
            "error": p.danger, "danger": p.danger,
            "busy": t.accent, "accent": t.accent, "info": t.accent,
            "idle": p.text_tertiary,
        }.get(level, p.text_tertiary)

    def _combined_status(self) -> tuple[str, str]:
        st = self.state
        cap = st.capture_status
        auto = st.automation
        board = st.board
        if cap.state == "error":
            return cap.message, "error"
        if board.status == "invalid":
            transient = "Checking board" in (board.message or "")
            return board.message, "warn" if transient else "error"
        if auto.state == "error":
            return auto.message, "error"
        if auto.state == "executing":
            return auto.message, "busy"
        if auto.state == "verifying":
            return auto.message, "busy"
        if auto.state == "waiting_delay":
            return auto.message, "busy"
        if auto.state == "confirm":
            return auto.message, "warn"
        if auto.state == "assist_ready":
            if st.running:
                return auto.message, "ok"
            return cap.message or auto.message, "idle"
        if auto.state == "stopped":
            return auto.message, "warn"
        if board.status == "review":
            return board.message, "warn"
        if st.analysis_active:
            return "Stockfish is thinking…", "busy"
        level = {"live": "ok", "scanning": "busy", "paused": "idle", "inactive": "idle"}.get(cap.state, "idle")
        return cap.message, level

    def _refresh_status(self) -> None:
        if self._toast_level is not None:
            text, level, transient = self._toast_message, self._toast_level, True
        else:
            text, level = self._combined_status()
            transient = False
        self.status_text.set_role("primary" if transient else "secondary")
        self.status_text.setText(text)
        color = self._status_color(level)
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 14px; font-weight: 700;")

    def _refresh_engine_pill(self) -> None:
        st = self.state.engine_status
        active = self.state.analysis_active
        if st.state == "ready":
            name = st.name or "Stockfish"
            if active:
                self.header.engine_pill.set_status(f"{name} · Thinking", "busy", f"Analysing position with {name}\n{st.path}")
            else:
                self.header.engine_pill.set_status(f"{name} · Ready", "ok", f"{name} is ready\n{st.path}")
        elif st.state == "starting":
            self.header.engine_pill.set_status("Stockfish · Starting", "busy", "Starting the Stockfish process…")
        elif st.state == "missing":
            self.header.engine_pill.set_status("Stockfish · Not installed", "warning", "Stockfish is not installed — click to open Engine settings")
        elif st.state == "error":
            self.header.engine_pill.set_status("Stockfish · Error", "error", st.message or "Stockfish error")
        elif st.state == "downloading":
            text = f"Downloading Stockfish {st.progress}%" if st.progress >= 0 else "Downloading Stockfish…"
            self.header.engine_pill.set_status(text, "busy", st.message or "Downloading the official Stockfish build")
        else:
            self.header.engine_pill.set_status("Stockfish", "idle", st.message)

    def _refresh_board_pill(self) -> None:
        cap = self.state.capture_status
        board = self.state.board
        if cap.state == "error":
            self.header.board_pill.set_status("Board · Error", "error", cap.message)
        elif cap.state == "live":
            if board.status == "invalid":
                self.header.board_pill.set_status("Board · Invalid", "error", board.message)
            elif board.status == "review":
                self.header.board_pill.set_status("Board · Review", "warning", board.message)
            else:
                self.header.board_pill.set_status("Board · Live", "ok", cap.message)
        elif cap.state == "scanning":
            self.header.board_pill.set_status("Board · Scanning", "busy", cap.message)
        elif cap.state == "paused":
            self.header.board_pill.set_status("Board · Paused", "idle", cap.message)
        else:
            self.header.board_pill.set_status("Board · Idle", "idle", cap.message)

    def _source_badge_text(self, snap: BoardSnapshot) -> str:
        source = {
            "user": "Calibrated", "builtin": "Bundled", "heuristic": "Heuristic",
            "manual": "Manual", "none": "No templates",
        }.get(snap.recognition_source, snap.recognition_source)
        if snap.status == "invalid":
            return "Needs attention"
        if snap.status == "review":
            return "Needs review"
        if snap.status in ("ok",):
            return f"{source} · {int(round(snap.confidence * 100))}%"
        return source

    # ================================================================== board UI
    def _on_board_changed(self, snapshot: BoardSnapshot, animate: bool = True) -> None:
        st = self.state
        s = self.controller.settings
        show_arrow = bool(
            s.appearance.show_best_move_arrow
            and st.analysis is not None
            and st.analysis.fen == snapshot.fen
            and snapshot.accepted
            and snapshot.status in ("ok", "idle")
        )
        best_uci = st.analysis.play_move_uci if (show_arrow and st.analysis is not None) else None
        self.board_widget.set_state(
            fen=snapshot.fen,
            orientation=snapshot.orientation,
            last_move_uci=snapshot.last_move_uci,
            best_move_uci=best_uci,
            show_coords=s.appearance.show_coordinates,
            show_arrow=s.appearance.show_best_move_arrow,
            board_style=s.appearance.board_style,
            placeholder=not bool(snapshot.fen),
            uncertain_squares=snapshot.uncertain_squares if snapshot.status == "review" else [],
            animate_arrow=animate and s.appearance.animations,
        )
        self.turn_indicator.set_state(snapshot.turn, snapshot.check, snapshot.game_over, snapshot.game_over_reason)
        if snapshot.last_move_san:
            self.last_move_chip.setText(f"Last move  {snapshot.last_move_san}")
            self.last_move_chip.setToolTip(snapshot.last_move_uci or snapshot.last_move_san)
            self.last_move_chip.setVisible(True)
        else:
            self.last_move_chip.setVisible(False)
        self.fen_label.setText(snapshot.fen or "—")
        self.recognition_label.setText(self._source_badge_text(snapshot))
        self._update_review_banner(snapshot)
        self._refresh_board_pill()
        self._refresh_status()

    def _set_banner(self, css_role: str, text: str, text_role: str, icon_name: str, icon_color: str, show_confirm: bool, show_calibrate: bool) -> None:
        self.review_banner.setProperty("role", css_role)
        self.review_banner.style().unpolish(self.review_banner)
        self.review_banner.style().polish(self.review_banner)
        self.banner_icon.setPixmap(icon_pixmap(icon_name, icon_color, 18))
        self.banner_text.setProperty("role", text_role)
        self.banner_text.style().unpolish(self.banner_text)
        self.banner_text.style().polish(self.banner_text)
        self.banner_text.setText(text)
        self.banner_confirm_btn.setVisible(show_confirm)
        self.banner_calibrate_btn.setVisible(show_calibrate)
        self.review_banner.setVisible(True)

    def _update_review_banner(self, snapshot: BoardSnapshot) -> None:
        t = tokens()
        p = t.palette
        if snapshot.status == "review":
            self._set_banner("banner-warning", snapshot.message or "Recognition needs review", "warning", "warning", p.warning, True, True)
        elif snapshot.status == "invalid":
            transient = "Checking board" in (snapshot.message or "")
            if transient:
                self._set_banner("banner-warning", snapshot.message, "warning", "info", p.warning, False, False)
            else:
                self._set_banner("banner-danger", snapshot.message or "Invalid position", "danger", "error", p.danger, False, True)
        else:
            self.review_banner.setVisible(False)

    def _refresh_board_arrow(self, animate: bool = True) -> None:
        self._on_board_changed(self.state.board, animate=animate)

    def _on_turn_clicked(self) -> None:
        if self.controller.runtime.automation_worker is not None or self.controller.runtime.verification is not None:
            self._on_toast("info", "Side to move cannot be changed while a move is being executed")
            return
        if not self.controller.toggle_turn():
            return

    def _copy_fen(self) -> None:
        fen = self.state.board.fen
        if not fen:
            return
        QGuiApplication.clipboard().setText(fen)
        self._on_toast("success", "FEN copied to clipboard")

    def _load_fen_dialog(self) -> None:
        dlg = FenDialog(self, self.state.board.fen or self.controller.chess.fen)
        if dlg.exec() != 1:
            return
        try:
            self.controller.load_fen(dlg.fen_value)
        except ValueError as exc:
            MessageDialog.show_message(self, "Invalid FEN", str(exc), "error", [("ok", "OK", "primary")])
            return
        self._on_toast("success", "FEN position loaded")

    def _open_pgn_dialog(self) -> None:
        start_dir = str(Path.home() / "Documents")
        path, _ = QFileDialog.getOpenFileName(self, "Open PGN file", start_dir, "PGN files (*.pgn);;All files (*)")
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            headers = self.controller.load_pgn(text)
        except Exception as exc:
            MessageDialog.show_message(self, "Could not open PGN", str(exc), "error", [("ok", "OK", "primary")])
            return
        white = headers.get("White", "")
        black = headers.get("Black", "")
        title = f"{white} — {black}".strip(" —")
        count = len(self.state.history)
        self._on_toast("success", f"PGN loaded: {title or Path(path).name} · {count} move(s)")

    def _analyze_now(self) -> None:
        self.controller.analyze_current_position()

    def _reset_position(self) -> None:
        self.controller.reset_position()
        self._on_toast("info", "Position reset to the starting position")

    # ================================================================= analysis
    def _analysis_idle_text(self) -> str:
        st = self.state
        es = st.engine_status.state
        if es == "missing":
            return "Stockfish missing"
        if es == "error":
            return "Engine error"
        if not self.controller.runtime.engine_ready:
            return "Engine offline"
        if st.board.game_over:
            return "Game over"
        if not st.running and st.analysis is None:
            return "Press Analyze"
        return "Idle"

    def _update_analysis_ui(self) -> None:
        snap = self.state.analysis
        active = self.state.analysis_active
        self.analysis_card.update_analysis(snap, active, idle_text=self._analysis_idle_text())
        if snap is None and not active and not self.controller.runtime.engine_ready:
            es = self.state.engine_status.state
            if es == "missing":
                self.analysis_card.set_engine_missing()
            elif es == "error":
                self.analysis_card.status_label.setText("Engine error")
                self.analysis_card.move_sub.setText("Open Settings → Engine to fix Stockfish")
        self._refresh_action_button()

    def _on_analysis_changed(self, snapshot: AnalysisSnapshot | None) -> None:
        self._update_analysis_ui()
        self._refresh_engine_pill()
        self._refresh_board_arrow(animate=self.controller.settings.appearance.animations)
        self._refresh_status()

    def _refresh_action_button(self) -> None:
        st = self.state
        planned = self.controller.runtime.planned_move
        san = planned.move_san if planned is not None else st.automation.move_san
        self.analysis_card.update_action(
            st.mode,
            san,
            st.automation.state,
            st.running,
            self.controller.settings.move_behavior.mouse_control_enabled,
        )

    def _on_play_requested(self) -> None:
        self.controller.play_planned_from_ui()

    def _on_automation_changed(self, automation: AutomationStatus) -> None:
        self._refresh_action_button()
        self._refresh_status()
        self._refresh_board_pill()

    def _on_confirmation_requested(self, planned: PlannedMove) -> None:
        if self._confirm_dialog_open:
            return
        self._confirm_dialog_open = True
        action: str | None = None
        try:
            dlg = ConfirmMoveDialog(self, planned)
            dlg.exec()
            action = dlg.action
        finally:
            self._confirm_dialog_open = False
        if action == "execute":
            self.controller.confirm_planned_move(True)
        elif action == "stop":
            self.controller.emergency_stop()
        else:
            # Skip and window-close both mean "do not play this move".
            self.controller.confirm_planned_move(False)

    # ================================================================== capture
    def _on_scan_clicked(self) -> None:
        self.start_region_selection(on_done=self._after_scan_region_selected, hide_main=True)

    def _after_scan_region_selected(self, accepted, monitor_index, region_norm):
        if accepted:
            self._hidden_capture(self.controller.manual_snapshot)

    def _hidden_capture(self, grab, ready=None):
        if self._capture_pending:
            return
        self._capture_pending = True
        if self.controller.runtime.running or self.controller.runtime.scan_once:
            self.controller.pause_scanning("Manual capture")
        windows = [self]
        if self._settings_window is not None and self._settings_window.isVisible():
            windows.append(self._settings_window)
        for win in reversed(windows):
            win.hide()

        def take():
            self._capture_pending = False
            if self.controller.runtime.shutting_down:
                return
            error = None
            try:
                result = grab()
            except Exception as exc:
                error = str(exc) or "Screen capture failed"
            finally:
                for win in windows:
                    win.show()
                windows[-1].raise_()
                windows[-1].activateWindow()
            if error:
                self.state.set_capture_status("error", error)
                self.state.emit_toast(error, "error")
            elif ready:
                ready(result)

        # Allow the selector and the desktop compositor to finish repainting.
        QTimer.singleShot(300, take)

    def _covers_live_region(self):
        if self._live_area is None:
            return False
        return any(w.isVisible() and not w.isMinimized() and
                   self._live_area.intersects(QRectF(w.frameGeometry()))
                   for w in QApplication.topLevelWidgets() if not isinstance(w, QMenu))

    def _on_start_clicked(self) -> None:
        if self._capture_pending or self._overlay is not None or self._overlay_launch_timer is not None:
            return
        if self.controller.runtime.running:
            self.controller.pause_scanning("Paused")
            return
        if not self.controller.settings.capture.region_norm:
            self.start_region_selection(on_done=self._after_start_region_selected, hide_main=True)
            return
        self._start_selected()

    def _start_selected(self):
        cfg = self.controller.settings.capture
        if not cfg.auto_update:
            self._hidden_capture(self.controller.manual_snapshot)
            return
        try:
            m = get_monitor(cfg.monitor)
        except CaptureError as exc:
            self.state.emit_toast(str(exc), "error")
            return
        x, y, w, h = cfg.region_norm
        self._live_area = QRectF(m.logical_left + x*m.logical_width, m.logical_top + y*m.logical_height,
                                 w*m.logical_width, h*m.logical_height)
        if self._covers_live_region():
            self.state.emit_toast("Move ChessAI off the board, then press Start. For one shot use Scan Board.", "warning")
            return
        self.controller.start_scanning()

    def _after_start_region_selected(self, accepted, monitor_index, region_norm):
        if accepted:
            QTimer.singleShot(300, self._start_selected)

    def start_region_selection(self, on_done=None, hide_main: bool = True) -> None:
        """Show the translucent region selector on the currently configured monitor."""
        if self._overlay is not None or self._overlay_launch_timer is not None or self._capture_pending:
            return
        if self.controller.runtime.running or self.controller.runtime.scan_once:
            self.controller.pause_scanning("Selecting board")
        try:
            monitor = get_monitor(self.controller.settings.capture.monitor)
        except CaptureError as exc:
            MessageDialog.show_message(self, "Screen capture unavailable", str(exc), "error", [("ok", "OK", "primary")])
            if on_done:
                on_done(False, 0, None)
            return
        self._region_callback = on_done
        self._region_hide_main = bool(hide_main)
        if hide_main:
            self.hide()

        def launch() -> None:
            if self._overlay is not None:
                return
            selector = RegionSelector(monitor)
            self._overlay = selector
            selector.selected.connect(self._on_region_selected)
            selector.cancelled.connect(self._on_region_cancelled)
            selector.start()

        delay = 240 if hide_main else 0
        self._overlay_launch_timer = QTimer(self)
        self._overlay_launch_timer.setSingleShot(True)
        self._overlay_launch_timer.timeout.connect(launch)
        self._overlay_launch_timer.start(max(1, delay))

    def _finish_region_overlay(self, restore=True) -> None:
        selector = self._overlay
        self._overlay = None
        self._overlay_launch_timer = None
        if selector is not None:
            try:
                selector.deleteLater()
            except Exception:
                pass
        if restore and not self.isVisible() and self._region_hide_main:
            self.show()
            self.raise_()
            self.activateWindow()

    def _on_region_selected(self, monitor_index: int, region_norm: list) -> None:
        snapshot = self._region_callback in (self._after_scan_region_selected, self._after_region_then_calibrate)
        self._finish_region_overlay(restore=not snapshot)
        self.controller.set_region(monitor_index, region_norm)
        callback = self._region_callback
        self._region_callback = None
        if callback is not None:
            callback(True, monitor_index, region_norm)

    def _on_region_cancelled(self) -> None:
        self._finish_region_overlay()
        callback = self._region_callback
        self._region_callback = None
        self.state.emit_toast("Region selection cancelled", "info")
        if callback is not None:
            callback(False, 0, None)

    def _on_capture_status_changed(self, status: CaptureStatus) -> None:
        self._refresh_board_pill()
        self._refresh_status()

    # ================================================================== mode/UI
    def _on_mode_changed(self, value: str) -> None:
        current = self.controller.settings.move_behavior.mode
        if value == current:
            return
        if value == "automatic" and not self._auto_mode_ack:
            res = MessageDialog.show_message(
                self,
                "Enable Automatic Mode?",
                AUTO_MODE_NOTICE,
                "shield",
                buttons=[("cancel", "Cancel", "ghost"), ("enable", "I understand — enable", "primary")],
                extra_note="You can stop at any time with the large STOP button or F8.",
                width=560,
            )
            if res != "enable":
                self.mode_seg.blockSignals(True)
                self.mode_seg.set_value(current)
                self.mode_seg.blockSignals(False)
                return
            self._auto_mode_ack = True
        self.controller.set_mode(value)

    def _on_mode_changed_signal(self, mode: str) -> None:
        self.mode_seg.blockSignals(True)
        self.mode_seg.set_value(mode)
        self.mode_seg.blockSignals(False)
        self._refresh_action_button()
        self._refresh_status()

    def _on_running_changed(self, running: bool) -> None:
        t = tokens()
        if running:
            self.start_btn.setText("Pause")
            self.start_btn.setIcon(QIcon(icon_pixmap("pause", t.accent_fg, 16)))
            self.start_btn.setToolTip("Pause live tracking")
        else:
            self.start_btn.setText("Start")
            self.start_btn.setIcon(QIcon(icon_pixmap("play", t.accent_fg, 16)))
            self.start_btn.setToolTip("Start live board tracking")
        self._refresh_action_button()
        self._refresh_status()

    def _on_stop_clicked(self) -> None:
        self.controller.emergency_stop()

    def _on_engine_status_changed(self, status: EngineStatus) -> None:
        if self._download_dialog is not None and status.state == "downloading":
            self._download_dialog.update_progress(status)
        self._refresh_engine_pill()
        if self.state.analysis is None:
            self._update_analysis_ui()
        self._refresh_status()
        if status.state == "missing" and not self._engine_prompted:
            QTimer.singleShot(700, self._maybe_prompt_engine_missing)

    def _on_resources_changed(self, data: dict) -> None:
        self.history_card.set_resources(data)
        cpu = float(data.get("cpu", 0.0))
        ram = float(data.get("ram", 0.0))
        proc = float(data.get("process_mb", 0.0))
        self.resources_label.setText(f"CPU {cpu:.0f}%  ·  RAM {ram:.0f}%  ·  App {proc:.0f} MB")

    def _on_history_changed(self, history: list[MoveRecord]) -> None:
        self.history_card.set_history(history)

    def _on_toast(self, level: str, message: str) -> None:
        if not message:
            return
        lvl = (level or "info").lower()
        if lvl == "warn":
            lvl = "warning"
        elif lvl == "danger":
            lvl = "error"
        self._toast_level = lvl
        self._toast_message = message
        duration = max(2600, min(7000, 1500 + 55 * len(message)))
        self._toast_timer.start(int(duration))
        self._refresh_status()

    def _expire_toast(self) -> None:
        if self._toast_level is None:
            return
        self._toast_level = None
        self._toast_message = ""
        self._refresh_status()

    def _on_settings_changed(self, settings: AppSettings) -> None:
        self.surface_opacity = settings.appearance.surface_opacity
        self.update()
        self.header.set_theme_icon(settings.appearance.theme)
        self.mode_seg.blockSignals(True)
        self.mode_seg.set_value(settings.move_behavior.mode)
        self.mode_seg.blockSignals(False)
        self._refresh_engine_pill()
        self._on_board_changed(self.state.board, animate=False)
        self._update_analysis_ui()
        self._refresh_action_button()
        self._refresh_board_pill()
        self._refresh_status()
        # Recolor manually styled icons in the board header and dock.
        self._refresh_ui_icons()

    def _refresh_ui_icons(self) -> None:
        t = tokens()
        self.start_btn.setIcon(QIcon(icon_pixmap("pause" if self.state.running else "play", t.accent_fg, 16)))
        self.scan_btn.setIcon(QIcon(icon_pixmap("scan", t.palette.text, 17)))
        self.stop_btn.setIcon(QIcon(icon_pixmap("stop", "#FFFFFF", 18)))

    def _on_theme_changed(self) -> None:
        self._refresh_board_pill()
        self._refresh_engine_pill()
        self._on_board_changed(self.state.board, animate=False)
        self._update_analysis_ui()
        self._refresh_action_button()
        self._refresh_ui_icons()
        self._refresh_status()

    # ================================================================== dialogs / settings
    def _open_settings(self, page_key: str = "general") -> None:
        if self._settings_window is None:
            win = SettingsWindow(self.controller, main_window=self, parent=self)
            win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            win.destroyed.connect(self._on_settings_destroyed)
            self._settings_window = win
        self._settings_window.show_page(page_key)

    def _on_settings_destroyed(self, *_args) -> None:
        self._settings_window = None

    def _maybe_prompt_engine_missing(self) -> None:
        if not self.isVisible() or self._engine_prompted or self.controller.runtime.shutting_down:
            return
        if self.state.engine_status.state != "missing":
            return
        self._engine_prompted = True
        res = MessageDialog.show_message(
            self,
            "Install Stockfish",
            "ChessAI analyses positions with Stockfish, a free open-source chess engine. "
            "No working Stockfish was found on this computer.",
            "download",
            buttons=[("later", "Later", "ghost"), ("browse", "Choose File…", "secondary"), ("download", "Download Stockfish", "primary")],
            extra_note="Download uses the official Stockfish GitHub release (about 80 MB), verifies it with a UCI handshake and stores it in your user data folder. You can also point ChessAI to an existing stockfish.exe.",
            width=560,
        )
        if res == "download":
            self._start_download_with_dialog()
        elif res == "browse":
            self._browse_engine_from_prompt()

    def _browse_engine_from_prompt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select Stockfish executable", str(Path.home()), "Executable files (*.exe);;All files (*)")
        if not path:
            return
        probe = probe_engine(path)
        if not probe.ok:
            MessageDialog.show_message(self, "Not a working UCI engine", probe.error, "error", [("ok", "OK", "primary")])
            return
        new = self.controller.settings.copy()
        new.engine.path = path
        self.controller.apply_settings(new)
        self._on_toast("success", f"{probe.name} configured")

    def _start_download_with_dialog(self) -> None:
        if self._download_dialog is not None:
            self._download_dialog.show()
            self._download_dialog.raise_()
            return
        dlg = DownloadDialog(self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.cancelRequested.connect(self.controller.cancel_stockfish_download)
        dlg.update_progress(self.state.engine_status if self.state.engine_status.state == "downloading" else EngineStatus("downloading", "Preparing download…", progress=0))
        dlg._center_on_parent()
        dlg.show()
        dlg.raise_()
        self._download_dialog = dlg
        dlg.finished.connect(self._on_download_dialog_closed)
        self.controller.download_stockfish()

    def _on_download_dialog_closed(self, *_args) -> None:
        dlg = self._download_dialog
        self._download_dialog = None
        if dlg is not None:
            dlg.deleteLater()

    def _on_download_finished(self, success: bool, message: str) -> None:
        dlg = self._download_dialog
        if dlg is not None:
            if success:
                dlg.finish(True, "Stockfish installed successfully. The engine is starting…")
            else:
                dlg.finish(False, message or "Download failed.")
        if success:
            # Path is applied by the controller; ensure any open engine page refreshes.
            pass

    def _calibrate_from_banner(self) -> None:
        if not self.controller.settings.capture.region_norm:
            res = MessageDialog.show_message(
                self, "No board region selected",
                "Select the board region on screen first, then open calibration.",
                "scan", buttons=[("cancel", "Cancel", "ghost"), ("select", "Select Region…", "primary")],
            )
            if res == "select":
                self.start_region_selection(on_done=self._after_region_then_calibrate, hide_main=True)
            return
        self._open_calibration_dialog()

    def _after_region_then_calibrate(self, accepted: bool, monitor_index: int, region_norm: list | None) -> None:
        if accepted:
            self.controller.failed_frame = None
            self._open_calibration_dialog()

    def _open_calibration_dialog(self) -> None:
        ctx = self.controller.failed_frame
        if ctx is not None and self.state.board.status == "invalid":
            self._show_calibration(ctx)
        else:
            self._hidden_capture(self.controller.capture_for_calibration, self._show_calibration)

    def _show_calibration(self, ctx):
        dlg = CalibrationDialog(self, self.controller, ctx)
        dlg.exec()

    # ================================================================== tray & window
    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        try:
            icon = QIcon(str(resource_path("icons", "app.ico")))
            tray = QSystemTrayIcon(icon, self)
            tray.setToolTip(f"{APP_NAME} — Vision Chess Assistant")
            menu = QMenu()
            act_show = menu.addAction("Show ChessAI")
            act_show.triggered.connect(self._restore_from_tray)
            act_start = menu.addAction("Start / Pause tracking")
            act_start.triggered.connect(self._on_start_clicked)
            act_scan = menu.addAction("Scan Board")
            act_scan.triggered.connect(self._on_scan_clicked)
            menu.addSeparator()
            act_stop = menu.addAction("STOP automation  (F8)")
            act_stop.triggered.connect(self._on_stop_clicked)
            menu.addSeparator()
            act_quit = menu.addAction("Quit ChessAI")
            act_quit.triggered.connect(self._quit_application)
            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self._tray = tray
            self._tray_menu = menu
        except Exception as exc:  # pragma: no cover
            log.warning("System tray unavailable: %s", exc)
            self._tray = None

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        if not self.isVisible() or self.isMinimized():
            self.show()
            self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        self.raise_()
        self.activateWindow()

    def _quit_application(self) -> None:
        self._force_quit = True
        if self._tray is not None:
            self._tray.hide()
        QApplication.instance().quit()

    def _minimize_window(self) -> None:
        s = self.controller.settings
        if s.general.minimize_to_tray and self._tray is not None:
            self.hide()
            self._notify_tray_hidden()
        else:
            self.showMinimized()

    def _notify_tray_hidden(self) -> None:
        if self._tray is not None and not self._tray_tip_shown:
            self._tray_tip_shown = True
            try:
                self._tray.showMessage(
                    "ChessAI is still running",
                    "Tracking continues in the notification area. Right-click the tray icon to restore or quit.",
                    QSystemTrayIcon.MessageIcon.Information,
                    2600,
                )
            except Exception:
                pass

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        s = self.controller.settings
        if s.general.close_to_tray and self._tray is not None and not self._force_quit:
            event.ignore()
            self.hide()
            self._notify_tray_hidden()
            return
        if self._overlay is not None:
            try:
                self._overlay.close()
            except Exception:
                pass
        if self._tray is not None:
            self._tray.hide()
        if self._settings_window is not None:
            try:
                self._settings_window.close()
            except Exception:
                pass
        event.accept()
        super().closeEvent(event)

    def on_window_state_changed(self) -> None:
        self.header.set_maximized(self.isMaximized())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._first_show_done:
            self._first_show_done = True
        self.header.set_maximized(self.isMaximized())

    def center_on_available_screen(self, width: int | None = None, height: int | None = None) -> None:
        """Size and centre the window on the primary screen's available area."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        target_w = min(width or DEFAULT_WIDTH, max(900, avail.width() - 40))
        target_h = min(height or DEFAULT_HEIGHT, max(620, avail.height() - 40))
        target_w = max(min(target_w, avail.width()), min(MIN_WIDTH, avail.width()))
        target_h = max(min(target_h, avail.height()), min(MIN_HEIGHT, avail.height()))
        self.resize(int(target_w), int(target_h))
        frame = self.frameGeometry()
        frame.moveCenter(avail.center())
        self.move(frame.topLeft())
