"""Locate, validate and download the official Stockfish binary."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.paths import engine_dir, resource_path

log = logging.getLogger(__name__)

USER_AGENT = "ChessAI/1.0 (Windows desktop chess assistant)"
RELEASES_API = "https://api.github.com/repos/official-stockfish/Stockfish/releases/latest"
RELEASE_DOWNLOAD_BASE = "https://github.com/official-stockfish/Stockfish/releases/latest/download/"
FALLBACK_ASSETS = (
    "stockfish-windows-x86-64-universal.zip",
    "stockfish-windows-x86-64-avx2.zip",
    "stockfish-windows-x86-64-sse41-popcnt.zip",
    "stockfish-windows-x86-64.zip",
)


class EngineDownloadError(RuntimeError):
    pass


class DownloadCancelled(RuntimeError):
    pass


@dataclass
class EngineProbe:
    ok: bool
    path: str = ""
    name: str = ""
    author: str = ""
    error: str = ""

    @property
    def version(self) -> str:
        name = self.name.strip()
        if name.lower().startswith("stockfish"):
            return name[len("stockfish"):].strip()
        return name


@dataclass
class ReleaseAsset:
    name: str
    url: str
    size: int = 0


def _creation_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def probe_engine(path: str | os.PathLike, timeout: float = 8.0) -> EngineProbe:
    """Run ``uci`` + ``quit`` against an executable and parse its identity."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return EngineProbe(False, str(p), error="Engine file not found")
    try:
        proc = subprocess.run(
            [str(p)],
            input="uci\nquit\n",
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_creation_flags(),
            cwd=str(p.parent),
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return EngineProbe(False, str(p), error="Engine did not answer the UCI handshake in time")
    except OSError as exc:
        return EngineProbe(False, str(p), error=f"Cannot start engine: {exc}")
    except Exception as exc:  # pragma: no cover
        return EngineProbe(False, str(p), error=f"Engine check failed: {exc}")

    out = proc.stdout or ""
    if "uciok" not in out.lower():
        detail = (proc.stderr or "").strip().splitlines()
        hint = detail[-1] if detail else "no 'uciok' response (unsupported CPU or not a UCI engine?)"
        return EngineProbe(False, str(p), error=f"Not a working UCI engine: {hint}")
    name = ""
    author = ""
    for line in out.splitlines():
        low = line.strip().lower()
        if low.startswith("id name "):
            name = line.strip()[8:].strip()
        elif low.startswith("id author "):
            author = line.strip()[10:].strip()
    return EngineProbe(True, str(p), name=name or p.stem, author=author)


def candidate_engine_paths(configured_path: str = "") -> list[Path]:
    candidates: list[Path] = []
    if configured_path:
        candidates.append(Path(configured_path).expanduser())
    # Bundled / repository-local engine
    bundled_dir = resource_path("stockfish")
    for name in ("stockfish.exe", "stockfish-windows-x86-64-universal.exe", "stockfish-windows-x86-64-avx2.exe"):
        candidates.append(bundled_dir / name)
    if bundled_dir.exists():
        try:
            candidates.extend(sorted(bundled_dir.glob("*.exe")))
        except OSError:
            pass
    # Downloaded engine in user data
    udir = engine_dir()
    candidates.append(udir / "stockfish.exe")
    try:
        candidates.extend(sorted(udir.glob("*.exe")))
    except OSError:
        pass
    if sys.platform == "win32":
        for exe_name in ("stockfish.exe", "stockfish"):
            found = shutil.which(exe_name)
            if found:
                candidates.append(Path(found))
        for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env_key)
            if base:
                candidates.append(Path(base) / "Stockfish" / "stockfish.exe")
    else:
        found = shutil.which("stockfish")
        if found:
            candidates.append(Path(found))
    # De-duplicate while keeping order.
    seen: set[str] = set()
    unique: list[Path] = []
    for c in candidates:
        key = str(c).lower()
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def find_engine(configured_path: str = "", validate: bool = True) -> Path | None:
    """Return the first working Stockfish path, or ``None``.

    A configured path that exists but fails validation is returned when nothing
    better is found so the analysis service can surface a meaningful error.
    """
    configured: Path | None = None
    for candidate in candidate_engine_paths(configured_path):
        try:
            if not candidate.exists() or not candidate.is_file():
                continue
        except OSError:
            continue
        if configured_path and configured is None and candidate == Path(configured_path).expanduser():
            configured = candidate
        if not validate:
            return candidate
        probe = probe_engine(candidate)
        if probe.ok:
            if candidate != (Path(configured_path).expanduser() if configured_path else None):
                log.info("Found Stockfish at %s (%s)", candidate, probe.name)
            return candidate
        log.warning("Engine candidate %s failed validation: %s", candidate, probe.error)
    return configured


