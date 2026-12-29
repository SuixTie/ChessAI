"""Conversion between visual recognition grids, orientations and FEN placement."""
from __future__ import annotations

import chess

from core.move_validator import STARTING_PLACEMENT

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


def resolve_orientation(
    labels: list[list[str]],
    setting: str = "auto",
    previous: str = "white",
    preferred_turn: str = "white",
) -> str:
    """Resolve board orientation. Returns 'white' or 'black' (colour at bottom)."""
    if setting in ("white", "black"):
        return setting
    if setting != "auto":
        return previous if previous in ("white", "black") else "white"

    white_start = standard_visual_grid("white")
    black_start = standard_visual_grid("black")
    occ = 0
    match_white = 0
    match_black = 0
    for r in range(8):
        for c in range(8):
            if labels[r][c] != ".":
                occ += 1
                if labels[r][c] == white_start[r][c]:
                    match_white += 1
                if labels[r][c] == black_start[r][c]:
                    match_black += 1
    if occ >= 10:
        if match_white >= occ * 0.75 and match_white >= match_black + 4:
            return "white"
        if match_black >= occ * 0.75 and match_black >= match_white + 4:
            return "black"

    # Heuristic for mid-game positions: the side whose pieces occupy its home
    # two ranks and whose pawns point away from them gives away the orientation.
    white_bottom_score = 0
    white_top_score = 0
    black_bottom_score = 0
    black_top_score = 0
    for r in range(8):
        for c in range(8):
            label = labels[r][c]
            if label.startswith("w"):
                # white home is the bottom; pawns on rank 2 are the second visual
                # row from the bottom when white is at the bottom.
                if r >= 6:
                    white_bottom_score += 1
                elif r <= 1:
                    white_top_score += 1
                if label == "wP" and r == 6:
                    white_bottom_score += 3
                if label == "wP" and r == 1:
                    white_top_score += 3
            elif label.startswith("b"):
                if r <= 1:
                    black_top_score += 1
                elif r >= 6:
                    black_bottom_score += 1
                if label == "bP" and r == 1:
                    black_top_score += 3
                if label == "bP" and r == 6:
                    black_bottom_score += 3
    white_votes = white_bottom_score + black_top_score
    black_votes = black_bottom_score + white_top_score
    if white_votes >= black_votes + 4 and white_votes > 0:
        return "white"
    if black_votes >= white_votes + 4 and black_votes > 0:
        return "black"
    return previous if previous in ("white", "black") else "white"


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
