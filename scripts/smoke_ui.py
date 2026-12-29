"""Visual smoke test: opens the main window, runs one analysis and screenshots
all 8 Settings pages to %TEMP%/chessai_shots.

    python scripts/smoke_ui.py                 # dark theme (real desktop platform)
    $env:SMOKE_LIGHT="1"; python scripts/smoke_ui.py   # light theme
    $env:SMOKE_OFFSCREEN="1"; python scripts/smoke_ui.py

Set CHESSAI_TEST_STOCKFISH to a stockfish.exe to include engine analysis.
"""
import os, sys, tempfile, time, traceback, json, glob, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if 'SMOKE_OFFSCREEN' in os.environ:
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
DATA = os.path.join(tempfile.gettempdir(), 'chessai_smoke_data')
if os.path.isdir(DATA):
    shutil.rmtree(DATA, ignore_errors=True)
os.makedirs(DATA, exist_ok=True)
os.environ['CHESSAI_DATA_DIR'] = DATA
SF = os.environ.get('CHESSAI_TEST_STOCKFISH', '')
if not SF:
    hits = [h for h in glob.glob(os.path.join(tempfile.gettempdir(), 'opencode', 'stockfish_test', '**', '*.exe'), recursive=True) if 'stockfish' in os.path.basename(h).lower()]
    SF = hits[0] if hits else (shutil.which('stockfish') or '')
cfg = {'engine': {'path': SF, 'depth': 12, 'move_time': 1.0, 'threads': 2, 'hash_mb': 128, 'multi_pv': 3, 'skill_level': 20, 'use_elo_limit': False}, 'move_behavior': {'mode': 'analysis', 'variability': 0, 'require_confirmation': True, 'mouse_control_enabled': True}, 'difficulty': {'preset': 'custom'}, 'appearance': {'theme': ('light' if 'SMOKE_LIGHT' in os.environ else 'dark'), 'accent': 'blue', 'board_style': 'sage'}, 'capture': {'monitor': 0, 'region_norm': None, 'fps': 2.0, 'auto_update': True}, 'general': {'start_minimized': False}}
with open(os.path.join(DATA, 'settings.json'), 'w', encoding='utf-8') as f:
    json.dump(cfg, f, indent=2)
from PySide6.QtCore import QTimer, Qt
from app.application import ChessAIApplication

app = ChessAIApplication(['smoke'])
win = app.window
win._engine_prompted = True
win.show()
win.resize(1400, 900)
out = os.path.join(tempfile.gettempdir(), 'chessai_shots')
os.makedirs(out, exist_ok=True)
tag = 'light' if 'SMOKE_LIGHT' in os.environ else 'dark'
print('platform', app.platformName(), flush=True)

def shot(widget, name):
    try:
        pm = widget.grab()
        path = os.path.join(out, name)
        pm.save(path)
        print('saved', path, pm.size(), flush=True)
    except Exception:
        traceback.print_exc()

steps = []
def at(ms, fn):
    steps.append((ms, fn))

at(600, lambda: shot(win, f'main_initial_{tag}.png'))
at(900, lambda: app.controller.analyze_current_position())
at(3800, lambda: shot(win, f'main_analyzed_{tag}.png'))
at(4000, lambda: win._open_settings('engine'))
at(4600, lambda: shot(win._settings_window, f'page_1_engine_{tag}.png') if win._settings_window else None)
at(4800, lambda: win._settings_window._set_page(0) if win._settings_window else None)
at(5300, lambda: shot(win._settings_window, f'page_0_general_{tag}.png') if win._settings_window else None)
at(5400, lambda: win._settings_window._set_page(2) if win._settings_window else None)
at(5900, lambda: shot(win._settings_window, f'page_2_difficulty_{tag}.png') if win._settings_window else None)
at(6000, lambda: win._settings_window._set_page(3) if win._settings_window else None)
at(6500, lambda: shot(win._settings_window, f'page_3_move_{tag}.png') if win._settings_window else None)
at(6600, lambda: win._settings_window._set_page(4) if win._settings_window else None)
at(7100, lambda: shot(win._settings_window, f'page_4_capture_{tag}.png') if win._settings_window else None)
at(7200, lambda: win._settings_window._set_page(5) if win._settings_window else None)
at(7700, lambda: shot(win._settings_window, f'page_5_recognition_{tag}.png') if win._settings_window else None)
at(7800, lambda: win._settings_window._set_page(6) if win._settings_window else None)
at(8300, lambda: shot(win._settings_window, f'page_6_appearance_{tag}.png') if win._settings_window else None)
at(8400, lambda: win._settings_window._set_page(7) if win._settings_window else None)
at(8900, lambda: shot(win._settings_window, f'page_7_advanced_{tag}.png') if win._settings_window else None)
at(9300, lambda: app.quit())
for ms, fn in steps:
    QTimer.singleShot(ms, fn)
rc = app.start()
print('exit', rc, flush=True)
