"""Move validator, chess manager and formatting helpers."""
from __future__ import annotations

import chess
import pytest

from core.chess_manager import ChessManager
from core.game_state import format_eval, format_nodes
from core.move_validator import (
    build_board_from_placement,
    validate_full_fen,
    validate_placement,
)


# --------------------------------------------------------------- validator
def test_starting_position_is_valid_for_both_turns():
    v = validate_placement(chess.STARTING_BOARD_FEN, preferred_turn=chess.WHITE)
    assert v.ok and v.side_to_move_hint == chess.WHITE
    assert v.placement_fen == chess.STARTING_BOARD_FEN

    v_black = validate_placement(chess.STARTING_BOARD_FEN, preferred_turn=chess.BLACK)
    assert v_black.ok and v_black.side_to_move_hint == chess.BLACK


def test_placement_accepts_full_fen_and_normalizes():
    v = validate_placement("4k3/8/8/8/8/8/8/4K2R b K - 0 1")
    assert v.ok
    assert v.placement_fen == "4k3/8/8/8/8/8/8/4K2R"


@pytest.mark.parametrize(
    "placement, fragment",
    [
        ("8/8/8/8/8/8/8/8", "king"),
        ("4k3/8/8/8/8/8/8/8", "White must have exactly one king"),
        ("4k3/8/8/8/8/8/8/4K2R", None),  # sanity: this one is valid
        ("4k3/8/8/8/8/8/4K3/4R3", None),  # sanity: valid
        ("4k3/8/8/8/8/8/4P3/4K3", None),
        ("4k3/8/8/8/8/4p3/8/4K3", None),
        ("4k3/8/8/8/8/8/8/4p1K1", "rank 1"),  # black pawn on e1
        ("P3k3/8/8/8/8/8/8/4K3", "rank 8"),  # white pawn on a8
        ("8/8/8/8/8/8/3k4/4K3", "next to each other"),
        ("4k3/pppppppp/8/8/8/P7/PPPPPPPP/4K3", "more than 8 pawns"),  # 9 white pawns
        ("not a fen", "Invalid piece placement"),
    ],
)
def test_placement_errors(placement, fragment):
    v = validate_placement(placement)
    if fragment is None:
        assert v.ok, v.errors
    else:
        assert not v.ok
        assert any(fragment.lower() in e.lower() for e in v.errors), v.errors


def test_both_kings_in_check_is_rejected():
    # White rook a8 checks the black king on e8; black rook a1 checks the white king on e1.
    v = validate_placement("R3k3/8/8/8/8/8/8/r3K3")
    assert not v.ok
    assert any("both kings" in e.lower() for e in v.errors)


def test_side_not_to_move_in_check_picks_the_legal_turn():
    # White rook on e2 checks the black king on e8: Black must be to move
    # (White cannot have just moved and left Black's king in check).
    v = validate_placement("4k3/8/8/8/8/8/4R3/4K3", preferred_turn=chess.WHITE)
    assert v.ok
    assert v.side_to_move_hint == chess.BLACK
    assert v.turn_was_ambiguous is False
    # If the caller already prefers Black to move, the hint simply agrees.
    assert validate_placement("4k3/8/8/8/8/8/4R3/4K3", preferred_turn=chess.BLACK).side_to_move_hint == chess.BLACK


def test_build_board_from_placement_infers_castling_rights():
    board, v = build_board_from_placement("r3k2r/8/8/8/8/8/8/R3K2R", preferred_turn=chess.WHITE)
    assert v.ok and board is not None
    assert board.fen().split()[1] == "w"
    assert board.fen().split()[2] == "KQkq"
    assert board.turn == chess.WHITE


def test_validate_full_fen():
    assert validate_full_fen(chess.STARTING_FEN).fen() == chess.STARTING_FEN
    for bad in ("", "garbage", "4k3/8/8/8/8/8/8/4K2R w KQkq - 0 1x"):
        with pytest.raises(ValueError):
            validate_full_fen(bad)
    # Side not to move in check is not a legal game position.
    with pytest.raises(ValueError) as exc:
        validate_full_fen("4k3/8/8/8/8/8/4R3/4K3 w - - 0 1")
    assert "side not to move" in str(exc.value).lower()
    # With Black to move the same placement is a legal (check) position.
    assert validate_full_fen("4k3/8/8/8/8/8/4R3/4K3 b - - 0 1").is_check()


# ----------------------------------------------------------- chess manager
def test_initial_manager_state():
    cm = ChessManager()
    assert cm.fen == chess.STARTING_FEN
    assert cm.history == [] and cm.last_move is None
    assert cm.turn_name == "white"
    assert not cm.is_game_over()


def test_push_uci_legal_and_illegal():
    cm = ChessManager()
    rec = cm.push_uci("e2e4", origin="manual")
    assert rec.san == "e4" and rec.color == "white" and rec.ply == 1
    assert cm.turn_name == "black"
    assert cm.history == [rec] and cm.last_move is rec
    with pytest.raises(ValueError):
        cm.push_uci("e2e5")
    with pytest.raises(ValueError):
        cm.push_uci("zzzz")


