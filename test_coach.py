import os
import shutil
import sys
import time

import chess

sys.path.insert(0, os.path.dirname(__file__))
import apex
import maia3
import tracking


def test_helpers():
    b = chess.Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
    mv = b.parse_san("Ra8#")
    assert "checkmate" in apex._describe_move(b, mv)

    mate = chess.Board(
        "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    info = apex.game_over_summary(mate)
    assert info["label"] == "0-1" and info["reason"] == "Checkmate"

    stale = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
    info = apex.game_over_summary(stale)
    assert info["label"] == "½-½" and info["reason"] == "Stalemate"
    assert apex.game_over_summary(chess.Board()) is None


def _rows(board):
    flat = tracking.board_labels(board)
    return [flat[i * 8:(i + 1) * 8] for i in range(8)]


def test_premove_tracking():
    start = chess.Board()
    conf = [[0.9] * 8 for _ in range(8)]

    preview = start.copy()
    preview.turn = chess.BLACK
    preview.push_uci("e7e5")
    board, kind, _ = tracking.track(start, _rows(preview), conf)
    assert kind == "premove"
    assert board.fen() == start.fen()

    final = start.copy()
    final.push_san("e4")
    final.push_san("e5")
    board, kind, moves = tracking.track(start, _rows(final), conf)
    assert kind == "move"
    assert board.fen() == final.fen()
    assert [m.uci() for m in moves] == ["e2e4", "e7e5"]

    race = chess.Board("8/8/8/8/4P3/8/8/4K2k b - - 0 1")
    raced = race.copy()
    raced.remove_piece_at(chess.E4)
    raced.set_piece_at(chess.D5, chess.Piece(chess.PAWN, chess.WHITE))
    board, kind, _ = tracking.track(race, _rows(raced), conf)
    assert kind == "premove"
    assert board.fen() == race.fen()


def test_tracking():
    prev = chess.Board("r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1")
    rows = _rows(prev)
    rows[0][0] = rows[0][7] = "."
    rows[7][0] = rows[7][7] = "."
    rows[0][4], rows[1][4] = "k", "."
    rows[7][4], rows[6][4] = "K", "."
    conf = [[0.8] * 8 for _ in range(8)]
    board, kind, _ = tracking.track(prev, rows, conf)
    assert kind in ("move", "guess")
    assert board.is_valid()
    assert not board.castling_xfen().replace("-", "")

    start = chess.Board()
    start.push_san("e4")
    start.push_san("e5")
    rows = _rows(start)
    conf = [[0.9] * 8 for _ in range(8)]
    board, kind, moves = tracking.track(chess.Board(), rows, conf)
    assert kind == "move" and [m.uci() for m in moves] == ["e2e4", "e7e5"]
    assert board.fen() == start.fen()

    rows = _rows(chess.Board())
    board, kind, _ = tracking.track(None, rows, conf)
    assert kind == "new" and board.castling_xfen() == "KQkq"


def test_midgame_tracking():
    fen = "r1bqkbnr/1ppp1ppp/p1n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4"
    prev = chess.Board(fen)
    nxt = prev.copy()
    nxt.push_san("d4")
    conf = [[0.9] * 8 for _ in range(8)]
    board, kind, moves = tracking.track(prev, _rows(nxt), conf)
    assert kind == "move"
    assert board.fen() == nxt.fen()
    assert [m.uci() for m in moves] == ["d2d4"]


def test_maia3():
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        print("maia3: skipped (onnxruntime unavailable)")
        return
    if not os.path.isfile(maia3.default_model_path()):
        print("maia3: skipped (model not cached)")
        return
    m = maia3.Maia3()
    res = m.predict(chess.Board(), self_elo=1600)
    legal = {mv.uci() for mv in chess.Board().legal_moves}
    assert res["best"]["uci"] in legal
    assert abs(sum(res["wdl"].values()) - 1.0) < 1e-4


def test_analyzers():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QCoreApplication
    try:
        app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    except Exception as e:
        print("analyzers: skipped (Qt unavailable):", e)
        return

    mate_fen = (
        "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    tactics_fen = "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1"
    engines = []
    for path in ("/usr/games/stockfish", shutil.which("stockfish")):
        if path and os.path.isfile(path) and path not in engines:
            engines.append(path)
    sf19 = apex.find_sf19_command()
    if sf19:
        engines.append(sf19)
    if not engines:
        print("analyzers: skipped (no engine found)")
        return

    for cmd in engines:
        got = []
        a = apex.Analyzer(cmd)
        a.resultReady.connect(got.append)
        a.request(mate_fen, 1, 1, 0.16, 0.3)
        deadline = time.time() + 8
        while time.time() < deadline and not any(
                r.get("fen") == mate_fen for r in got):
            app.processEvents()
            time.sleep(0.03)
        a.request(tactics_fen, 2, 1, 0.16, 0.4)
        deadline = time.time() + 10
        while time.time() < deadline and not any(
                r.get("fen") == tactics_fen and r.get("stage") == "deep"
                for r in got):
            app.processEvents()
            time.sleep(0.03)
        a.stop()
        a.thread.join(timeout=2)
        term = [r for r in got if r.get("fen") == mate_fen]
        assert term and term[0]["terminal"]["label"] == "0-1"
        best = [r for r in got if r.get("fen") == tactics_fen and r.get("moves")]
        assert best[-1]["moves"][0]["san"] == "Ra8#"
        assert "checkmate" in best[-1]["moves"][0]["desc"]
        label = "sf19" if isinstance(cmd, list) else os.path.basename(cmd)
        print(f"analyzer {label}: PASS")

    extras = [
        (label, cmd) for label, cmd in apex.discover_engines().items()
        if label not in ("Stockfish (native)", "Stockfish 19 (WASM)")
    ]
    for idx, (label, cmd) in enumerate(extras):
        got = []
        a = apex.Analyzer(cmd)
        a.resultReady.connect(got.append)
        a.request(tactics_fen, 10 + idx, 1, 0.15, 0.0)
        deadline = time.time() + 8
        while time.time() < deadline and not any(
                r.get("moves") or r.get("error") for r in got):
            app.processEvents()
            time.sleep(0.03)
        a.stop()
        a.thread.join(timeout=2)
        errors = [r for r in got if r.get("error")]
        results = [r for r in got if r.get("moves")]
        assert results and not errors, (label, got)
        print(f"analyzer {label}: PASS")


if __name__ == "__main__":
    test_helpers()
    test_tracking()
    test_premove_tracking()
    test_midgame_tracking()
    test_maia3()
    test_analyzers()
    print("RESULT: PASS")
