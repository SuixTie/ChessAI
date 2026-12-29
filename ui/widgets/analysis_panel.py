"""Right-hand analysis and move-history cards."""
from __future__ import annotations

import chess
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.game_state import AnalysisSnapshot, CandidateLine, MoveRecord, format_nodes
from ui.icons import icon_pixmap
from ui.styles.theme import make_transparent, qc, theme_manager, tokens
from ui.widgets.controls import (
    BusySpinner,
    ElidedLabel,
    EvalBar,
    GlassCard,
    IconButton,
    InsetPanel,
    hline,
)


def _eval_summary(cp: int | None, mate: int | None, available: bool) -> str:
    if not available:
        return "Waiting for analysis"
    if mate is not None:
        return "White delivers checkmate" if mate > 0 else "Black delivers checkmate"
    if cp is None:
        return "Evaluation unavailable"
    side = "White" if cp > 0 else "Black"
    mag = abs(cp)
    if mag < 25:
        return "Roughly balanced"
    if mag < 110:
        return f"{side} is slightly better"
    if mag < 320:
        return f"{side} is clearly better"
    return f"{side} is winning"


def _pv_to_text(line: CandidateLine | None) -> str:
    if line is None or not line.pv_san:
        return ""
    return " ".join(line.pv_san[:10]) + (" …" if len(line.pv_san) > 10 else "")


class _Stat(QWidget):
    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.title = QLabel(title.upper())
        self.title.setProperty("role", "eyebrow")
        self.value = QLabel("—")
        font = self.value.font()
        font.setPointSizeF(font.pointSizeF() + 0.8)
        font.setWeight(QFont.Weight.DemiBold)
        self.value.setFont(font)
        lay.addWidget(self.title)
        lay.addWidget(self.value)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


class _LineRow(InsetPanel):
    def __init__(self, number: int, line: CandidateLine, selected: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent, role="inset")
        self.setProperty("selected", "true" if selected else "false")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 6, 10, 6)
        lay.setSpacing(9)
        self.rank = QLabel(str(number))
        self.rank.setFixedSize(22, 22)
        self.rank.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rank.setProperty("role", "badge")
        lay.addWidget(self.rank)
        self.move = QLabel(line.move_san)
        f = self.move.font()
        f.setWeight(QFont.Weight.Bold)
        f.setPointSizeF(f.pointSizeF() + 0.5)
        self.move.setFont(f)
        self.move.setMinimumWidth(42)
        lay.addWidget(self.move)
        self.score = QLabel(line.score_text)
        self.score.setProperty("role", "mono")
        self.score.setMinimumWidth(46)
        lay.addWidget(self.score)
        self.pv = ElidedLabel(_pv_to_text(line), "tertiary")
        self.pv.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.pv, 1)
        self.setToolTip(f"{line.move_san}  ({line.score_text}, depth {line.depth})\n{_pv_to_text(line)}")


