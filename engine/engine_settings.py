"""Translate application difficulty / engine settings into Stockfish UCI options."""
from __future__ import annotations

import random
from typing import Any, Iterable

import chess.engine

from app.settings import DIFFICULTY_PRESETS, EngineSettings, MoveBehaviorSettings
from core.game_state import CandidateLine


def _clamp_option(value: float, option: Any, default_min: float, default_max: float) -> int:
    lo = getattr(option, "min", None) or default_min
    hi = getattr(option, "max", None) or default_max
    try:
        return int(max(lo, min(hi, value)))
    except TypeError:
        return int(max(default_min, min(default_max, value)))


def build_uci_options(
    engine: EngineSettings,
    supported: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the UCI option dictionary for the current engine settings.

    ``supported`` is ``engine.options`` from python-chess and is used to clamp
    values (for example Stockfish 17+ clamps UCI_Elo to 1320..3190).
    """
    supported = supported or {}

    def clamp_int(name: str, value: int, default_lo: int, default_hi: int) -> int:
        if name in supported:
            return _clamp_option(value, supported[name], default_lo, default_hi)
        return int(max(default_lo, min(default_hi, value)))

    options: dict[str, Any] = {}
    # NOTE: python-chess manages MultiPV automatically (it is passed to
    # ``engine.analysis(..., multipv=N)``); trying to configure it manually
    # raises EngineError("cannot set MultiPV which is automatically managed").
    mapping = {
        "Threads": clamp_int("Threads", int(engine.threads), 1, 1024),
        "Hash": clamp_int("Hash", int(engine.hash_mb), 1, 33554432),
        "Skill Level": clamp_int("Skill Level", int(engine.skill_level), 0, 20),
        "Move Overhead": clamp_int("Move Overhead", int(engine.move_overhead_ms), 0, 5000),
    }
    for key, value in mapping.items():
        if key in supported or not supported:
            options[key] = value

    if "UCI_LimitStrength" in supported or not supported:
        options["UCI_LimitStrength"] = bool(engine.use_elo_limit)
    if engine.use_elo_limit and ("UCI_Elo" in supported or not supported):
        options["UCI_Elo"] = clamp_int("UCI_Elo", int(engine.elo_limit), 1320, 3190)
    return options


def analysis_limit(engine: EngineSettings) -> chess.engine.Limit:
    """Search stops at whichever limit is reached first (depth or time)."""
    depth = max(1, int(engine.depth))
    time_s = max(0.05, float(engine.move_time))
    return chess.engine.Limit(depth=depth, time=time_s)


def describe_difficulty(engine: EngineSettings, preset_key: str) -> str:
    if preset_key in DIFFICULTY_PRESETS:
        p = DIFFICULTY_PRESETS[preset_key]
        return f"{p.label} · Skill {engine.skill_level} · depth {engine.depth} · {engine.move_time:.2f}s"
    parts = [f"Custom", f"Skill {engine.skill_level}", f"depth {engine.depth}", f"{engine.move_time:.2f}s"]
    if engine.use_elo_limit:
        parts.append(f"Elo ≤ {engine.elo_limit}")
    return " · ".join(parts)


def _line_numeric_score(line: CandidateLine) -> float:
    """Score in centipawn-like units (White POV) for comparing candidate lines."""
    if line.mate_in is not None:
        sign = 1.0 if line.mate_in > 0 else -1.0
        return sign * (100000.0 - min(abs(line.mate_in), 100) * 100.0)
    if line.score_cp is not None:
        return float(max(-50000, min(50000, line.score_cp)))
    return 0.0


def select_play_line(
    lines: list[CandidateLine],
    move_behavior: MoveBehaviorSettings,
    rng: random.Random | None = None,
) -> CandidateLine | None:
    """Pick the move to recommend/play, adding optional human-like variability.

    With ``variability == 0`` the engine's top line is always used.  Otherwise
    alternative MultiPV lines within a bounded centipawn window may be chosen
    with a bias towards stronger moves.  The engine's own ``Skill Level`` is the
    primary difficulty control; this adds controlled variety on top of it.
    """
    if not lines:
        return None
    if move_behavior.variability <= 0 or len(lines) == 1:
        return lines[0]
    rng = rng or random
    variability = max(0, min(100, int(move_behavior.variability)))
    scores = [_line_numeric_score(line) for line in lines]
    best_score = max(scores)
    window = 20.0 + variability * 4.0  # 20..420 cp
    candidates: list[tuple[CandidateLine, float]] = []
    for idx, (line, score) in enumerate(zip(lines, scores)):
        if idx == 0:
            candidates.append((line, 1.0))
            continue
        delta = best_score - score
        if delta <= window:
            # Strength bias: close moves are likely; distant moves still possible.
            weight = pow(0.5, delta / max(25.0, window * 0.45)) / (1.0 + 0.25 * idx)
            candidates.append((line, max(0.03, weight)))
    if len(candidates) == 1:
        return candidates[0][0]
    total = sum(w for _, w in candidates)
    r = rng.random() * total
    acc = 0.0
    for line, weight in candidates:
        acc += weight
        if r <= acc:
            return line
    return candidates[-1][0]


def fallback_difficulty_label(preset_key: str) -> str:
    p = DIFFICULTY_PRESETS.get(preset_key)
    return p.label if p else "Custom"
