"""Conversion between visual recognition grids, orientations and FEN placement."""
from __future__ import annotations

from dataclasses import dataclass

import chess

from core.move_validator import STARTING_PLACEMENT, validate_placement

CLASS_TO_FEN = {
    "wK": "K", "wQ": "Q", "wR": "R", "wB": "B", "wN": "N", "wP": "P",
    "bK": "k", "bQ": "q", "bR": "r", "bB": "b", "bN": "n", "bP": "p",
}
FEN_TO_CLASS = {v: k for k, v in CLASS_TO_FEN.items()}

_EMPTY_GRID = tuple("." for _ in range(8))


def grid_to_placement(labels: list[list[str]], orientation: str = "white") -> str:
    """Convert a visual 8×8 label grid (row 0 = top) into a FEN placement."""
    if len(labels) != 8 or any(len(row) != 8 for row in labels):
        raise ValueError("Expected an 8×8 label grid")
    ranks: list[list[str]] = [["." for _ in range(8)] for _ in range(8)]  # rank 1..8
    for r in range(8):
        for c in range(8):
            label = labels[r][c]
            sym = CLASS_TO_FEN.get(label, ".")
            if orientation == "white":
                file_idx = c
                rank_idx = 7 - r
            else:
                file_idx = 7 - c
                rank_idx = r
            ranks[rank_idx][file_idx] = sym
    rows: list[str] = []
    for rank_idx in range(7, -1, -1):
        empty = 0
        parts: list[str] = []
        for sym in ranks[rank_idx]:
            if sym == ".":
                empty += 1
            else:
                if empty:
                    parts.append(str(empty))
                    empty = 0
                parts.append(sym)
        if empty:
            parts.append(str(empty))
        rows.append("".join(parts))
    return "/".join(rows)


def placement_to_grid(placement_fen: str, orientation: str = "white") -> list[list[str]]:
    """Inverse of :func:`grid_to_placement`."""
    board = chess.Board(None)
    board.set_board_fen(placement_fen.strip().split()[0])
    grid = [["." for _ in range(8)] for _ in range(8)]
    for sq, piece in board.piece_map().items():
        sym = piece.symbol()
        cls = FEN_TO_CLASS.get(sym, ".")
        rank_idx = chess.square_rank(sq)
        file_idx = chess.square_file(sq)
        if orientation == "white":
            r = 7 - rank_idx
            c = file_idx
        else:
            r = rank_idx
            c = 7 - file_idx
        grid[r][c] = cls
    return grid


def standard_visual_grid(orientation: str = "white") -> list[list[str]]:
    return placement_to_grid(STARTING_PLACEMENT, orientation)


# A signed orientation score below this magnitude is treated as ambiguous.
# Pawns are the strongest signal because they only move away from their home
# rank; kings stay near home much longer than the other pieces, while queens,
# rooks, bishops and knights travel across the board and add more noise than
# signal on sparse boards.
ORIENTATION_THRESHOLD = 3.0


@dataclass(frozen=True)
class OrientationResolution:
    orientation: str
    resolved: bool
    detected: str | None = None
    score: float = 0.0
    source: str = "fallback"  # setting | evidence | continuity | fallback


def orientation_score(labels: list[list[str]]) -> float:
    """Signed evidence for white being at the bottom of the visual grid.

    Positive values favour white-at-bottom, negative values favour
    black-at-bottom.  A white pawn on row 6 (second visual row from the bottom)
    is typical for white-at-bottom and contributes positively; a white pawn on
    row 1 contributes negatively.  Pawns contribute linearly with their
    distance from the middle of the board, which stays reliable when pawns
    advance.  Kings contribute at half weight.  Other pieces are ignored: in
    the middlegame and endgame they are too mobile and frequently cause the
    wrong orientation on boards with few pawns.
    """
    score = 0.0
    for r in range(8):
        dev = r - 3.5
        for c in range(8):
            label = labels[r][c]
            if not isinstance(label, str) or len(label) != 2:
                continue
            color = label[0]
            kind = label[1]
            if color not in ("w", "b"):
                continue
            if kind == "P":
                weight = 1.0
            elif kind == "K":
                weight = 0.5
            else:
                continue
            score += dev * weight if color == "w" else -dev * weight
    return score


def detect_bottom(labels: list[list[str]]) -> str | None:
    """Return only confident observed orientation, never a previous/default."""
    score = orientation_score(labels)
    if score >= ORIENTATION_THRESHOLD:
        return "white"
    if score <= -ORIENTATION_THRESHOLD:
        return "black"
    return None