def test_sync_placement_recognizes_single_legal_move_and_keeps_castling():
    cm = ChessManager()
    after_e4 = chess.Board()
    after_e4.push_uci("e2e4")
    upd = cm.sync_placement(after_e4.board_fen(), preferred_turn=chess.WHITE, origin="recognized")
    assert upd.kind == "move" and upd.changed
    assert upd.move == chess.Move.from_uci("e2e4") and upd.san == "e4"
    assert cm.fen == after_e4.fen()  # castling / ep preserved exactly
    assert upd.record in cm.history


def test_sync_placement_detects_castling_as_one_move():
    cm = ChessManager()
    for u in ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6"):
        cm.push_uci(u)
    probe = cm.board.copy()
    probe.push_uci("e1g1")
    upd = cm.sync_placement(probe.board_fen(), preferred_turn=chess.WHITE)
    assert upd.kind == "move" and upd.move.uci() == "e1g1" and upd.san == "O-O"
    assert cm.board.fen() == probe.fen()


def test_sync_placement_same_position_is_noop():
    cm = ChessManager()
    before = cm.fen
    upd = cm.sync_placement(chess.STARTING_BOARD_FEN)
    assert upd.kind == "same" and not upd.changed
    assert cm.fen == before and cm.history == []


def test_sync_placement_same_after_move_is_noop():
    cm = ChessManager()
    cm.push_uci("e2e4")
    cm.push_uci("e7e5")
    before = cm.fen
    upd = cm.sync_placement(cm.board.board_fen(), preferred_turn=chess.WHITE)
    assert upd.kind == "same"
    assert cm.fen == before and len(cm.history) == 2


def test_sync_placement_resync_when_not_a_single_move():
    cm = ChessManager()
    # White's g2 pawn vanished without black having captured it: not one legal move.
    target = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPP1P/RNBQKBNR"
    upd = cm.sync_placement(target, preferred_turn=chess.WHITE)
    assert upd.kind == "resync"
    assert cm.board.board_fen() == target
    assert cm.board.turn == chess.WHITE
    assert cm.history == []


def test_sync_placement_resync_changes_board_and_infers_rights():
    cm = ChessManager()
    # Remove white's b1 knight and black's g8 knight — clearly not one move.
    target = "rnbqkb1r/pppppppp/8/8/8/8/PPPPPPPP/R1BQKBNR"
    upd = cm.sync_placement(target, preferred_turn=chess.WHITE)
    assert upd.kind == "resync"
    assert cm.board.board_fen() == target
    assert cm.board.turn == chess.WHITE
    assert cm.board.castling_rights == chess.BB_A1 | chess.BB_H1 | chess.BB_A8 | chess.BB_H8
    assert cm.fen.split()[2] == "KQkq"
    assert cm.last_move is None
    # Further observation of the same placement is a no-op.
    assert cm.sync_placement(target).kind == "same"


def test_sync_placement_invalid_leaves_state_untouched():
    cm = ChessManager()
    cm.push_uci("e2e4")
    before = cm.fen
    upd = cm.sync_placement("8/8/8/8/8/8/8/8")
    assert upd.kind == "invalid" and upd.errors
    assert cm.fen == before


def test_load_fen_and_errors():
    cm = ChessManager()
    cm.load_fen("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq e6 0 2")
    assert cm.board.turn == chess.WHITE
    with pytest.raises(ValueError):
        cm.load_fen("bad fen")


def test_load_pgn():
    pgn = """[Event "Test"]
[White "Alice"]
[Black "Bob"]

1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 1/2-1/2
"""
    cm = ChessManager()
    headers = cm.load_pgn(pgn)
    assert headers["White"] == "Alice" and headers["Result"] == "1/2-1/2"
    assert len(cm.history) == 10
    assert [r.san for r in cm.history[:5]] == ["e4", "e5", "Nf3", "Nc6", "Bb5"]
    assert cm.history[8].san == "O-O" and cm.history[8].color == "white"
    assert cm.last_move is cm.history[-1]
    assert cm.board.fullmove_number == 6


def test_load_pgn_rejects_empty_and_illegal():
    cm = ChessManager()
    with pytest.raises(ValueError):
        cm.load_pgn("   ")
    with pytest.raises(ValueError):
        # Game is already over after Qxf7#; the extra move is illegal.
        cm.load_pgn("1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 5. Ke2")
    with pytest.raises(ValueError):
        cm.load_pgn("not a pgn at all ][")


def test_toggle_turn_and_reset():
    cm = ChessManager()
    cm.push_uci("e2e4")
    cm.toggle_turn()
    assert cm.board.turn == chess.WHITE
    # After toggling, e2e4 is no longer the last move and the ep square is cleared.
    assert cm.last_move is None
    cm.reset_startpos()
    assert cm.fen == chess.STARTING_FEN and cm.history == []


def test_checkmate_detection():
    cm = ChessManager()
    for u in ("f2f3", "e7e5", "g2g4", "d8h4"):
        cm.push_uci(u)
    assert cm.is_game_over()
    assert "Checkmate" in cm.game_over_reason()


def test_format_helpers():
    assert format_eval(0, None) == "0.00"
    assert format_eval(3, None) == "0.00"
    assert format_eval(35, None) == "+0.35"
    assert format_eval(-120, None) == "-1.20"
    assert format_eval(None, 3) == "M3"
    assert format_eval(None, -2) == "-M2"
    assert format_eval(None, None) == "--"
    assert format_nodes(950) == "950"
    assert format_nodes(1500) == "1.5K"
    assert format_nodes(2_300_000) == "2.3M"
    assert format_nodes(1_200_000_000) == "1.20B"
