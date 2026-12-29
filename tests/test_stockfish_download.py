"""Tests for the Stockfish auto-downloader against a local HTTP server.

The real downloader code path is exercised end to end (GitHub release JSON →
ZIP download with progress → extraction → UCI probe → atomic install) without
touching the network.  Stockfish-dependent tests are skipped when no engine
binary is available to build the fake release archive.
"""
from __future__ import annotations

import glob
import http.server
import io
import json
import os
import tempfile
import threading
import zipfile
from pathlib import Path

import pytest

from engine import stockfish_manager as sm
from engine.stockfish_manager import (
    DownloadCancelled,
    EngineDownloadError,
    download_latest_stockfish,
    probe_engine,
)


def _locate_engine() -> str | None:
    env = os.environ.get("CHESSAI_TEST_STOCKFISH", "").strip()
    if env and os.path.isfile(env):
        return env
    for pattern in (
        os.path.join(tempfile.gettempdir(), "opencode", "stockfish_test", "**", "stockfish*.exe"),
        os.path.join(tempfile.gettempdir(), "chessai_sf_test", "**", "stockfish*.exe"),
    ):
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return hits[0]
    return None


ENGINE = _locate_engine()


class _ReleaseServer:
    """Tiny HTTP server that serves a GitHub-style release feed and ZIP assets."""

    def __init__(self) -> None:
        self.assets: dict[str, bytes] = {}
        self.api_ok = True
        self.requests: list[str] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence test output
                pass

            def do_GET(self):
                server.requests.append(self.path)
                if self.path == "/releases/latest":
                    if not server.api_ok:
                        self.send_response(503)
                        self.end_headers()
                        return
                    base = f"http://127.0.0.1:{server.port}/download/"
                    payload = {
                        "tag_name": "sf-test-1",
                        "assets": [
                            {
                                "name": name,
                                "browser_download_url": base + name,
                                "size": len(data),
                            }
                            for name, data in server.assets.items()
                        ],
                    }
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                name = self.path.rsplit("/", 1)[-1]
                data = server.assets.get(name)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                # Send in a few chunks so the streaming progress code runs.
                step = max(1, len(data) // 5)
                for start in range(0, len(data), step):
                    self.wfile.write(data[start:start + step])
                    self.wfile.flush()

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture()
def server():
    srv = _ReleaseServer()
    yield srv
    srv.close()


def _zip_with(exe_name: str, exe_bytes: bytes, extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr(f"stockfish/{exe_name}", exe_bytes)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.mark.skipif(ENGINE is None, reason="No Stockfish executable available to build a fake release")
def test_download_and_install_end_to_end(server, tmp_path, monkeypatch):
    exe_name = "stockfish-windows-x86-64-universal.exe"
    server.assets[exe_name.replace(".exe", ".zip")] = _zip_with(
        exe_name, Path(ENGINE).read_bytes(), extra={"stockfish/README.md": b"readme"}
    )
    monkeypatch.setattr(sm, "RELEASES_API", f"http://127.0.0.1:{server.port}/releases/latest")
    monkeypatch.setattr(sm, "RELEASE_DOWNLOAD_BASE", f"http://127.0.0.1:{server.port}/download/")
    monkeypatch.setattr(sm, "FALLBACK_ASSETS", (exe_name.replace(".exe", ".zip"),))

    progress: list[dict] = []
    dest = tmp_path / "engine"
    result = download_latest_stockfish(progress_cb=progress.append, destination_dir=dest)

    assert result == dest / "stockfish.exe"
    assert result.is_file() and result.stat().st_size == Path(ENGINE).stat().st_size
    probe = probe_engine(result)
    assert probe.ok and "stockfish" in probe.name.lower(), probe.error

    stages = [p["stage"] for p in progress]
    assert "download" in stages and "verify" in stages and stages[-1] == "done"
    assert any(p.get("received", 0) > 0 for p in progress if p["stage"] == "download")
    assert all(0 <= p["percent"] <= 100 for p in progress if p["percent"] >= 0)
    assert "installed" in progress[-1]["message"].lower() or "success" in progress[-1]["message"].lower()
    # No partial files are left behind.
    assert not list(dest.glob("stockfish.part*.exe"))
    assert not list(dest.glob("*.zip"))


@pytest.mark.skipif(ENGINE is None, reason="No Stockfish executable available to build a fake release")
def test_download_falls_back_to_direct_urls_when_api_unavailable(server, tmp_path, monkeypatch):
    zip_name = "stockfish-windows-x86-64-universal.zip"
    server.assets[zip_name] = _zip_with("stockfish-windows-x86-64-universal.exe", Path(ENGINE).read_bytes())
    server.api_ok = False  # /releases/latest returns 503
    monkeypatch.setattr(sm, "RELEASES_API", f"http://127.0.0.1:{server.port}/releases/latest")
    monkeypatch.setattr(sm, "RELEASE_DOWNLOAD_BASE", f"http://127.0.0.1:{server.port}/download/")
    monkeypatch.setattr(sm, "FALLBACK_ASSETS", (zip_name,))

    dest = tmp_path / "engine"
    result = download_latest_stockfish(destination_dir=dest)
    assert result.is_file() and probe_engine(result).ok
    assert "/releases/latest" in server.requests
    assert f"/download/{zip_name}" in server.requests


@pytest.mark.skipif(ENGINE is None, reason="No Stockfish executable available to build a fake release")
def test_download_tries_next_asset_after_broken_archive(server, tmp_path, monkeypatch):
    """First asset is a corrupt ZIP → downloader falls through to the next release asset."""
    good_name = "stockfish-windows-x86-64-sse41-popcnt.zip"
    server.assets["stockfish-windows-x86-64-universal.zip"] = b"this is not a zip file"
    server.assets[good_name] = _zip_with("stockfish-windows-x86-64-sse41-popcnt.exe", Path(ENGINE).read_bytes())
    # The release feed lists universal first (preferred), then the working build.
    monkeypatch.setattr(sm, "RELEASES_API", f"http://127.0.0.1:{server.port}/releases/latest")
    monkeypatch.setattr(sm, "RELEASE_DOWNLOAD_BASE", f"http://127.0.0.1:{server.port}/download/")

    dest = tmp_path / "engine"
    result = download_latest_stockfish(destination_dir=dest)
    assert result == dest / "stockfish.exe" and probe_engine(result).ok
    assert "stockfish-windows-x86-64-universal.zip" in server.requests[-3:] or any(
        r.endswith("stockfish-windows-x86-64-universal.zip") for r in server.requests
    )


def test_download_reports_error_when_nothing_works(server, tmp_path, monkeypatch):
    server.assets["stockfish-windows-x86-64-universal.zip"] = _zip_with("readme.txt", b"no exe here")
    monkeypatch.setattr(sm, "RELEASES_API", f"http://127.0.0.1:{server.port}/releases/latest")
    monkeypatch.setattr(sm, "RELEASE_DOWNLOAD_BASE", f"http://127.0.0.1:{server.port}/download/")
    monkeypatch.setattr(sm, "FALLBACK_ASSETS", ("stockfish-windows-x86-64-universal.zip", "stockfish-windows-x86-64.zip"))

    dest = tmp_path / "engine"
    with pytest.raises(EngineDownloadError) as exc:
        download_latest_stockfish(destination_dir=dest)
    assert "stockfish" in str(exc.value).lower()
    assert not (dest / "stockfish.exe").exists()
    assert not list(dest.glob("stockfish.part*.exe"))


def test_download_cancel_before_start(server, tmp_path, monkeypatch):
    server.assets["stockfish-windows-x86-64-universal.zip"] = _zip_with("stockfish.exe", b"MZ" + b"\0" * 64)
    monkeypatch.setattr(sm, "RELEASES_API", f"http://127.0.0.1:{server.port}/releases/latest")
    monkeypatch.setattr(sm, "RELEASE_DOWNLOAD_BASE", f"http://127.0.0.1:{server.port}/download/")
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(DownloadCancelled):
        download_latest_stockfish(cancel_event=cancel, destination_dir=tmp_path / "engine")
    assert not list((tmp_path / "engine").glob("stockfish*.exe"))


def test_asset_priority_prefers_universal_build():
    names = [
        "stockfish-windows-x86-64.zip",
        "stockfish-windows-x86-64-sse41-popcnt.zip",
        "stockfish-windows-x86-64-avx2.zip",
        "stockfish-windows-x86-64-universal.zip",
        "stockfish-windows-x86-64-bmi2.zip",
        "stockfish-android-armv8.zip",
    ]
    assert sorted(names, key=sm._asset_sort_key)[0] == "stockfish-windows-x86-64-universal.zip"
    assert sm.format_size(1536) == "2 KB"
    assert sm.format_size(5 * 1024 * 1024) == "5.0 MB"
