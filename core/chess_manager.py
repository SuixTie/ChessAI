"""High-level chess position manager built on top of python-chess."""
from __future__ import annotations

import io
import logging
import time
from dataclasses import dataclass, field

import chess
import chess.pgn

from core.game_state import MoveRecord
from core.move_validator import (
    build_board_from_placement,
    validate_full_fen,
    validate_placement,
)

log = logging.getLogger(__name__)


@dataclass
class PlacementUpdate:
    kind: str  # same | move | resync | invalid
    fen_before: str | None = None
    move: chess.Move | None = None
    san: str | None = None
    record: MoveRecord | None = None
    message: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.kind in ("move", "resync")


class ChessManager:
    """Maintains a full chess position (including castling / en-passant data).

    Screen recognition only provides piece placement.  The manager first tries
    to explain an observed change as exactly one legal move from the current
    position; only if that fails does it resynchronise the position from the
    placement string.
    """

    def __init__(self) -> None:
        self.board: chess.Board = chess.Board()
        self.history: list[MoveRecord] = []
        self.last_move: MoveRecord | None = None

    # ------------------------------------------------------------------ info
    @property
    def fen(self) -> str:
        return self.board.fen()

    @property
    def placement_fen(self) -> str:
        return self.board.board_fen()

    @property
    def turn_name(self) -> str:
        return "white" if self.board.turn == chess.WHITE else "black"

    def turn_color(self) -> chess.Color:
        return self.board.turn

    def is_game_over(self) -> bool:
        return self.board.is_game_over(claim_draw=True)

    def game_over_reason(self) -> str:
        b = self.board
        if b.is_checkmate():
            winner = "Black" if b.turn == chess.WHITE else "White"
            return f"Checkmate — {winner} wins"
        if b.is_stalemate():
            return "Draw — stalemate"
        if b.is_insufficient_material():
            return "Draw — insufficient material"
        if b.is_seventyfive_moves():
            return "Draw — 75-move rule"
        if b.is_fivefold_repetition():
            return "Draw — fivefold repetition"
        if b.is_repetition(3):
            return "Draw — threefold repetition"
        return ""

    # ------------------------------------------------------------- placement
    def sync_placement(
        self,
        placement_fen: str,
        preferred_turn: chess.Color | None = None,
        origin: str = "recognized",
        orientation: str | None = None,
    ) -> PlacementUpdate:
        """Reconcile an observed piece placement with the tracked game state."""
        if preferred_turn is None:
            preferred_turn = self.board.turn
        validation = validate_placement(placement_fen, preferred_turn)
        if not validation.ok:
            return PlacementUpdate("invalid", errors=list(validation.errors), message=validation.message)

        normalized = validation.placement_fen
        if normalized == self.board.board_fen():
            return PlacementUpdate("same", fen_before=self.fen)

        # 1) Try to explain the change as one legal move from the current board.
        matches: list[chess.Move] = []
        if not self.board.is_game_over():
            for move in self.board.legal_moves:
                probe = self.board.copy(stack=False)
                probe.push(move)
                if probe.board_fen() == normalized:
                    matches.append(move)
        if matches:
            move = matches[0]
            # Prefer a non-promotion match only if there is ambiguity (rare).
            if len(matches) > 1:
                non_promo = [m for m in matches if not m.promotion]
                if non_promo:
                    move = non_promo[0]
            before_fen = self.fen
            mover = "white" if self.board.turn == chess.WHITE else "black"
            try:
                san = self.board.san(move)
            except (ValueError, AssertionError):
                san = move.uci()
            self.board.push(move)
            record = MoveRecord(
                ply=len(self.history) + 1,
                move_uci=move.uci(),
                san=san,
                fen_after=self.fen,
                color=mover,
                origin=origin,
                timestamp=time.time(),
            )
            self.history.append(record)
            self.last_move = record
            return PlacementUpdate(
                "move", fen_before=before_fen, move=move, san=san, record=record,
                message=f"{san} detected" if origin == "recognized" else f"Position updated: {san}",
            )

        # 2) Otherwise resynchronise.  Castling rights are inferred from piece
        # positions; full FEN / PGN input remains the way to set exact metadata.
        before_resync = self.fen
        board, rebuilt = build_board_from_placement(
            normalized,
            preferred_turn=preferred_turn,
            fullmove_number=max(1, self.board.fullmove_number),
        )
        if board is None or not rebuilt.ok:
            return PlacementUpdate("invalid", errors=list(rebuilt.errors), message=rebuilt.message)
        self.board = board
        self.last_move = None
        return PlacementUpdate(
            "resync", fen_before=before_resync,
            message="Position synchronised from the board (not a single legal move)",
        )

    # ------------------------------------------------------------- full loads
    def load_fen(self, fen: str) -> chess.Board:
        board = validate_full_fen(fen)
        self.board = board
        self.history = []
        self.last_move = None
        return board

    def load_placement(
        self,
        placement_fen: str,
        turn: chess.Color = chess.WHITE,
        origin: str = "manual",
    ) -> None:
        board, validation = build_board_from_placement(placement_fen, preferred_turn=turn)
        if board is None:
            raise ValueError("; ".join(validation.errors) or "Invalid piece placement")
        self.board = board
        self.history = []
        self.last_move = None

    def load_pgn(self, pgn_text: str) -> dict[str, str]:
        """Load the main line of a PGN game. Returns basic headers."""
        if not (pgn_text or "").strip():
            raise ValueError("PGN text is empty")
        stream = io.StringIO(pgn_text)
        game = chess.pgn.read_game(stream)
        if game is None:
            raise ValueError("No game found in PGN")
        if game.errors:
            # python-chess stops the main line at the first broken move and stores
            # the problem in ``game.errors``; surface it instead of silently
            # loading a truncated game.
            details = "; ".join(str(err) for err in game.errors[:3])
            raise ValueError(f"Invalid PGN: {details}")
        moves = list(game.mainline_moves())
        placeholders = {"", "?", "????.??.??", "*"}
        if not moves and all(str(v) in placeholders for v in game.headers.values()):
            raise ValueError("No game found in PGN")
        board = game.board()
        if not board.is_valid():
            raise ValueError("PGN starts from an invalid position")
        records: list[MoveRecord] = []
        for index, move in enumerate(moves, start=1):
            if move not in board.legal_moves:
                raise ValueError(f"Illegal move in PGN at ply {index}: {move.uci()}")
            mover = "white" if board.turn == chess.WHITE else "black"
            san = board.san(move)
            board.push(move)
            records.append(
                MoveRecord(
                    ply=index, move_uci=move.uci(), san=san, fen_after=board.fen(),
                    color=mover, origin="pgn", timestamp=time.time(),
                )
            )
        self.board = board
        self.history = records
        self.last_move = records[-1] if records else None
        headers = {k: v for k, v in game.headers.items()}
        return headers

    def reset_startpos(self) -> None:
        self.board = chess.Board()
        self.history = []
        self.last_move = None

    def toggle_turn(self) -> chess.Board:
        """Flip the side to move, validating the resulting position."""
        probe = self.board.copy(stack=False)
        probe.turn = not probe.turn
        probe.ep_square = None
        # Make sure the new side-not-to-move is not left in check.
        fen = probe.fen()
        try:
            new_board = validate_full_fen(fen)
        except ValueError:
            # Try without castling rights if they conflict with the new turn.
            probe.castling_rights = 0
            new_board = validate_full_fen(probe.fen())
        self.board = new_board
        if self.last_move is not None:
            self.last_move = None
        return self.board

    def push_uci(self, uci: str, origin: str = "manual") -> MoveRecord:
        try:
            move = chess.Move.from_uci(uci)
        except ValueError as exc:
            raise ValueError(f"Invalid UCI move: {uci}") from exc
        if move not in self.board.legal_moves:
            raise ValueError(f"Illegal move: {uci}")
        mover = "white" if self.board.turn == chess.WHITE else "black"
        san = self.board.san(move)
        before = self.fen
        self.board.push(move)
        record = MoveRecord(
            ply=len(self.history) + 1, move_uci=move.uci(), san=san, fen_after=self.fen,
            color=mover, origin=origin, timestamp=time.time(),
        )
        self.history.append(record)
        self.last_move = record
        log.debug("Pushed %s (%s) from %s", san, uci, before)
        return record

    def legal_moves(self) -> list[chess.Move]:
        return list(self.board.legal_moves)

    def move_san(self, move: chess.Move) -> str:
        try:
            return self.board.san(move)
        except Exception:
            return move.uci()
