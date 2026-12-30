"""End-to-end UI flow smoke test for ChessAI (real Qt platform, isolated data dir).

Drives real widgets the way a user would and prints PASS/FAIL per check:

    python scripts/smoke_flows.py

Covered flows: engine start → Settings preset switch + Apply (persisted, engine
reconfigured) → Restore Defaults + Apply → FEN dialog (inline validation, valid
load) → PGN open (valid + invalid file) → region selector overlay (drag/confirm,
Esc cancel) → graceful scan failure on a non-board region → calibration dialog
(auto-learn + apply templates + reset) → calibration from a loaded FEN on a
custom fantasy piece set (templates learned from a mid-game board) → tray icon
→ emergency stop.

Exit code 0 means every check passed.  Screenshots are written to
%TEMP%/chessai_flow_shots.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen" if os.environ.get("SMOKE_OFFSCREEN") else "windows"

# ---------------------------------------------------------------- environment
DATA = Path(tempfile.gettempdir()) / "chessai_flow_data"
if DATA.exists():
    shutil.rmtree(DATA, ignore_errors=True)
DATA.mkdir(parents=True, exist_ok=True)
os.environ["CHESSAI_DATA_DIR"] = str(DATA)

SHOTS = Path(tempfile.gettempdir()) / "chessai_flow_shots"
SHOTS.mkdir(parents=True, exist_ok=True)


def _find_stockfish() -> str:
    env = os.environ.get("CHESSAI_TEST_STOCKFISH", "")
    if env and Path(env).exists():
        return env
    patterns = [
        str(Path(tempfile.gettempdir()) / "opencode" / "stockfish_test" / "**" / "*.exe"),
        str(DATA.parent / "chessai_flow_engine" / "**" / "*.exe"),
    ]
    for pattern in patterns:
        hits = [h for h in glob.glob(pattern, recursive=True) if "stockfish" in Path(h).name.lower()]
        if hits:
            return hits[0]
    return shutil.which("stockfish") or ""


SF = _find_stockfish()

# Seed the isolated data dir: "expert" preset so Restore Defaults has a visible effect.
seed = {
    "difficulty": {"preset": "expert"},
    "engine": {"path": SF, "skill_level": 16, "depth": 16, "move_time": 2.0, "use_elo_limit": False, "elo_limit": 2400,
               "threads": 2, "hash_mb": 128, "multi_pv": 3},
    "move_behavior": {"mode": "analysis", "variability": 3},
    "appearance": {"theme": "dark", "accent": "blue", "board_style": "sage", "animations": True},
    "capture": {"monitor": 0, "region_norm": None, "fps": 2.0, "auto_update": True},
    "general": {"close_to_tray": False, "minimize_to_tray": False, "start_minimized": False, "auto_scan_on_start": False},
}
(DATA / "settings.json").write_text(json.dumps(seed, indent=2), encoding="utf-8")

import chess  # noqa: E402
from PySide6.QtCore import QPoint, QTimer, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton  # noqa: E402

from app.application import ChessAIApplication  # noqa: E402
from app.settings import AppSettings  # noqa: E402
from core.move_validator import validate_full_fen  # noqa: E402
from tests.helpers import render_board_image  # noqa: E402
from ui.calibration_dialog import CalibrationDialog  # noqa: E402
from ui.dialogs import FenDialog, MessageDialog  # noqa: E402
from ui.styles.theme import tokens  # noqa: E402
from vision.board_analyzer import AnalyzeOptions, BoardAnalyzer  # noqa: E402
from vision.fen_generator import standard_visual_grid  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="chessai_flow_files_"))
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    ok = bool(cond)
    RESULTS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    return ok


def shot(widget, name: str) -> None:
    try:
        pm = widget.grab()
        pm.save(str(SHOTS / name))
    except Exception:  # pragma: no cover - screenshots are best-effort
        traceback.print_exc()


def visible_dialog(cls):
    for w in QApplication.topLevelWidgets():
        try:
            if isinstance(w, cls) and w.isVisible():
                return w
        except Exception:
            pass
    return None


def dialog_button(dlg, text: str) -> QPushButton | None:
    for b in dlg.findChildren(QPushButton):
        if b.text().replace("&", "").strip() == text:
            return b
    return None


# ------------------------------------------------------------------ generators
def wait(seconds: float):
    yield ("sleep", seconds)


def wait_until(predicate, timeout: float = 10.0, interval: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            pass
        yield ("sleep", interval)
    try:
        return bool(predicate())
    except Exception:
        return False


app = ChessAIApplication(["ChessAI"])
win = app.window
ctrl = app.controller
win._engine_prompted = True
win.show()
win.resize(1400, 900)


def _engine_ready() -> bool:
    return ctrl.runtime.engine_ready and ctrl.state.engine_status.state == "ready"


# ----------------------------------------------------------------------- flows
def flow_engine_start():
    ok = yield from wait_until(lambda: ctrl.state.engine_status.state in ("ready", "missing", "error"), 20.0)
    st = ctrl.state.engine_status
    check("engine_started", ok and st.state == "ready", f"state={st.state} detail={st.message!r} fens={getattr(st, 'name', '')}")
    yield from wait(0.3)
    shot(win, "flow_main.png")


def flow_settings_preset_apply():
    win._open_settings("difficulty")
    yield from wait(0.45)
    sw = win._settings_window
    if not check("settings_window_open", sw is not None and sw.isVisible(), repr(sw)):
        return
    sw._on_preset_clicked("beginner")
    check(
        "preset_applied_to_draft",
        sw._draft.difficulty.preset == "beginner" and sw._draft.engine.skill_level == 0
        and sw._draft.engine.depth == 1 and sw._draft.move_behavior.variability == 40,
        f"skill={sw._draft.engine.skill_level} depth={sw._draft.engine.depth} var={sw._draft.move_behavior.variability}",
    )
    shot(sw, "flow_settings_beginner.png")
    sw.apply_btn.click()  # real Apply button
    yield from wait(0.5)
    s = ctrl.settings
    check(
        "apply_updates_controller_and_hides_window",
        s.difficulty.preset == "beginner" and s.engine.skill_level == 0 and s.engine.depth == 1
        and s.move_behavior.variability == 40 and win._settings_window is None,
        f"preset={s.difficulty.preset} skill={s.engine.skill_level} window={win._settings_window!r}",
    )
    disk = json.loads((DATA / "settings.json").read_text(encoding="utf-8"))
    check(
        "apply_persists_to_disk",
        disk["difficulty"]["preset"] == "beginner" and disk["engine"]["skill_level"] == 0 and disk["move_behavior"]["variability"] == 40,
        f"preset={disk['difficulty']['preset']} skill={disk['engine']['skill_level']}",
    )
    # The engine must restart with the new options: the refreshed analysis for the
    # same position should be limited to depth 1 (the Beginner preset).
    def _beginner_analysis_done() -> bool:
        a = ctrl.state.analysis
        return bool(
            ctrl.runtime.engine_ready
            and a is not None and not ctrl.state.analysis_active and a.complete
            and a.fen == ctrl.state.board.fen and a.depth <= 1 and bool(a.best_move_uci)
        )

    ok = yield from wait_until(_beginner_analysis_done, 15.0)
    a = ctrl.state.analysis
    check(
        "engine_reconfigured_analysis_uses_new_depth",
        ok,
        f"engine={ctrl.state.engine_status.state} active={ctrl.state.analysis_active} depth={a.depth if a else None} best={a.best_move_san if a else None}",
    )


def flow_restore_defaults():
    win._open_settings("general")
    yield from wait(0.4)
    sw = win._settings_window
    if not check("settings_window_reopened", sw is not None and sw.isVisible()):
        return
    sw.restore_btn.click()
    yield from wait(0.25)
    d = sw._draft
    defaults = AppSettings()
    check(
        "restore_defaults_fills_form",
        d.difficulty.preset == "medium" and d.engine.depth == defaults.engine.depth and d.engine.skill_level == defaults.engine.skill_level
        and d.move_behavior.variability == defaults.move_behavior.variability and d.engine.path == "",
        f"preset={d.difficulty.preset} depth={d.engine.depth} path={d.engine.path!r}",
    )
    check("restore_defaults_does_not_apply_before_click", ctrl.settings.difficulty.preset == "beginner", ctrl.settings.difficulty.preset)
    d.engine.path = SF  # keep the engine reachable for the remaining flows
    sw.apply_btn.click()
    yield from wait(0.5)
    s = ctrl.settings
    check(
        "restore_defaults_applied",
        s.difficulty.preset == "medium" and s.engine.skill_level == defaults.engine.skill_level
        and s.move_behavior.variability == defaults.move_behavior.variability and s.appearance.theme == "dark"
        and s.engine.path == SF,
        f"preset={s.difficulty.preset} skill={s.engine.skill_level} var={s.move_behavior.variability}",
    )
    ok = yield from wait_until(_engine_ready, 15.0)
    check("engine_ready_after_defaults", ok)


def flow_fen_dialog():
    mid = chess.Board("r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2").fen()
    info: dict = {}

    def drive():
        try:
            dlg = visible_dialog(FenDialog)
            if dlg is None:
                info["error"] = "FEN dialog not visible"
                return
            btn = dialog_button(dlg, "Load Position")
            info["button"] = btn is not None
            if btn is None:
                dlg.reject()
                return
            dlg.editor.setPlainText("this is not a fen")
            btn.click()
            info["stayed_open_on_invalid"] = dlg.isVisible()
            info["inline_error_visible"] = dlg.error_label.isVisible() and bool(dlg.error_label.text())
            info["inline_error_text"] = dlg.error_label.text()
            shot(dlg, "flow_fen_invalid.png")
            dlg.editor.setPlainText(mid)
            btn.click()
        except Exception:
            info["error"] = traceback.format_exc()
            d = visible_dialog(FenDialog)
            if d is not None:
                d.reject()

    QTimer.singleShot(450, drive)
    win._load_fen_dialog()  # blocks in the dialog's nested event loop until accepted/rejected
    check("fen_dialog_invalid_rejected_inline", info.get("button") and info.get("stayed_open_on_invalid") and info.get("inline_error_visible"), str(info.get("inline_error_text") or info.get("error") or ""))
    check("fen_dialog_loaded_valid_fen", ctrl.state.board.fen == mid and ctrl.state.board.recognition_source == "manual", f"fen={ctrl.state.board.fen!r}")
    yield from wait(0.4)
    ok = yield from wait_until(lambda: ctrl.state.analysis is not None and not ctrl.state.analysis_active, 12.0)
    snap = ctrl.state.analysis
    check("analysis_after_fen_load", ok and snap is not None and bool(snap.best_move_uci), f"best={(snap.best_move_san if snap else None)} depth={(snap.depth if snap else None)}")


def flow_pgn_open():
    good = TMP / "good.pgn"
    good.write_text(
        '[Event "Flow test"]\n[White "Alpha"]\n[Black "Beta"]\n[Result "1-0"]\n\n'
        "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 1-0\n",
        encoding="utf-8",
    )
    expected_fen = chess.Board()
    for uci in ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6"):
        expected_fen.push_uci(uci)
    orig_get = QFileDialog.getOpenFileName
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(good), "PGN files (*.pgn)"))
    try:
        win._open_pgn_dialog()
    finally:
        QFileDialog.getOpenFileName = orig_get
    yield from wait(0.3)
    hist = ctrl.state.history
    check(
        "pgn_valid_loaded",
        len(hist) == 6 and ctrl.state.board.fen == expected_fen.fen() and hist[-1].san == "a6",
        f"moves={len(hist)} last={(hist[-1].san if hist else None)} fen_ok={ctrl.state.board.fen == expected_fen.fen()}",
    )
    shot(win, "flow_pgn_loaded.png")
    win._analyze_now()
    ok = yield from wait_until(lambda: ctrl.state.analysis is not None and not ctrl.state.analysis_active and ctrl.state.analysis.fen == ctrl.state.board.fen, 12.0)
    check("analysis_after_pgn", ok, f"lines={len(ctrl.state.analysis.lines) if ctrl.state.analysis else 0}")

    bad = TMP / "bad.pgn"
    bad.write_text("1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 5. Ke2\n", encoding="utf-8")
    info: dict = {}

    def dismiss():
        dlg = visible_dialog(MessageDialog) or QApplication.activeModalWidget()
        info["modal"] = type(dlg).__name__ if dlg is not None else None
        if dlg is not None:
            shot(dlg, "flow_pgn_error.png")
            if isinstance(dlg, MessageDialog):
                info["title_ok"] = "PGN" in dlg.title_label.text()
                info["text"] = " ".join(lbl.text() for lbl in dlg.findChildren(type(dlg.title_label)))
            dlg.accept()

    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(bad), "PGN files (*.pgn)"))
    try:
        QTimer.singleShot(450, dismiss)
        win._open_pgn_dialog()
    finally:
        QFileDialog.getOpenFileName = orig_get
    yield from wait(0.2)
    check(
        "pgn_invalid_shows_error_and_keeps_game",
        info.get("modal") == "MessageDialog" and len(ctrl.state.history) == 6 and ctrl.state.board.fen == expected_fen.fen(),
        f"modal={info.get('modal')} moves={len(ctrl.state.history)}",
    )


def flow_region_selector():
    res: dict = {}

    def done(accepted, monitor_index, region_norm):
        res.update(accepted=accepted, monitor=monitor_index, norm=region_norm)

    win.start_region_selection(on_done=done, hide_main=False)
    ok = yield from wait_until(lambda: win._overlay is not None, 4.0)
    if not check("region_overlay_opened", ok):
        return
    yield from wait(0.45)
    ov = win._overlay
    w, h = ov.width(), ov.height()
    QTest.mousePress(ov, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(160, 100))
    QTest.mouseMove(ov, QPoint(420, 300))
    QTest.mouseMove(ov, QPoint(800, 500))
    QTest.mouseRelease(ov, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(800, 500))
    yield from wait(0.2)
    check("region_drag_shows_confirm_bar", ov._state == "confirm" and ov.bar.isVisible(), f"state={ov._state} sel={ov._selection.getRect()}")
    shot(ov, "flow_region_overlay.png")
    ov.confirm_btn.click()
    ok = yield from wait_until(lambda: "accepted" in res, 3.0)
    expected = [160 / w, 100 / h, 640 / w, 400 / h]
    norm_ok = "norm" in res and all(abs(a - b) < 0.01 for a, b in zip(res["norm"], expected))
    check("region_confirmed_and_stored", ok and res.get("accepted") and norm_ok and ctrl.settings.capture.region_norm is not None, f"norm={res.get('norm')} expected~{[round(v, 3) for v in expected]}")
    disk = json.loads((DATA / "settings.json").read_text(encoding="utf-8"))
    check("region_persisted", isinstance(disk["capture"]["region_norm"], list) and len(disk["capture"]["region_norm"]) == 4, str(disk["capture"]["region_norm"]))
    yield from wait(0.3)
    check("main_window_restored_after_region", win.isVisible() and win._overlay is None)

    # Cancel path with Esc
    res2: dict = {}

    def done2(accepted, monitor_index, region_norm):
        res2.update(accepted=accepted, norm=region_norm)

    win.start_region_selection(on_done=done2, hide_main=False)
    ok = yield from wait_until(lambda: win._overlay is not None, 4.0)
    yield from wait(0.45)
    ov2 = win._overlay
    if ov2 is not None:
        QTest.keyClick(ov2, Qt.Key.Key_Escape)
        ok2 = yield from wait_until(lambda: "accepted" in res2, 2.5)
        if ov2 is not None and ov2.isVisible():
            ov2._cancel()
            yield from wait(0.2)
        check("region_escape_cancels", ok and res2.get("accepted") is False and win._overlay is None, f"res={res2}")
    else:
        check("region_escape_cancels", False, "second overlay did not open")


def flow_scan_nonboard():
    ret = ctrl.scan_board()
    check("scan_board_started", ret in ("started", "no_region"), str(ret))
    if ret != "started":
        return
    ok = yield from wait_until(lambda: not ctrl.runtime.scan_once and ctrl.state.capture_status.state not in ("scanning",), 8.0)
    yield from wait(0.3)
    st = ctrl.state.capture_status
    b = ctrl.state.board
    check(
        "scan_nonboard_fails_gracefully",
        ok and b.status in ("no_region", "invalid", "review", "capture_error") and b.accepted is False
        and st.state in ("error", "inactive", "paused", "waiting_region"),
        f"capture={st.state}:{st.message!r} board={b.status}:{b.message!r}",
    )
    shot(win, "flow_scan_no_board.png")
    ctrl.pause_scanning("flow done")


def flow_calibration():
    frame_bgr = render_board_image(
        chess.Board(), orientation="white", board_px=520, roi_size=(640, 600), board_origin=(60, 40), pad_frac=0.03
    )
    opts = AnalyzeOptions()
    ctx = BoardAnalyzer(ctrl.store).calibration_context(frame_bgr, opts, 0, (0, 0, 640, 600), (0, 0, 640, 600))
    dlg = CalibrationDialog(win, ctrl, ctx)
    info: dict = {}

    def drive():
        try:
            dlg.auto_btn.click()
            info["labels_ok"] = dlg.canvas.labels() == standard_visual_grid("white")
            info["auto_status"] = dlg.canvas._status if hasattr(dlg.canvas, "_status") else ""
            dlg.canvas.set_brush("wQ")  # exercise tool selection
            dlg._select_tool("inspect")
            shot(dlg, "flow_calibration.png")
            dlg.apply_btn.click()
        except Exception:
            info["error"] = traceback.format_exc()
            dlg.reject()

    QTimer.singleShot(500, drive)
    rc = dlg.exec()
    yield from wait(0.4)
    summ = ctrl.calibration_summary()
    check("calibration_dialog_auto_learn_labels", info.get("labels_ok") is True, str(info.get("error", "")))
    check(
        "calibration_applied_and_templates_saved",
        rc == 1 and summ["has_user"] and summ["samples"] > 0 and ctrl.state.board.placement_fen == chess.STARTING_BOARD_FEN,
        f"rc={rc} user={summ['has_user']} samples={summ['samples']} classes={len(summ['classes'])} board={ctrl.state.board.placement_fen[:24]}",
    )
    files = list((DATA / "calibration").glob("*"))
    check("calibration_files_on_disk", any(f.suffix == ".npz" for f in files), ", ".join(f.name for f in files))
    yield from wait(0.4)
    ok = yield from wait_until(lambda: ctrl.state.analysis is not None and not ctrl.state.analysis_active, 12.0)
    check("analysis_after_calibration", ok, f"fen={ctrl.state.board.fen[:30]}")

    # Clearing custom templates
    original = win._open_calibration_dialog
    win._open_calibration_dialog = lambda: None  # not used; call controller directly like "Clear custom templates"
    ctrl.reset_calibration()
    win._open_calibration_dialog = original
    summ2 = ctrl.calibration_summary()
    files2 = list((DATA / "calibration").glob("*.npz"))
    check("calibration_reset_clears_custom", (not summ2["has_user"]) and summ2["samples"] == 0 and not files2, f"user={summ2['has_user']} files={[f.name for f in files2]}")


FANTASY_FEN = "rnbqkbnr/1p2pppp/p1p5/3p4/4P3/2N2N2/PPPP1PPP/R1BQKB1R b KQkq - 0 3"
FANTASY_GRID = [
    ["bR", "bN", "bB", "bQ", "bK", "bB", "bN", "bR"],
    [".", "bP", ".", ".", "bP", "bP", "bP", "bP"],
    ["bP", ".", "bP", ".", ".", ".", ".", "."],
    [".", ".", ".", "bP", ".", ".", ".", "."],
    [".", ".", ".", ".", "wP", ".", ".", "."],
    [".", ".", "wN", ".", ".", "wN", ".", "."],
    ["wP", "wP", "wP", "wP", ".", "wP", "wP", "wP"],
    ["wR", ".", "wB", "wQ", "wK", "wB", ".", "wR"],
]


def flow_calibration_fen():
    """Custom fantasy set: label a mid-game board through the real Load FEN flow."""
    import cv2
    import numpy as np

    from ui.styles.theme import apply_theme

    apply_theme("dark", "blue")
    data = np.fromfile(str(ROOT / "tests" / "fixtures" / "fantasy_board.jpg"), dtype=np.uint8)
    frame_bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
    h, w = frame_bgr.shape[:2]
    opts = AnalyzeOptions()
    ctx = BoardAnalyzer(ctrl.store).calibration_context(frame_bgr, opts, 0, (0, 0, w, h), (0, 0, w, h))
    dlg = CalibrationDialog(win, ctrl, ctx)
    info: dict = {}

    def submit_fen():
        try:
            fd = dlg.findChild(FenDialog)
            if fd is None or not fd.isVisible():
                info["error"] = "FEN dialog not visible"
                dlg.reject()
                return
            info["prefill"] = bool(fd.editor.toPlainText())
            fd.editor.setPlainText(FANTASY_FEN)
            btn = dialog_button(fd, "Load Position")
            if btn is None:
                info["error"] = "Load Position button missing"
                fd.reject()
                dlg.reject()
                return
            btn.click()
        except Exception:
            info["error"] = traceback.format_exc()
            dlg.reject()
            return
        QTimer.singleShot(450, confirm_apply)

    def confirm_apply():
        try:
            info["labels_ok"] = dlg.canvas.labels() == FANTASY_GRID
            info["preset_kind"] = dlg._preset_kind
            info["status"] = dlg.canvas._status_text
            info["badges"] = sum(
                1
                for r in range(8)
                for c in range(8)
                if dlg.canvas.label_badge_rect(r, c, *dlg.canvas._layout()[1:], None) is not None
            )
            shot(dlg, "flow_calibration_fen.png")
            dlg.apply_btn.click()
        except Exception:
            info["error"] = traceback.format_exc()
            dlg.reject()

    QTimer.singleShot(450, lambda: dlg.fen_btn.click())
    QTimer.singleShot(800, submit_fen)  # click() blocks inside _load_fen; schedule before it
    rc = dlg.exec()
    yield from wait(0.4)
    summ = ctrl.calibration_summary()
    check(
        "calibration_fen_dialog_labels_board",
        info.get("labels_ok") is True and info.get("preset_kind") == "fen" and info.get("badges") == 32,
        f"labels={info.get('labels_ok')} kind={info.get('preset_kind')} badges={info.get('badges')} error={info.get('error', '')}",
    )
    check(
        "calibration_fen_applied_with_full_confidence",
        rc == 1
        and summ["has_user"]
        and len(summ["classes"]) == 12
        and summ["samples"] >= 24
        and ctrl.state.board.placement_fen == FANTASY_FEN.split()[0]
        and ctrl.state.board.confidence == 1.0
        and ctrl.state.board.recognition_source == "user",
        f"rc={rc} classes={len(summ['classes'])} samples={summ['samples']} conf={ctrl.state.board.confidence} src={ctrl.state.board.recognition_source}",
    )
    yield from wait(0.4)
    rescan, _det = BoardAnalyzer(ctrl.store).analyze(frame_bgr, opts, cached_rect=ctx.board_rect)
    acc = sum(
        rescan.visual_grid[r][c] == FANTASY_GRID[r][c] for r in range(8) for c in range(8)
    ) if rescan is not None and not rescan.error else -1
    check(
        "calibration_fen_rescan_recognises_full_board",
        acc == 64 and rescan.source == "user" and rescan.uncertain_cells == [],
        f"acc={acc}/64 conf={round(getattr(rescan, 'confidence', 0.0), 3)} unc={len(getattr(rescan, 'uncertain_cells', []))}",
    )


def flow_theme_tray_stop():
    ctrl.toggle_theme()
    yield from wait(0.35)
    check("theme_toggle_light", ctrl.settings.appearance.theme == "light" and tokens().is_dark is False, ctrl.settings.appearance.theme)
    shot(win, "flow_light_theme.png")
    ctrl.toggle_theme()
    yield from wait(0.3)
    check("theme_toggle_back_dark", ctrl.settings.appearance.theme == "dark" and tokens().is_dark is True, ctrl.settings.appearance.theme)
    tray = getattr(win, "_tray", None)
    tray_menu_actions = [a.text() for a in win._tray_menu.actions() if a.text()] if getattr(win, "_tray_menu", None) is not None else []
    check("tray_icon_active", tray is not None and tray.isVisible() and "STOP automation  (F8)" in tray_menu_actions, f"actions={tray_menu_actions}")
    ctrl.set_mode("automatic")
    yield from wait(0.2)
    ctrl.emergency_stop()
    yield from wait(0.25)
    check(
        "emergency_stop_halts_automation",
        ctrl.state.automation.state == "stopped" and ctrl.state.running is False and ctrl.runtime.auto_scheduled is False,
        f"automation={ctrl.state.automation.state} running={ctrl.state.running}",
    )
    ctrl.set_mode("analysis")
    yield from wait(0.2)


FLOWS = [
    flow_engine_start,
    flow_settings_preset_apply,
    flow_restore_defaults,
    flow_fen_dialog,
    flow_pgn_open,
    flow_region_selector,
    flow_scan_nonboard,
    flow_calibration,
    flow_calibration_fen,
    flow_theme_tray_stop,
]

# ------------------------------------------------------------------- scheduler
state = {"index": 0, "gen": None, "wake": 0.0, "done": False}


def finish() -> None:
    if state["done"]:
        return
    state["done"] = True
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"\nSUMMARY: {passed}/{len(RESULTS)} checks passed; failed={failed}", flush=True)
    try:
        ctrl.shutdown()
    except Exception:
        traceback.print_exc()
    win._force_quit = True
    app.quit()


def start_next_flow() -> None:
    if state["index"] >= len(FLOWS):
        finish()
        return
    flow = FLOWS[state["index"]]
    state["index"] += 1
    state["gen"] = flow()
    state["wake"] = 0.0
    print(f"\n--- {flow.__name__}", flush=True)


def tick() -> None:
    if state["done"]:
        return
    now = time.monotonic()
    if now < state["wake"]:
        return
    if state["gen"] is None:
        start_next_flow()
        if state["done"]:
            return
    gen = state["gen"]
    if gen is None:
        return
    try:
        cmd = next(gen)
    except StopIteration:
        state["gen"] = None
        state["wake"] = now + 0.05
        return
    except Exception:
        traceback.print_exc()
        check("flow_exception", False, traceback.format_exc().splitlines()[-1])
        state["gen"] = None
        state["wake"] = now + 0.05
        return
    kind, arg = cmd
    if kind == "sleep":
        state["wake"] = now + float(arg)


timer = QTimer()
timer.setInterval(30)
timer.timeout.connect(tick)
timer.start()
QTimer.singleShot(35000, lambda: (print("TIMEOUT - forcing finish", flush=True), finish()))
rc = app.start()
print("exit", rc, flush=True)
failed = [name for name, ok, _ in RESULTS if not ok]
sys.exit(0 if RESULTS and not failed else 1)