def _asset_sort_key(name: str) -> tuple[int, str]:
    low = name.lower()
    if not (low.startswith("stockfish-windows-x86-64") and low.endswith(".zip")):
        return (99, low)
    prefs = ["universal", "avx2", "sse41-popcnt", "x86-64.zip", "bmi2"]
    for idx, token in enumerate(prefs):
        if token in low:
            return (idx, low)
    return (50, low)


def fetch_release_assets(timeout: float = 25.0) -> tuple[str, list[ReleaseAsset]]:
    """Query the official GitHub releases API; returns (tag, windows assets)."""
    request = urllib.request.Request(RELEASES_API, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    tag = str(data.get("tag_name") or "latest")
    assets: list[ReleaseAsset] = []
    for item in data.get("assets", []):
        name = str(item.get("name", ""))
        url = str(item.get("browser_download_url", ""))
        if name.lower().startswith("stockfish-windows-x86-64") and name.lower().endswith(".zip") and url:
            assets.append(ReleaseAsset(name, url, int(item.get("size") or 0)))
    assets.sort(key=lambda a: _asset_sort_key(a.name))
    return tag, assets


def _emit(progress_cb: Callable[[dict], None] | None, stage: str, percent: int, message: str, received: int = 0, total: int = 0) -> None:
    if progress_cb is None:
        return
    try:
        progress_cb({"stage": stage, "percent": int(percent), "message": message, "received": int(received), "total": int(total)})
    except Exception:  # pragma: no cover - UI callback must never break download
        pass


def _download_file(url: str, target: Path, progress_cb, cancel_event: threading.Event | None) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=45) as response, open(target, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        received = 0
        last_emit = 0.0
        last_percent = -1
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Download cancelled")
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            received += len(chunk)
            now = time.monotonic()
            percent = int(received * 100 / total) if total > 0 else -1
            if percent != last_percent or now - last_emit > 0.4:
                last_emit = now
                last_percent = percent
                mb = 1024 * 1024
                if total > 0:
                    msg = f"Downloading Stockfish… {received / mb:.1f} / {total / mb:.1f} MB"
                else:
                    msg = f"Downloading Stockfish… {received / mb:.1f} MB"
                _emit(progress_cb, "download", percent, msg, received, total)
        return received


def _extract_best_exe(zip_path: Path, dest_exe: Path) -> str:
    """Extract the most suitable Stockfish executable from the archive."""
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".exe") and "stockfish" in n.lower()]
        if not names:
            raise EngineDownloadError("The downloaded archive does not contain a Stockfish executable")
        names.sort(key=lambda n: _asset_sort_key(Path(n).name.replace(".exe", ".zip")))
        # Prefer universal, then avx2, sse41, generic.  Extract the first; if it
        # cannot run on this CPU the caller tries the next archive/executable.
        chosen = names[0]
        dest_exe.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(chosen) as src, open(dest_exe, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return chosen


def download_latest_stockfish(
    progress_cb: Callable[[dict], None] | None = None,
    cancel_event: threading.Event | None = None,
    destination_dir: Path | None = None,
) -> Path:
    """Download and install the official Windows Stockfish build.

    The executable is stored as ``<engine_dir>/stockfish.exe``.  Returns its path.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("Download cancelled")
    if sys.platform != "win32":
        raise EngineDownloadError("Automatic Stockfish download is implemented for Windows builds only")
    dest_dir = Path(destination_dir) if destination_dir else engine_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_exe = dest_dir / "stockfish.exe"

    _emit(progress_cb, "release", 0, "Contacting the official Stockfish release feed…")
    assets: list[ReleaseAsset] = []
    release_tag = "latest"
    try:
        release_tag, assets = fetch_release_assets()
    except Exception as exc:
        log.warning("GitHub release API unavailable (%s); trying direct download URLs", exc)
    if not assets:
        assets = [ReleaseAsset(name, RELEASE_DOWNLOAD_BASE + name) for name in FALLBACK_ASSETS]
    if not assets:
        raise EngineDownloadError("No Windows Stockfish build found in the latest official release")

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="chessai_sf_") as tmpdir:
        tmp = Path(tmpdir)
        for asset in assets:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Download cancelled")
            zip_path = tmp / asset.name
            log.info("Downloading Stockfish release asset %s", asset.name)
            try:
                received = _download_file(asset.url, zip_path, progress_cb, cancel_event)
                _emit(progress_cb, "extract", 100, "Extracting Stockfish…", received, received)
                # Try executables in the archive in order until one validates.
                with zipfile.ZipFile(zip_path) as zf:
                    exe_names = [n for n in zf.namelist() if n.lower().endswith(".exe") and "stockfish" in n.lower()]
                exe_names.sort(key=lambda n: _asset_sort_key(Path(n).name.replace(".exe", ".zip")))
                for idx, exe_name in enumerate(exe_names):
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelled("Download cancelled")
                    part_exe = dest_dir / f"stockfish.part{idx}.exe"
                    try:
                        with zipfile.ZipFile(zip_path) as zf, zf.open(exe_name) as src, open(part_exe, "wb") as dst:
                            shutil.copyfileobj(src, dst, length=1024 * 1024)
                        _emit(progress_cb, "verify", 100, "Verifying Stockfish on this computer…", received, received)
                        probe = probe_engine(part_exe)
                        if not probe.ok:
                            errors.append(f"{asset.name}/{Path(exe_name).name}: {probe.error}")
                            try:
                                part_exe.unlink()
                            except OSError:
                                pass
                            continue
                        # Success: atomically replace installed engine.
                        try:
                            if dest_exe.exists():
                                dest_exe.unlink()
                        except OSError:
                            pass
                        os.replace(part_exe, dest_exe)
                        name = probe.name or "Stockfish"
                        _emit(progress_cb, "done", 100, f"{name} installed successfully", received, received)
                        log.info("Stockfish installed: %s (%s, release %s)", dest_exe, name, release_tag)
                        return dest_exe
                    except DownloadCancelled:
                        raise
                    except EngineDownloadError:
                        raise
                    except Exception as exc:
                        errors.append(f"{asset.name}: {exc}")
                        try:
                            if part_exe.exists():
                                part_exe.unlink()
                        except OSError:
                            pass
            except DownloadCancelled:
                raise
            except urllib.error.HTTPError as exc:
                errors.append(f"{asset.name}: HTTP {exc.code}")
            except urllib.error.URLError as exc:
                errors.append(f"{asset.name}: {exc.reason}")
            except (zipfile.BadZipFile, OSError, EngineDownloadError) as exc:
                errors.append(f"{asset.name}: {exc}")
            except Exception as exc:  # pragma: no cover
                errors.append(f"{asset.name}: {exc}")
            finally:
                try:
                    if zip_path.exists():
                        zip_path.unlink()
                except OSError:
                    pass

    detail = "; ".join(errors[-3:]) if errors else "unknown error"
    raise EngineDownloadError(f"Could not download a working Stockfish build: {detail}")


def format_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes} B"
