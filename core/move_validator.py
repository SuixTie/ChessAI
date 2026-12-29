"""Validation of recognised or user supplied chess positions."""
from __future__ import annotations

from dataclasses import dataclass, field

import chess

STARTING_PLACEMENT = chess.STARTING_BOARD_FEN


@dataclass
class PositionValidation:
    ok: bool
    placement_fen: str
    errors: list[str] = field(default_factory=list)
    side_to_move_hint: chess.Color | None = None
    turn_was_ambiguous: bool = False

    @property
    def message(self) -> str:
        return "; ".join(self.errors)


def _piece_counts(board: chess.Board) -> tuple[dict[chess.Color, int], dict[chess.Color, int]]:
    totals = {chess.WHITE: 0, chess.BLACK: 0}
    pawns = {chess.WHITE: 0, chess.BLACK: 0}
    for square, piece in board.piece_map().items():
        totals[piece.color] += 1
        if piece.piece_type == chess.PAWN:
            pawns[piece.color] += 1
    return totals, pawns


def validate_placement(
    placement_fen: str, preferred_turn: chess.Color | None = None
) -> PositionValidation:
    """Check whether a piece-placement string is a plausible chess position.

    The check deliberately allows composed positions (e.g. several queens after
    promotions) but rejects impossible material, missing kings, pawns on the
    first/last rank, adjacent kings and positions where the side *not* to move
    is in check.
    """
    errors: list[str] = []
    cleaned = (placement_fen or "").strip()
    # Be forgiving if a full FEN was supplied instead of just the placement.
    parts = cleaned.split()
    if len(parts) >= 4 and parts[1] in ("w", "b"):
        cleaned = parts[0]

    board = chess.Board(None)
    try:
        board.set_board_fen(cleaned)
    except ValueError as exc:
        return PositionValidation(False, cleaned, [f"Invalid piece placement: {exc}"])

    normalized = board.board_fen()
    totals, pawns = _piece_counts(board)

    for color, name in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        kings = len(board.pieces(chess.KING, color))
        if kings != 1:
            errors.append(f"{name} must have exactly one king (found {kings})")
        if pawns[color] > 8:
            errors.append(f"{name} has more than 8 pawns ({pawns[color]})")
        if totals[color] > 16:
            errors.append(f"{name} has more than 16 pieces ({totals[color]})")
        for sq in board.pieces(chess.PAWN, color):
            rank = chess.square_rank(sq)
            if rank in (0, 7):
                errors.append(f"{name} pawn cannot stand on rank {rank + 1}")
                break

    wk = board.king(chess.WHITE)
    bk = board.king(chess.BLACK)
    if wk is not None and bk is not None and chess.square_distance(wk, bk) <= 1:
        errors.append("Kings cannot stand next to each other")

    if errors:
        return PositionValidation(False, normalized, errors)

    # Determine a side to move for which the position is self-consistent:
    # the player who just moved may not have left their own king in check.
    candidates: list[chess.Color] = []
    if preferred_turn is not None:
        candidates.append(preferred_turn)
    candidates.extend(c for c in (chess.WHITE, chess.BLACK) if c != preferred_turn)
    valid_turns: list[chess.Color] = []
    for turn in candidates:
        board.turn = turn
        board.castling_rights = 0
        board.ep_square = None
        opponent = not turn
        if wk is not None and bk is not None:
            if not board.is_attacked_by(turn, board.king(opponent)):
                valid_turns.append(turn)

    if not valid_turns:
        errors.append("Both kings are in check — impossible position")
        return PositionValidation(False, normalized, errors)

    hint = valid_turns[0]
    return PositionValidation(
        True,
        normalized,
        [],
        side_to_move_hint=hint,
        turn_was_ambiguous=len(valid_turns) > 1,
    )