class AnalysisCard(GlassCard):
    """Displays the engine's recommendation, evaluation, stats and top lines."""

    playRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, radius=22, padding=18, spacing=10)
        self._analysis: AnalysisSnapshot | None = None
        self._lines_signature: tuple | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        # Header -------------------------------------------------------------
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title = QLabel("Engine Analysis")
        title.setProperty("role", "heading")
        header.addWidget(title)
        header.addStretch(1)
        self.spinner = BusySpinner(16)
        header.addWidget(self.spinner)
        self.status_label = QLabel("Idle")
        self.status_label.setProperty("role", "secondary")
        header.addWidget(self.status_label)
        self.depth_badge = QLabel("Depth —")
        self.depth_badge.setProperty("role", "badge")
        header.addWidget(self.depth_badge)
        self.body.addLayout(header)

        # Hero ---------------------------------------------------------------
        hero = QHBoxLayout()
        hero.setContentsMargins(0, 2, 0, 0)
        hero.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(0)
        eyebrow = QLabel("RECOMMENDED MOVE")
        eyebrow.setProperty("role", "eyebrow")
        left.addWidget(eyebrow)
        self.big_move = QLabel("—")
        self.big_move.setProperty("role", "bigMove")
        left.addWidget(self.big_move)
        self.move_sub = ElidedLabel("Start scanning to analyse the board", "secondary")
        left.addWidget(self.move_sub)
        hero.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        ev_eyebrow = QLabel("EVALUATION · WHITE POV")
        ev_eyebrow.setProperty("role", "eyebrow")
        ev_eyebrow.setAlignment(Qt.AlignmentFlag.AlignRight)
        right.addWidget(ev_eyebrow)
        self.eval_label = QLabel("—")
        self.eval_label.setProperty("role", "eval")
        self.eval_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        right.addWidget(self.eval_label)
        self.eval_summary = QLabel("Waiting for analysis")
        self.eval_summary.setProperty("role", "tertiary")
        self.eval_summary.setAlignment(Qt.AlignmentFlag.AlignRight)
        right.addWidget(self.eval_summary)
        hero.addLayout(right, 0)
        self.body.addLayout(hero)

        self.eval_bar = EvalBar()
        self.body.addWidget(self.eval_bar)

        # Play action --------------------------------------------------------
        self.play_btn = QPushButton("Play move")
        self.play_btn.setProperty("variant", "soft")
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.setIcon(QIcon(icon_pixmap("play", tokens().accent, 14)))
        self.play_btn.setIconSize(QSize(14, 14))
        self.play_btn.setMinimumHeight(40)
        self.play_btn.clicked.connect(self.playRequested)
        self.play_btn.setVisible(False)
        self.body.addWidget(self.play_btn)

        # Stats --------------------------------------------------------------
        stats_wrap = InsetPanel()
        stats_lay = QHBoxLayout(stats_wrap)
        stats_lay.setContentsMargins(12, 8, 12, 8)
        stats_lay.setSpacing(8)
        self.stat_depth = _Stat("Depth")
        self.stat_time = _Stat("Time")
        self.stat_nodes = _Stat("Nodes")
        for i, w in enumerate((self.stat_depth, self.stat_time, self.stat_nodes)):
            if i:
                sep = QFrame()
                sep.setFixedWidth(1)
                sep.setStyleSheet(f"background-color: {tokens().palette.divider};")
                sep.setProperty("statsep", "true")
                stats_lay.addWidget(sep)
            stats_lay.addWidget(w, 1)
        self.body.addWidget(stats_wrap)

        # Principal variation ------------------------------------------------
        pv_wrap = InsetPanel()
        pv_lay = QVBoxLayout(pv_wrap)
        pv_lay.setContentsMargins(12, 8, 12, 9)
        pv_lay.setSpacing(3)
        pv_title = QLabel("PRINCIPAL VARIATION")
        pv_title.setProperty("role", "eyebrow")
        pv_lay.addWidget(pv_title)
        self.pv_label = QLabel("—")
        self.pv_label.setWordWrap(True)
        self.pv_label.setProperty("role", "secondary")
        self.pv_label.setMinimumHeight(18)
        pv_lay.addWidget(self.pv_label)
        self.body.addWidget(pv_wrap)

        self.body.addWidget(hline())

        # Alternatives -------------------------------------------------------
        alt_header = QHBoxLayout()
        alt_header.setContentsMargins(0, 0, 0, 0)
        alt_title = QLabel("Top Lines")
        alt_title.setProperty("role", "subheading")
        alt_header.addWidget(alt_title)
        alt_header.addStretch(1)
        self.lines_count = QLabel("0")
        self.lines_count.setProperty("role", "badge")
        alt_header.addWidget(self.lines_count)
        self.body.addLayout(alt_header)

        self.lines_scroll = QScrollArea()
        self.lines_scroll.setWidgetResizable(True)
        self.lines_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.lines_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lines_scroll.setMinimumHeight(166)
        self.lines_scroll.setMaximumHeight(236)
        self.lines_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.lines_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.lines_container = make_transparent(QWidget())
        self.lines_layout = QVBoxLayout(self.lines_container)
        self.lines_layout.setContentsMargins(0, 0, 2, 0)
        self.lines_layout.setSpacing(6)
        self.lines_empty = QLabel("Analysis lines will appear here.")
        self.lines_empty.setProperty("role", "secondary")
        self.lines_layout.addWidget(self.lines_empty)
        self.lines_layout.addStretch(1)
        self.lines_scroll.setWidget(self.lines_container)
        self.body.addWidget(self.lines_scroll)

    # -------------------------------------------------------------- public API
    def set_engine_missing(self) -> None:
        if self._analysis is None and not self.spinner._active:
            self.status_label.setText("Stockfish missing")
            self.move_sub.setText("Install Stockfish in Settings → Engine")

    def set_idle(self, message: str, active: bool = False) -> None:
        if active:
            self.spinner.set_active(True)
            self.status_label.setText("Thinking…")
            self.depth_badge.setText("Depth —")
        else:
            self.spinner.set_active(False)
            self.status_label.setText(message)
            self.depth_badge.setText("Depth —")

    def update_analysis(
        self,
        analysis: AnalysisSnapshot | None,
        active: bool,
        idle_text: str = "Idle",
    ) -> None:
        self._analysis = analysis
        self.spinner.set_active(bool(active))
        if analysis is None:
            self.status_label.setText("Thinking…" if active else idle_text)
            self.depth_badge.setText("Depth —")
            self.big_move.setText("—")
            self.move_sub.setText("Analysing the current position…" if active else "Start scanning to analyse the board")
            self.eval_label.setText("—")
            self.eval_summary.setText("Waiting for analysis")
            self.eval_bar.set_eval(None, None, False)
            self.stat_depth.set_value("—")
            self.stat_time.set_value("—")
            self.stat_nodes.set_value("—")
            self.pv_label.setText("—")
            self._set_lines([])
            return

        self.status_label.setText("Thinking…" if active else "Ready")
        self.depth_badge.setText(f"Depth {analysis.depth}" if analysis.depth else "Depth —")
        play_san = analysis.play_move_san or analysis.best_move_san or "—"
        self.big_move.setText(play_san)
        uci = analysis.play_move_uci or analysis.best_move_uci or ""
        if len(uci) >= 4:
            promo = f" = {uci[4].upper()}" if len(uci) >= 5 else ""
            self.move_sub.setText(f"{uci[:2]} → {uci[2:4]}{promo}   ·   {analysis.engine_name}")
        else:
            self.move_sub.setText(analysis.engine_name)
        self.eval_label.setText(analysis.eval_text if analysis.lines else "—")
        self.eval_bar.set_eval(analysis.eval_cp, analysis.mate_in, available=bool(analysis.lines))
        self.eval_summary.setText(_eval_summary(analysis.eval_cp, analysis.mate_in, bool(analysis.lines)))
        self.stat_depth.set_value(f"{analysis.depth}" + (f" / {analysis.seldepth}" if analysis.seldepth else ""))
        self.stat_time.set_value(f"{analysis.time_s:.2f}s" if analysis.time_s > 0 else "—")
        self.stat_nodes.set_value(format_nodes(analysis.nodes) if analysis.nodes else "—")
        top = analysis.best_line
        self._set_pv(analysis, top)
        self._set_lines(analysis.lines, play_uci=analysis.play_move_uci, final=analysis.complete)

    def update_action(self, mode: str, planned_san: str | None, automation_state: str, running: bool, mouse_enabled: bool) -> None:
        """Show/hide the explicit Play button depending on mode and state."""
        if mode == "analysis" or not planned_san:
            self.play_btn.setVisible(False)
            return
        visible = False
        enabled = running and mouse_enabled
        text = f"Play {planned_san}"
        tooltip = ""
        if mode == "assist" and automation_state == "assist_ready":
            visible = True
            text = f"Play {planned_san}"
            tooltip = "Confirm and execute this move on the captured board"
            if not running:
                tooltip = "Press Start first to track and verify the board"
        elif mode == "automatic" and automation_state in ("confirm", "waiting_delay"):
            visible = True
            text = f"Play {planned_san} now"
            tooltip = "Execute the recommended move immediately"
            if not mouse_enabled:
                tooltip = "Mouse control is disabled in Settings"
        self.play_btn.setVisible(visible)
        self.play_btn.setEnabled(enabled)
        self.play_btn.setText(text)
        self.play_btn.setToolTip(tooltip)
        color = tokens().accent if enabled else tokens().palette.muted
        self.play_btn.setIcon(QIcon(icon_pixmap("play", color, 14)))

    # ---------------------------------------------------------------- internals
    def _set_pv(self, analysis: AnalysisSnapshot, top: CandidateLine | None) -> None:
        if top is None or not top.pv_san:
            self.pv_label.setText("—")
            return
        try:
            board = chess.Board(analysis.fen)
            move_no = board.fullmove_number
            white_to_move = board.turn == chess.WHITE
        except Exception:
            move_no = 1
            white_to_move = True
        parts: list[str] = []
        current_no = move_no
        white = white_to_move
        for san in top.pv_san[:10]:
            if white:
                parts.append(f"{current_no}. {san}")
            else:
                if not parts:
                    parts.append(f"{current_no}… {san}")
                else:
                    parts.append(san)
            if not white:
                current_no += 1
            white = not white
        text = " ".join(parts)
        if len(top.pv_san) > 10:
            text += " …"
        self.pv_label.setText(text)

    def _clear_lines(self) -> None:
        while self.lines_layout.count():
            item = self.lines_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _set_lines(self, lines: list[CandidateLine], play_uci: str | None = None, final: bool = False) -> None:
        signature = tuple((l.rank, l.move_uci, l.score_text, l.depth if final else 0) for l in lines) + (play_uci,)
        if signature == self._lines_signature:
            return
        self._lines_signature = signature
        self._clear_lines()
        self.lines_count.setText(str(len(lines)) if lines else "0")
        if not lines:
            empty = QLabel("Analysis lines will appear here.")
            empty.setProperty("role", "secondary")
            self.lines_layout.addWidget(empty)
            self.lines_layout.addStretch(1)
            return
        for line in lines[:8]:
            selected = play_uci is not None and line.move_uci == play_uci and line.rank == 1
            row = _LineRow(line.rank, line, selected=selected)
            self.lines_layout.addWidget(row)
        self.lines_layout.addStretch(1)

    def refresh_theme(self) -> None:
        t = tokens()
        for i in range(self.body.count()):
            pass
        # re-color separators inside the stats inset
        for sep in self.findChildren(QFrame):
            if sep.property("statsep") == "true":
                sep.setStyleSheet(f"background-color: {t.palette.divider};")
        self.play_btn.setIcon(QIcon(icon_pixmap("play", t.accent, 14)))