def _placement_symbol_map(placement_fen: str) -> dict[int, str] | None:
    text = (placement_fen or "").strip()
    if not text:
        return None
    board = chess.Board(None)
    try:
        board.set_board_fen(text.split()[0])
    except (ValueError, IndexError):
        return None
    return {square: piece.symbol() for square, piece in board.piece_map().items()}


def _placement_distance(placement_fen: str, reference: dict[int, str]) -> int:
    board = chess.Board(None)
    try:
        board.set_board_fen(placement_fen)
    except ValueError:
        return 64
    current = {square: piece.symbol() for square, piece in board.piece_map().items()}
    distance = 0
    for square in range(64):
        if current.get(square) != reference.get(square):
            distance += 1
    return distance


def resolve_orientation_info(
    labels: list[list[str]],
    setting: str = "auto",
    previous: str = "white",
    preferred_turn: str = "white",
    previous_placement: str = "",
    previous_resolved: bool = False,
) -> OrientationResolution:
    """Resolve orientation with evidence, stickiness and temporal continuity.

    ``previous_placement`` is the canonical (orientation-independent) placement
    of the last stable board.  A single move changes at most a handful of
    squares, whereas reading the current grid under the wrong orientation moves
    every piece to its 180-degree-rotated square.  This lets the resolver reject
    transient flips and stay resolved in sparse endgames where the board alone
    no longer reveals which colour is at the bottom.
    """
    prev = previous if previous in ("white", "black") else "white"
    if setting in ("white", "black"):
        return OrientationResolution(setting, True, source="setting")
    if setting != "auto":
        return OrientationResolution(prev, bool(previous_resolved), source="fallback")

    score = orientation_score(labels)
    if score >= ORIENTATION_THRESHOLD:
        detected: str | None = "white"
    elif score <= -ORIENTATION_THRESHOLD:
        detected = "black"
    else:
        detected = None

    reference = _placement_symbol_map(previous_placement) if previous_placement else None
    if reference is not None:
        alt = "black" if prev == "white" else "white"
        placement_prev = grid_to_placement(labels, prev)
        placement_alt = grid_to_placement(labels, alt)
        dist_prev = _placement_distance(placement_prev, reference)
        dist_alt = _placement_distance(placement_alt, reference)
        valid_prev = validate_placement(placement_prev).ok
        valid_alt = validate_placement(placement_alt).ok

        # Continuity: the previous orientation explains the board as the same
        # position (or one move away).  The flipped orientation moves almost
        # every piece, so it cannot match even a slightly noisy frame.
        if dist_prev <= 4 and dist_prev < dist_alt:
            return OrientationResolution(prev, True, detected, score, "continuity")
        if dist_alt <= 4 and dist_alt < dist_prev:
            return OrientationResolution(alt, True, detected, score, "continuity")
        if dist_prev <= 10 and dist_alt - dist_prev >= 8:
            return OrientationResolution(prev, True, detected, score, "continuity")
        if dist_alt <= 10 and dist_prev - dist_alt >= 8:
            return OrientationResolution(alt, True, detected, score, "continuity")
        if dist_prev < dist_alt and valid_prev and not valid_alt:
            return OrientationResolution(prev, True, detected, score, "continuity")
        if dist_alt < dist_prev and valid_alt and not valid_prev:
            return OrientationResolution(alt, True, detected, score, "continuity")

    if detected is not None:
        return OrientationResolution(detected, True, detected, score, "evidence")

    return OrientationResolution(prev, bool(previous_resolved), None, score, "fallback")


def resolve_orientation(
    labels: list[list[str]],
    setting: str = "auto",
    previous: str = "white",
    preferred_turn: str = "white",
    previous_placement: str = "",
    previous_resolved: bool = False,
) -> str:
    """Resolve board orientation. Returns 'white' or 'black' (colour at bottom)."""
    return resolve_orientation_info(
        labels,
        setting=setting,
        previous=previous,
        preferred_turn=preferred_turn,
        previous_placement=previous_placement,
        previous_resolved=previous_resolved,
    ).orientation


def visual_square_index(row: int, col: int, orientation: str) -> chess.Square:
    """Chess square index for a visual grid cell."""
    if orientation == "white":
        rank_idx = 7 - row
        file_idx = col
    else:
        rank_idx = row
        file_idx = 7 - col
    return chess.square(file_idx, rank_idx)


def square_to_visual(square: chess.Square, orientation: str) -> tuple[int, int]:
    rank_idx = chess.square_rank(square)
    file_idx = chess.square_file(square)
    if orientation == "white":
        return 7 - rank_idx, file_idx
    return rank_idx, 7 - file_idx