def infer_castling_rights(board: chess.Board) -> int:
    """Best-effort castling rights from king/rook positions (used on resync)."""
    rights = 0
    if board.king(chess.WHITE) == chess.E1:
        if board.piece_at(chess.H1) == chess.Piece(chess.ROOK, chess.WHITE):
            rights |= chess.BB_H1
        if board.piece_at(chess.A1) == chess.Piece(chess.ROOK, chess.WHITE):
            rights |= chess.BB_A1
    if board.king(chess.BLACK) == chess.E8:
        if board.piece_at(chess.H8) == chess.Piece(chess.ROOK, chess.BLACK):
            rights |= chess.BB_H8
        if board.piece_at(chess.A8) == chess.Piece(chess.ROOK, chess.BLACK):
            rights |= chess.BB_A8
    return rights


def build_board_from_placement(
    placement_fen: str,
    preferred_turn: chess.Color | None = None,
    fullmove_number: int = 1,
    castling_rights: int | None = None,
) -> tuple[chess.Board | None, PositionValidation]:
    """Build a legal ``chess.Board`` from a piece placement string."""
    validation = validate_placement(placement_fen, preferred_turn)
    if not validation.ok or validation.side_to_move_hint is None:
        return None, validation
    board = chess.Board(None)
    board.set_board_fen(validation.placement_fen)
    board.turn = validation.side_to_move_hint
    if castling_rights is None:
        board.castling_rights = infer_castling_rights(board)
    else:
        board.castling_rights = int(castling_rights) & infer_castling_rights(board)
    board.ep_square = None
    board.halfmove_clock = 0
    board.fullmove_number = max(1, int(fullmove_number))
    # Rebuild the castling hash / FEN state after direct attribute changes.
    fen = board.fen()
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        validation.ok = False
        validation.errors.append(f"Could not build position: {exc}")
        return None, validation
    return board, validation


def validate_full_fen(fen: str) -> chess.Board:
    """Strictly validate a complete FEN entered by the user or read from a PGN."""
    text = (fen or "").strip()
    if not text:
        raise ValueError("FEN is empty")
    try:
        board = chess.Board(text)
    except ValueError as exc:
        raise ValueError(f"Invalid FEN: {exc}") from exc
    status = board.status()
    if status != chess.STATUS_VALID:
        status_flags = [
            ("STATUS_EMPTY", "no pieces"),
            ("STATUS_NO_WHITE_KING", "White king missing"),
            ("STATUS_NO_BLACK_KING", "Black king missing"),
            ("STATUS_TOO_MANY_KINGS", "too many kings"),
            ("STATUS_PAWNS_ON_BACKRANK", "pawn on back rank"),
            ("STATUS_TOO_MANY_WHITE_PAWNS", "too many white pawns"),
            ("STATUS_TOO_MANY_BLACK_PAWNS", "too many black pawns"),
            ("STATUS_TOO_MANY_WHITE_PIECES", "too many white pieces"),
            ("STATUS_TOO_MANY_BLACK_PIECES", "too many black pieces"),
            ("STATUS_TOO_MANY_CHECKERS", "too many checking pieces"),
            ("STATUS_KINGS_ADJACENT", "kings adjacent"),
            ("STATUS_OPPOSITE_CHECK", "side not to move is in check"),
            ("STATUS_IMPOSSIBLE_CHECK", "impossible check configuration"),
            ("STATUS_BAD_CASTLING_RIGHTS", "bad castling rights"),
            ("STATUS_INVALID_EP_SQUARE", "invalid en-passant square"),
        ]
        reasons: list[str] = []
        for attr, label in status_flags:
            flag = getattr(chess, attr, 0)  # some flags only exist in newer python-chess
            if flag and status & flag:
                reasons.append(label)
        raise ValueError("Illegal position: " + (", ".join(reasons) or "invalid FEN"))
    return board


def is_starting_placement(placement_fen: str) -> bool:
    return (placement_fen or "").strip().split(" ")[0] == STARTING_PLACEMENT