class MiniMeter(QWidget):
    """Compact CPU/RAM meter for the history card footer."""

    def __init__(self, icon_name: str, label_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._label = label_text
        self._value = 0.0
        self._text = "—"
        self.setMinimumHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme_manager.changed.connect(self.update)

    def set_value(self, value: float, text: str | None = None) -> None:
        self._value = max(0.0, min(100.0, float(value)))
        self._text = text if text is not None else f"{self._value:.0f}%"
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pm = icon_pixmap(self._icon_name, p.text_tertiary, 14)
        painter.drawPixmap(0, 6, pm)
        font = QFont(self.font())
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.6))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(qc(p.text_tertiary))
        fm = painter.fontMetrics()
        painter.drawText(QRectF(20, 0, 34, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._label)
        bar_x = 56.0
        bar_w = max(24.0, self.width() - bar_x - 40.0)
        bar = QRectF(bar_x, self.height() / 2.0 - 2.5, bar_w, 5.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qc(p.inset_bg))
        painter.drawRoundedRect(bar, 2.5, 2.5)
        fill_w = bar.width() * self._value / 100.0
        # colour shifts greener→amber→red based on load
        if self._value < 55:
            color = qc(p.success)
        elif self._value < 80:
            color = qc(p.warning)
        else:
            color = qc(p.danger)
        if fill_w > 1.5:
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(bar.x(), bar.y(), max(3.0, fill_w), bar.height()), 2.5, 2.5)
        painter.setPen(qc(p.text_secondary))
        painter.drawText(QRectF(self.width() - 38, 0, 38, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self._text)
        painter.end()


class HistoryCard(GlassCard):
    """Scrollable SAN move history plus CPU / RAM meters."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, radius=22, padding=16, spacing=8)
        self._records: list[MoveRecord] = []
        self._build_ui()

    def _build_ui(self) -> None:
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Move History")
        title.setProperty("role", "heading")
        header.addWidget(title)
        header.addStretch(1)
        self.count_badge = QLabel("0 moves")
        self.count_badge.setProperty("role", "badge")
        header.addWidget(self.count_badge)
        self.body.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(110)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.container = make_transparent(QWidget())
        self.rows_layout = QVBoxLayout(self.container)
        self.rows_layout.setContentsMargins(0, 0, 2, 0)
        self.rows_layout.setSpacing(4)
        self.empty_label = QLabel("Moves will appear here as the game progresses.")
        self.empty_label.setProperty("role", "secondary")
        self.empty_label.setWordWrap(True)
        self.rows_layout.addWidget(self.empty_label)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        self.body.addWidget(self.scroll, 1)

        self.body.addWidget(hline())
        meters = QHBoxLayout()
        meters.setContentsMargins(0, 0, 0, 0)
        meters.setSpacing(14)
        self.cpu_meter = MiniMeter("cpu", "CPU")
        self.ram_meter = MiniMeter("memory", "RAM")
        meters.addWidget(self.cpu_meter, 1)
        meters.addWidget(self.ram_meter, 1)
        self.body.addLayout(meters)

    def _clear(self) -> None:
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def set_history(self, records: list[MoveRecord]) -> None:
        self._records = list(records)
        self._clear()
        n = len(self._records)
        self.count_badge.setText(f"{n} move" + ("" if n == 1 else "s"))
        if not self._records:
            self.empty_label = QLabel("Moves will appear here as the game progresses.")
            self.empty_label.setProperty("role", "secondary")
            self.empty_label.setWordWrap(True)
            self.rows_layout.addWidget(self.empty_label)
            self.rows_layout.addStretch(1)
            return
        # Pair white/black moves. Handle PGN positions that start with black.
        rows: list[tuple[int, MoveRecord | None, MoveRecord | None]] = []
        current_no: int | None = None
        pending_white: MoveRecord | None = None
        for rec in self._records:
            try:
                board = chess.Board(rec.fen_after)
                # Move number of the move just played.
                move_no = board.fullmove_number - (1 if board.turn == chess.WHITE else 0)
            except Exception:
                move_no = (rec.ply + 1) // 2
            if rec.color == "white":
                rows.append((max(1, move_no), rec, None))
            else:
                if rows and rows[-1][1] is not None and rows[-1][0] == move_no and rows[-1][2] is None and len(rows) > 0 and rec.ply > 1 and self._records[rec.ply - 2].color == "white":
                    no, w, _ = rows[-1]
                    rows[-1] = (no, w, rec)
                else:
                    rows.append((max(1, move_no), None, rec))
        last_index = len(rows) - 1
        for i, (no, white, black) in enumerate(rows[-40:]):
            row = make_transparent(QWidget())
            lay = QHBoxLayout(row)
            lay.setContentsMargins(8, 4, 8, 4)
            lay.setSpacing(10)
            no_lbl = QLabel(f"{no}.")
            no_lbl.setProperty("role", "secondary")
            no_lbl.setFixedWidth(30)
            no_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lay.addWidget(no_lbl)
            w_lbl = QLabel(white.san if white else "…")
            w_lbl.setMinimumWidth(52)
            b_lbl = QLabel(black.san if black else "")
            b_lbl.setMinimumWidth(52)
            is_last_white = black is None and white is not None and (len(self._records) > 0 and self._records[-1] is white)
            is_last_black = black is not None and len(self._records) > 0 and self._records[-1] is black
            f = w_lbl.font()
            f.setWeight(QFont.Weight.DemiBold)
            w_lbl.setFont(f)
            b_lbl.setFont(f)
            if is_last_white or is_last_black:
                for lbl, active in ((w_lbl, is_last_white), (b_lbl, is_last_black)):
                    if active:
                        lbl.setStyleSheet(
                            f"background-color: {tokens().accent_soft}; color: {tokens().palette.text}; "
                            "border-radius: 7px; padding: 2px 8px;"
                        )
                    else:
                        lbl.setStyleSheet("padding: 2px 8px;")
            else:
                w_lbl.setStyleSheet("padding: 2px 8px;")
                b_lbl.setStyleSheet("padding: 2px 8px;")
            if white is None:
                w_lbl.setStyleSheet("padding: 2px 8px; color: " + tokens().palette.muted + ";")
            lay.addWidget(w_lbl)
            lay.addWidget(b_lbl)
            lay.addStretch(1)
            self.rows_layout.addWidget(row)
        self.rows_layout.addStretch(1)
        from PySide6.QtCore import QTimer

        QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_resources(self, data: dict) -> None:
        cpu = float(data.get("cpu", 0.0))
        ram = float(data.get("ram", 0.0))
        proc = float(data.get("process_mb", 0.0))
        self.cpu_meter.set_value(cpu, f"{cpu:.0f}%")
        self.ram_meter.set_value(ram, f"{ram:.0f}%")
        self.ram_meter.setToolTip(f"System RAM {ram:.0f}% · ChessAI uses {proc:.0f} MB")
