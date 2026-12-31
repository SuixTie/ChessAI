# ChessAI — Vision Chess Assistant

Windows: run `Start.cmd` with Python 3.10+ on PATH. First launch installs dependencies in `.venv`. Choose Stockfish in Settings → Engine.

A Windows desktop chess assistant with a flat, transparent interface. ChessAI captures a chess board from
your screen, recognises the pieces, converts the position to FEN, evaluates it with a local
[Stockfish](https://stockfishchess.org/) engine and — only when you explicitly allow it — can play the
move with the mouse in local or offline games.

> **Fair play.** Automatic mode (mouse control) is intended only for local, offline or explicitly
> permitted games (e.g. playing against a local engine, testing, or practising on your own board).
> Do **not** use it to get assistance in online games — that violates the rules of online chess
> services. ChessAI never hides itself, bypasses anti-cheat software or automates any online account.

---

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Stockfish: download or choose manually](#stockfish-download-or-choose-manually)
- [Using ChessAI](#using-chessai)
- [Board recognition and calibration](#board-recognition-and-calibration)
- [Difficulty presets](#difficulty-presets)
- [Modes and automatic mouse play](#modes-and-automatic-mouse-play)
- [Settings reference](#settings-reference)
- [Data, logs and diagnostics](#data-logs-and-diagnostics)
- [Running the tests](#running-the-tests)
- [Building ChessAI.exe](#building-chessaiexe)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [Limitations and tips](#limitations-and-tips)
- [Credits and licences](#credits-and-licences)

---

## Features

- **Live screen capture** (MSS, physical-pixel accurate, DPI and multi-monitor aware) with a translucent
  on-screen region selector; capture runs in its own worker thread.
- **Board recognition → FEN**: gradient-projection grid detector, square colour model, foreground shape
  templates (bundled open-source Cburnett set rendered on canonical light/dark squares plus small-board
  scale variants) and per-user calibration templates captured from your own board theme.
  Orientation (white/black at the bottom) is detected automatically and can be overridden.
- **Legal-move tracking**: every recognised board is validated with `python-chess` (exactly one king per
  side, no pawns on the back rank, piece/pawn limits, no adjacent kings, legal check configuration, …).
  When the placement changes, ChessAI first tries to explain the change as exactly one legal move so
  that castling rights, en-passant and move history stay correct; otherwise it re-synchronises the
  position and marks it for review.
- **Local Stockfish analysis**: one long-lived engine process on a dedicated worker thread; live
  MultiPV lines, evaluation (White POV, centipawns or mate score), principal variation, depth, nodes
  and a best-move arrow drawn on the board preview. Unchanged positions are not re-analysed.
- **Three modes** — *Analysis* (never touches the mouse), *Assist* (prepares a move that you execute
  yourself after confirming), and *Automatic* (clicks the board for you after a confirmation and
  re-verifies the move on screen). A large **STOP** button and the global **F8** key halt automation
  immediately.
- **Difficulty presets** — Beginner, Easy, Medium, Hard, Expert, Maximum Strength and Custom, built
  from Stockfish Skill Level, UCI_Elo, search depth, thinking time and move variability.
- **Move behaviour controls** — confirmation before every mouse move, mouse-control master switch,
  random move delay range, click or drag, promotion piece, move verification, timeouts, auto-stop on
  error.
- **Minimal UI** — adjustable background opacity (60–100%), flat panels, accent
  colours, subtle animations, dark and light themes, inline status notifications, custom dialogs and a
  tray icon. Overlay frames, dialogs and cards are laid out so that they never cover each other.
- **Extras** — move history, evaluation bar and candidate lines, FEN copy/paste with validation, PGN
  import (full main line), reset to the starting position, one-click side-to-move flip, manual board
  confirmation, interactive board calibration with one-click learning of all 12 pieces from the
  starting position, CPU/RAM/process memory indicators, persistent JSON settings, rotating log files,
  "Copy diagnostics", and Stockfish auto-download from the official GitHub release.

## Requirements

- **Windows 10 or 11** (64-bit). Windows-specific mouse input uses the Win32 `SendInput` API with a
  PyAutoGUI fallback.
- **Python 3.10+** (developed and tested on **Python 3.12**).
- Internet access only for the optional Stockfish auto-download.
- A working **Stockfish** binary (the app can download one for you, see below).

Python packages (see `requirements.txt`):

| Package | Purpose |
| --- | --- |
| `PySide6` | Qt 6 user interface, SVG rendering, tray icon |
| `opencv-python-headless`, `numpy` | image processing and piece recognition |
| `mss` | fast multi-monitor screen capture |
| `python-chess` | chess rules, FEN/PGN, UCI engine protocol |
| `psutil` | CPU / RAM indicators |
| `PyAutoGUI` | fallback mouse backend if the Win32 backend is unavailable |

## Quick start

```powershell
# 1. Open a terminal in the project folder
cd "C:\Users\User\Documents\Проект по умолчанию"

# 2. (Recommended) create a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# 4. Run ChessAI
python main.py
```

On first launch ChessAI looks for Stockfish. If none is found, a dialog offers three choices:

- **Download Stockfish** — downloads the official Windows build from the Stockfish GitHub release,
  verifies it with a UCI handshake and installs it as
  `%LOCALAPPDATA%\ChessAI\engine\stockfish.exe`.
- **Choose File…** — point to an existing `stockfish.exe`.
- **Later** — configure it later in **Settings → Engine**.

You can also build a standalone `ChessAI.exe` — see [Building ChessAI.exe](#building-chessaiexe).

## Stockfish: download or choose manually

ChessAI searches for an engine in this order:

1. The path configured in **Settings → Engine** (if set).
2. `resources\stockfish\*.exe` next to the app / inside the project.
3. `%LOCALAPPDATA%\ChessAI\engine\stockfish.exe` (and other `*.exe` files in that folder).
4. `stockfish.exe` on `PATH`.
5. `C:\Program Files\Stockfish\stockfish.exe` (and the `Program Files (x86)` equivalent).

**Automatic download.** Open **Settings → Engine → Download Stockfish** (or accept the first-run
prompt). The downloader queries the official release feed
(`api.github.com/repos/official-stockfish/Stockfish/releases/latest`), falls back to direct release
URLs if the API is rate-limited, prefers the `universal` Windows build, then `avx2`, `sse41-popcnt`
and the generic build. Each candidate executable is test-run (`uci` / `quit`) and only a build that
answers correctly is installed. Progress is shown in a dialog that can be cancelled.

**Manual setup.** Download Stockfish from <https://stockfishchess.org/download/> or
<https://github.com/official-stockfish/Stockfish/releases>, extract `stockfish.exe` anywhere and select
it with **Settings → Engine → Browse…**, then press **Test Engine** to verify. The **Auto-detect**
button re-runs the search above.

The engine is **not** bundled into `ChessAI.exe`; it is installed per user at runtime or supplied by
you.

## Using ChessAI

### Main window at a glance

- **Top bar** — app title, engine status pill (click to open Settings → Engine), board status pill,
  theme toggle, Settings, minimise / maximise / close. Drag the title bar to move the window.
- **Live Board card** — 2D board with coordinates, last-move highlight, check highlight and the engine's
  best-move arrow. The *White to move / Black to move* chip flips the side to move manually. The
  toolbar buttons copy the FEN, open the FEN dialog, open a PGN file, analyse now, or reset to the
  starting position.
- **Engine Analysis card** — recommended move, evaluation bar and text (White POV), depth / time /
  nodes, principal variation and the top candidate lines (click a line to preview its move on the
  board), plus the primary action button (*Analyze*, *Play move*, *Confirm & play*, …).
- **Move History card** — recognised and played moves with SAN and origin badges, and live CPU / RAM /
  app-memory meters.
- **Top toolbar** — **Scan Board**, **Start / Pause** (F6), the mode selector
  (*Analysis | Assist | Auto*) and the red **STOP** button (F8).

### Keyboard shortcuts

| Key | Action |
| --- | --- |
| `F8` | **STOP** — emergency stop: halt automation and pause scanning (works anywhere in the app) |
| `F9` | Hide or show analysis and move history |
| `Ctrl+O` / `Ctrl+L` | Open PGN / load FEN |
| `Ctrl+Shift+C` | Copy FEN |
| `Ctrl+Enter` | Analyze now |
| `Ctrl+F` | Find a setting in Settings |
| `I` / `E` | Inspect / erase in calibration |
| `F6` | Start / pause live tracking |
| `Ctrl+,` | Open Settings |
| `Esc` | Cancel the active dialog / leave the region selector |

### Scanning and tracking

1. **Select the board region.** Click **Scan Board** for a fresh selection every time. The main
   window hides and a translucent selector covers the chosen monitor. Drag a rectangle around the
   chess board, then press `Enter`, double-click, or click **Use Selection**. `Esc` or right-click
   cancels. The region is stored as fractions of the monitor, so it survives resolution changes at the
   same aspect ratio.
2. **Scan Board** captures once before restoring the window. Calibrate reuses a failed snapshot. No scanning at startup. Keep ChessAI away from the selected board for live tracking.
3. **Start** (F6) enables continuous tracking at the configured scan rate (default 2 frames per
   second). A new position is accepted only after it is stable for `stable_frames` consecutive frames
   and passes validation. Each legal move updates the history; the engine then analyses the new
   position. If no move was made, the old analysis is kept.
4. **Pause** stops tracking. **STOP** additionally cancels automation and marks it stopped.

If recognition is not trustworthy (low confidence, uncertain squares, heuristic fallback, or the
position is not reachable by one legal move), the board enters **Review** status. A banner offers
**Confirm position** (only if the placement is legal) and **Calibrate**. Automatic mouse play is
blocked for positions that are not trusted or confirmed.

### FEN, PGN and manual editing

- **Copy FEN** (toolbar) puts the full FEN on the clipboard.
- **Load FEN** opens a dialog with inline validation. The position is checked for legality before it is
  loaded.
- **Open PGN** loads the main line of a PGN file and shows the final position with the full move
  history; illegal or empty PGNs show a clear error and leave the current game untouched.
- The **flip** button on the turn chip toggles the side to move (refused if the position would become
  illegal).
- **Reset** returns to the standard starting position.

## Board recognition and calibration

The recognition pipeline (runs in the capture worker thread, never on the GUI thread):

1. **Capture** — MSS grabs the selected region in physical pixels.
2. **Board detection** — gradient projection profiles locate the 8×8 grid and its bounding square even
   with a frame, coordinates or window border around it. If auto-detection fails or is disabled, the
   whole region is treated as the board.
3. **Square features** — each of the 64 squares is resized to 64×64, the background colour is estimated
   from its corners, and a colour-distance foreground mask separates the piece from its square.
   Occupancy is decided from a *strong* mask (colour distance above 22, opened with a 3×3 kernel) so
   creased or textured empty squares are not mistaken for pieces; the inner 48×48 mask plus its edge
   map form a normalised shape descriptor. Piece colour (white/black) is taken from the light channel
   of the mask "core", so one template set works on light and dark squares of any colour.
4. **Classification** — the shape is matched (cosine similarity + colour consistency) against templates:
   bundled Cburnett pieces (including variants degraded to 36 px and 44 px squares so compact boards
   remain recognisable) merged with your own calibrated templates (user templates override bundled ones
   per piece class). Squares whose strong foreground mask is too small are classified as empty.
5. **Legality and orientation** — piece limits and placement rules are validated with `python-chess`;
   orientation is auto-detected from pawn structure and king positions when set to *Auto*.
6. **Confidence** — per-square softmax probabilities, uncertainty flags (near ties, flat probabilities,
   borderline occupancy) and recognition source determine whether the board is accepted, marked for
   review, or rejected.

### When to calibrate

The bundled templates match the standard Cburnett/Lichess-style pieces closely. Other piece sets,
stylised fantasy art, heavy anti-aliasing, odd colour themes or tiny boards will be recognised poorly
by the bundled templates — the board is flagged for review with a low confidence instead of being
trusted. Calibration teaches ChessAI what your pieces look like directly from the captured screen; a
complete custom set takes about 20 seconds.


The calibration canvas always shows the real captured board — recognised pieces are never replaced by
guessed icon overlays. Instead each recognised piece gets a compact text badge (for example `wQ`) in
the top-left corner of its square and uncertain squares get an orange dot in the top-right corner, so
you compare labels with the actual artwork. Squares you edit are outlined in the accent colour.


**Learning a custom set from a mid-game board (Load FEN — recommended for non-standard pieces)**

1. Show on screen the position whose pieces you want to teach. Any legal position works — it does not
   have to be the starting layout.
2. Select the region around the board if you have not already.
3. Open **Settings → Board Recognition → Open Calibration:** (or the **Calibrate** button in the review
   banner).
4. Check that the captured screenshot shows your board and pick the right orientation
   (*White bottom* / *Black bottom*).
5. Click **Load FEN for this board…**, paste the full FEN of the displayed position and confirm with
   **Load Position**. The dialog validates the FEN, then overlays its piece placement as badges on the
   board. FENs from a score sheet, a PGN viewer or any local analysis board work; only the piece
   placement is used, and switching orientation rotates the loaded labels with the board.
6. Compare the badges with the real pieces. If any square is labelled wrongly, pick the right piece in
   the palette and click that square (the corrected badge is outlined and sampled too). **Reset edits**
   restores the originally recognised grid and drops the loaded FEN.
7. Click **Apply Calibration**. Every labelled piece is sampled (up to 4 samples per piece type),
   previous custom templates are replaced, the position is loaded with full confidence and analysis
   starts. From then on the board is recognised with your own templates (confidence around 80 % on the
   reference fantasy set, with no uncertain squares).

For example, the position in the screenshot above is
`rnbqkbnr/1p2pppp/p1p5/3p4/4P3/2N2N2/PPPP1PPP/R1BQKB1R b KQkq - 0 3`; teaching the 32 pieces on it
samples all 12 piece types and makes ChessAI recognise the whole board exactly.

**Learning all pieces from the starting position (Auto-learn from start)**

1. Show a board with the **standard starting position** on screen (e.g. start a new game against a
   local engine or open a local analysis board).
2. Open calibration as above and choose the orientation.
3. Click **Auto-learn from start**, then **Apply Calibration**. All 12 piece types are sampled from
   your theme, the starting position is loaded as the current board and analysis starts.

**Correcting a single position with the palette**

1. Open calibration while the board shows the position you want to fix.
2. Pick a piece in the palette (or **Empty**) and click the wrong squares — the clicked square takes the
   palette piece and the status pill keeps count of your edits. **Reset edits** restores the originally
   recognised grid (and drops any loaded FEN or starting layout).
3. Keep *Learn templates from this board* switched on so **only the squares you changed** are added as
   template samples; unchanged squares keep their original recognition and are never learned with a
   wrong label. Uncheck it to apply the position without touching templates.
4. Press **Apply Calibration**. The corrected position is validated as a legal placement, loaded and
   confirmed.

**Notes**

- *Learn templates from this board* controls sampling: in plain palette mode only edited squares are
  sampled; with a loaded FEN or the starting layout every labelled piece on the board is sampled.
- **Clear custom templates** removes your calibration file and returns to the bundled templates.
- Custom samples are stored per piece class in `%LOCALAPPDATA%\ChessAI\calibration\user_templates.npz`
  (up to 8 samples per class; one Apply adds at most 4 per class and skips near-identical duplicates).
  User samples override bundled templates class by class, so a partial calibration still uses bundled
  shapes for classes you have not taught yet. Re-calibrate when you change the board theme or piece set.
- The status pill shows the active template source and the recognition confidence of the captured
  board (for example `Bundled templates · 32% confidence`), or the loaded preset / edit count.

Useful **Settings → Board Recognition** controls:

| Setting | Meaning |
| --- | --- |
| Orientation | `Auto`, `White bottom`, `Black bottom` — fixes the side displayed at the bottom |
| Detection sensitivity | How eagerly the grid detector looks for a board inside the region (raise it if the board is not found) |
| Minimum confidence | Acceptance threshold (0.20–0.98, default 0.60); boards below it go to Review |
| Stable frames | Consecutive identical scans required before a change is accepted (1–6, default 2) |
| Use templates | Use the template classifier (bundled + custom) |
| Heuristic fallback | Fall back to a simple heuristic classifier when templates are unavailable; its result always requires confirmation |
| Auto-detect board | Locate the 8×8 grid inside the selected region (disable to treat the whole region as the board) |

## Difficulty presets

Presets configure Skill Level, UCI_Elo, depth, thinking time and move variability in one click
(**Settings → Difficulty**). Editing any parameter by hand switches the preset to *Custom*.

| Preset | Skill Level | UCI_Elo limit | Depth (plies) | Time / move | Move variability |
| --- | --- | --- | --- | --- | --- |
| Beginner | 0 | off | 1 | 0.25 s | 40 % |
| Easy | 2 | 1400 | 3 | 0.40 s | 28 % |
| Medium (default) | 6 | 1800 | 6 | 0.80 s | 15 % |
| Hard | 11 | off | 10 | 1.20 s | 8 % |
| Expert | 16 | off | 16 | 2.00 s | 3 % |
| Maximum Strength | 20 | off | 22 | 3.00 s | 0 % |
| Custom | any | 1320–3190 | 1–40 | 0.05–60 s | 0–100 % |

- **Skill Level** (0–20) makes Stockfish deliberately choose weaker moves at low values.
- **Limit rating (UCI_Elo)** asks [official Stockfish](https://stockfishchess.org/) to play around a
  target Elo (1320–3190). It is applied with `setoption name UCI_LimitStrength value true` and
  `UCI_Elo`.
- **Analysis depth** and **Time per move** are both limits — the search stops at whichever comes
  first.
- **Move variability** (0–100) adds controlled randomness for automatic/assist moves: with a non-zero
  value the move is picked from candidate lines using a softmax over their evaluations, so the
  strongest move is played most of the time but not always. At 0 the best move is always used.
- Engine limits are passed to Stockfish via `go depth … movetime …`; **MultiPV** is passed to the
  search and never as a `setoption` during an active search.

## Modes and automatic mouse play

| Mode | What happens |
| --- | --- |
| **Analysis** | The engine analyses the position and shows the best move, evaluation and lines. The mouse is never controlled. |
| **Assist** | After analysis, a move is *prepared*. Press **Play move** (or confirm when confirmation is enabled) and ChessAI plays it with the mouse, then verifies it on screen. |
| **Automatic** | When the position is trusted, it is your side's turn (according to *Play for*), and mouse control is enabled, ChessAI waits the random delay, asks for confirmation (if enabled), plays the move and re-recognises the board to verify it. |

Safety rules in all modes:

- Automatic execution requires **mouse control enabled** (a master switch in *Move Behavior*), a
  **trusted** or user-confirmed position, an **accepted** current analysis, and a legal move.
- With **Require confirmation** on (default), a dialog shows the move and board, with
  *Execute*, *Skip* and *Stop* buttons before any click.
- After clicking, ChessAI captures the board again and compares it with the expected placement. If the
  expected position does not appear within **Move timeout**, automation stops with an error notification
  in the dock status row.
- **STOP** (button or F8) cancels the pending move, stops the execution worker and pauses tracking.
- Changing settings, losing the board region, a new unrecognised board state, or an invalid position
  aborts any planned move.
- **Settings → Move Behavior → Auto-play side → Auto (bottom side)** follows the colour at the bottom in Automatic mode, independently of the saved calibration orientation. A board flip can switch the selected side. If recognition is ambiguous, automatic moves wait. Choose White only or Black only for a fixed colour. Side to move (both) still plays both sides.
- Moves are executed as a mouse **click** (from-square, then to-square) or a **drag** with a configurable
  duration. Promotion moves click the promotion slot in the overlay (Queen, Knight, Rook, Bishop, from
  the edge towards the centre); the preferred piece is chosen in *Move Behavior* but the confirmation
  dialog always shows the exact move and promotion.
- Mouse input uses Win32 `SendInput` with absolute virtual-desktop coordinates (physical pixels), so it
  is independent of Qt scaling; if that backend cannot be initialised, PyAutoGUI is used instead.
- Automatic mode refuses to act when the position is not trusted, recognition is uncertain, the game is
  over, or the planned move is no longer legal.

Remember: use Automatic mode only where automation is permitted — local or offline games.

## Settings reference

Settings are edited in a separate window with eight pages. Changes are kept in a draft; **Apply**
validates and saves them, **Cancel** discards them, **Restore Defaults** loads the factory defaults
into the form (still requires Apply). Some changes take effect immediately after Apply (engine
settings restart/reconfigure the engine, appearance switches theme, mode switches the active mode).

| Page | Main options |
| --- | --- |
| **General** | Start in tray, minimise to tray, close to tray, auto-start scanning on launch, open data/log folders |
| **Engine** | Stockfish path (Browse / Auto-detect / Test Engine / Download Stockfish), engine status, Threads (1–CPU cores), Hash (16–32768 MB), MultiPV lines (1–8), Move Overhead (ms) |
| **Difficulty** | Preset cards (Beginner … Maximum Strength, Custom) and Stockfish parameters: Skill Level, Limit rating (UCI_Elo), Target Elo, Analysis depth, Time per move |
| **Move Behavior** | Mode, Play for, Require confirmation, Mouse control switch, variable move delay (min/max seconds), move variability, click/drag method, drag duration, promotion piece, verify moves, move timeout, auto-stop on error |
| **Screen Capture** | Monitor, board region (*Select Region:* / *Clear*), scan rate (0.5–10 fps), live auto-update, auto-detect board |
| **Board Recognition** | Orientation, detection sensitivity, minimum confidence, stable frames, use templates, heuristic fallback, calibration summary, *Open Calibration:*, *Clear custom templates* |
| **Appearance** | Theme (dark / light), accent colour (blue, violet, mint, amber), board style (sage, slate, walnut), animations, coordinates, best-move arrow |
| **Advanced** | Log level (DEBUG–ERROR), auto-restart engine after a crash, resource polling interval, save debug frames, *Restart Engine*, *Copy Diagnostics*, *Open Logs* |

Settings are stored as JSON at `%LOCALAPPDATA%\ChessAI\settings.json`. Malformed or out-of-range values
are sanitised on load and on Apply, so an edited file can never crash the app. To reset everything,
delete that file (or use Restore Defaults + Apply).

## Data, logs and diagnostics

Everything writable is stored per user:

```
%LOCALAPPDATA%\ChessAI\
├── settings.json                  # all settings (JSON)
├── engine\stockfish.exe           # downloaded Stockfish (when auto-download was used)
├── calibration\user_templates.npz # your calibration samples (deleted when cleared)
├── debug\                         # optional debug ROI captures (Advanced → Save debug frames)
└── logs\chessai.log               # rotating log: 2.5 MB × 4 backups
```

- Set the environment variable `CHESSAI_DATA_DIR` to use a different data folder (used by the tests and
  smoke scripts).
- **Settings → Advanced → Copy Diagnostics** copies app version, engine state/path, current board and
  recognition summary, and data-folder paths to the clipboard for bug reports.
- Engine stderr/errors, recognition warnings and uncaught exceptions are written to the log file.
- `python main.py --self-test report.json` starts the real application, runs the critical checks
  (imports, bundled resources, templates, Qt platform, screens, engine lookup, main-window build) and
  writes a JSON report — useful for verifying a packaged build. `ChessAI.exe --self-test report.json`
  does the same for the executable (exit code 0 means all checks passed).

## Running the tests

The test suite is designed to run headless (Qt `offscreen` platform) with an isolated data folder.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
```

- **132 tests** cover settings validation and presets, chess logic and move validation, engine settings
  and UCI option building, automation geometry and mouse plans, vision (grid detection, FEN
  conversion, recognition on synthetic boards rendered with the real SVG pieces), custom-piece
  regressions on a real captured fantasy board (`tests/fixtures/fantasy_board.jpg`: exact occupancy on
  textured squares, learning templates from a known mid-game position), calibration workflow (canvas
  badges/dots geometry, preset rotation, Load FEN, Apply sampling rules), download logic against a
  local HTTP server, glass-dialog construction/behaviour, UI layout regressions (region selector
  pill/frame/size chip/confirm bar, calibration status pill, inline notification label), and live
  Stockfish integration.
- Engine integration tests and Stockfish-dependent download tests are **skipped automatically** when no
  Stockfish executable can be found. Point `CHESSAI_TEST_STOCKFISH` at a `stockfish.exe` to enable them,
  or place one where the tests look (they also use `find_engine`).
- Two GUI smoke scripts drive the real windows (run them on a normal desktop session):

```powershell
# Screenshots of the main window and all 8 settings pages -> %TEMP%\chessai_shots
python scripts\smoke_ui.py
$env:SMOKE_LIGHT = "1"; python scripts\smoke_ui.py

# 37 end-to-end UI flow checks: settings Apply / Restore Defaults, FEN, PGN, region
# selector, graceful scan failure, calibration (auto-learn + Load FEN on a custom
# fantasy set), tray, emergency stop, themes
python scripts\smoke_flows.py
```

`scripts\generate_assets.py` regenerates the icons, `app.ico`, logo and the bundled template archive
from the SVG sources.

## Building ChessAI.exe

The build bundles Python, Qt, OpenCV, NumPy and the `resources\` folder into one executable. Stockfish
is deliberately **not** bundled.

```powershell
python -m pip install -r requirements-dev.txt

# One command (optionally runs the tests first)
.\scripts\build_exe.ps1
.\scripts\build_exe.ps1 -RunTests

# Or call PyInstaller directly
python -m PyInstaller ChessAI.spec --noconfirm --clean

# One-folder build (starts faster because nothing is unpacked at launch)
.\scripts\build_exe.ps1 -OneDir
```

| Build | Output | Notes |
| --- | --- | --- |
| Single file (default) | `dist\ChessAI.exe` (≈ 110 MB) | One file to copy; first launch takes a few seconds while the archive is unpacked into a temporary folder |
| One folder (`-OneDir`) | `dist\ChessAI\ChessAI.exe` | Faster start, folder can be zipped or installed |

The spec file (`ChessAI.spec`) adds `resources\icons`, `resources\pieces` and `resources\templates`,
sets the application icon and Windows version resource, uses the windowed subsystem (no console) and
excludes unused Qt modules (WebEngine, QML, Multimedia, …) to keep the size practical. Verify any build
with:

```powershell
.\dist\ChessAI.exe --self-test "$env:TEMP\chessai_exe_report.json"
Get-Content "$env:TEMP\chessai_exe_report.json"
```

On a fresh machine, `resources\` is resolved from the temporary extraction folder (single file) or the
`_internal` folder (one folder). Stockfish is downloaded to `%LOCALAPPDATA%\ChessAI\engine` the first
time it is needed. The build is not code-signed, so SmartScreen may show a warning for an unsigned
executable.

## Project structure

```
ChessAI/
├── main.py                      # entry point (DPI policy, --self-test, run)
├── ChessAI.spec                 # PyInstaller spec (single-file / one-folder)
├── requirements.txt             # runtime dependencies
├── requirements-dev.txt         # tests + build tools
├── app/
│   ├── application.py           # QApplication bootstrap, theme, tray, self-test
│   ├── controller.py            # orchestrates capture → recognition → engine → automation
│   ├── settings.py              # settings dataclasses, presets, validation, JSON persistence
│   ├── paths.py                 # data/resource paths (source and frozen builds)
│   ├── logging_setup.py         # rotating file log + uncaught-exception capture
│   └── workers.py               # EngineDownloadWorker
├── core/
│   ├── chess_manager.py         # position tracking, legal-move inference, FEN/PGN loading
│   ├── move_validator.py        # placement/FEN validation
│   └── game_state.py            # snapshots + StateManager signals
├── engine/
│   ├── analysis.py              # AnalysisService QThread + UCI analysis loop
│   ├── engine_settings.py       # UCI option building, search limits, strength logic
│   └── stockfish_manager.py     # locate/probe/download/install Stockfish
├── vision/
│   ├── screen_capture.py        # MSS wrapper, monitors, DPI-safe geometry
│   ├── capture_worker.py        # capture/recognition thread, stability filter, verification
│   ├── board_detector.py        # grid detection, square splitting
│   ├── piece_recognition.py     # template features + classifier, heuristic fallback
│   ├── board_calibration.py     # built-in + user template store
│   ├── board_analyzer.py        # full recognition pipeline
│   └── fen_generator.py         # visual grid ↔ placement FEN, orientation
├── automation/
│   ├── mouse_controller.py      # Win32 SendInput backend + PyAutoGUI fallback
│   ├── move_executor.py         # execution plans, promotion geometry, worker thread
│   └── safety_controller.py     # stop flag shared with the worker
├── ui/
│   ├── main_window.py           # main window, dock, tray, dialogs wiring
│   ├── settings_window.py       # 8-page settings window
│   ├── board_widget.py          # board preview, highlights, best-move arrow
│   ├── calibration_dialog.py    # interactive calibration
│   ├── capture_overlay.py       # translucent region selector
│   ├── dialogs.py               # flat dialogs (message, FEN, confirm, download)
│   ├── frameless.py             # custom frameless window base
│   ├── icons.py                 # SVG icon/pixmap rendering
│   ├── styles/theme.py          # minimal palette tokens + QSS builder
│   ├── widgets/                 # controls, title bar, analysis panel, history
│   └── animations/transitions.py
├── resources/
│   ├── icons/                   # UI SVG icons, app.ico, logo
│   ├── pieces/                  # 12 Cburnett-style piece SVGs
│   └── templates/builtin_templates.npz
├── scripts/
│   ├── generate_assets.py       # regenerate icons/logo/templates
│   ├── smoke_ui.py              # visual smoke test (screenshots)
│   ├── smoke_flows.py           # end-to-end UI flow checks
│   └── build_exe.ps1            # PyInstaller build helper
├── tests/                       # pytest suite (132 tests, fixtures/fantasy_board.jpg)
└── packaging/version_info.txt   # Windows version resource for the exe
```

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| "Stockfish is not installed" / engine pill is grey | Settings → Engine → **Download Stockfish**, or **Browse…** to an existing `stockfish.exe`; then **Test Engine**. Corporate proxies/firewalls may block the GitHub download — use the manual option. |
| Download fails on an older CPU ("Not a working UCI engine") | The downloader already tries universal → avx2 → sse41 → generic builds. If all fail, download a compatible build manually from the Stockfish releases page. |
| Board is not found inside the region | Tighten the region around the board (exclude sidebars), raise **Detection sensitivity**, or disable **Auto-detect board** if the region is exactly the board. |
| Pieces are recognised wrongly / board goes to Review | Calibrate: for a custom or stylised piece set show any position of it and use **Load FEN for this board…** (or show the starting position and use **Auto-learn from start**); for single fixes use the palette. Make sure the orientation matches. |
| "N square(s) uncertain" | Re-scan when animations/highlights have settled, or calibrate for your theme. The review banner lets you confirm a legal position manually. |
| Analysis is slow or uses too much CPU | Lower Threads / Hash / depth or time in **Settings → Engine**; choose a weaker preset. |
| Automatic mode does not play | Check: mouse control is enabled in *Move Behavior*, the mode is *Automatic* or you pressed *Play move* in Assist, the position is trusted/confirmed, it is the selected side's turn, and confirmation was accepted. |
| The click landed on the wrong square | Verify the selected region is on the right monitor, re-calibrate the board rectangle (keep only the 8×8 squares inside the region), and test with a localboard/offline game first. |
| Hotkey F8 does nothing | F8 works while the ChessAI window or one of its dialogs is active; use the red **STOP** button otherwise. |
| Window looks clipped on a high-DPI display | Use 100–200 % scaling with the default *pass-through* DPI policy; region selection uses normalised monitor fractions so it adapts to scaling. |
| App does not start after editing settings | Delete `%LOCALAPPDATA%\ChessAI\settings.json` (broken files are also backed up automatically and defaults are used). |

## Limitations and tips

- **Classical computer vision, not a neural network.** The bundled templates are tuned for the Cburnett
  piece set; other themes, unusual colour schemes, overlays, arrows drawn over pieces, theme animations
  or very small boards (below ~32 px per square) reduce accuracy. Calibration per theme is the
  supported fix. Heuristic fallback results always require confirmation.
- **Promotion overlay assumption.** Automatic promotion assumes the overlay appears on the visual top
  row for the side at the bottom, with slots from the edge towards the centre in the order Queen,
  Knight, Rook, Bishop. If a site uses a different overlay, the move-verification step will detect the
  mismatch and stop automation.
- **Board region must contain only the board** (or be detected automatically). The detector expects an
  axis-aligned 2D board; 3D/perspective boards are not supported.
- **Review before trusting.** Positions reached by anything other than one legal move are treated as a
  re-synchronisation and are not auto-played until you confirm or calibrate them.
- **Single engine process.** One Stockfish instance is used both for analysis and for choosing moves;
  analysis is cancelled and replaced when the position or relevant settings change.
- **Automatic mode depends on the UI layout of the target board.** Screen coordinate mapping uses the
  detected board rectangle, so re-scan after moving or resizing the board window. Use it only where
  mouse automation is allowed.
- **Single-file exe start-up** takes several seconds on the first launch of each run because
  PyInstaller unpacks the bundle to a temporary folder. Use the one-folder build if start-up time
  matters more than a single file.
- **Windows-first.** Mouse automation and the automatic Stockfish download target Windows 10/11;
  analysis and the UI may run on other platforms but are not the supported target.

## Credits and licences

- **Stockfish** — <https://stockfishchess.org/> (GPLv3). Not bundled; downloaded from the official
  GitHub releases or supplied by the user. ChessAI talks to it over the UCI protocol using
  `python-chess`; Stockfish remains a separate program.
- **Cburnett chess pieces** by Colin M.L. Burnett — CC BY-SA 3.0, via Wikimedia Commons / Lichess. The
  bundled SVGs in `resources/pieces/` and the template archive derived from them retain that licence.
- **python-chess** (GPLv3), **PySide6 / Qt 6** (LGPLv3), **OpenCV** (Apache 2.0), **NumPy** (BSD),
  **MSS** (MIT), **psutil** (BSD), **PyAutoGUI** (BSD), **PyInstaller** (GPLv2 with bootloader
  exception).
- The bundled UI icons, logo and minimal styling were generated for this project.

If you distribute a built executable, review the licences of the bundled third-party components (in
particular Qt/PySide6 LGPLv3 and python-chess GPLv3) for your distribution model.