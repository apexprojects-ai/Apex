"""Track a chess position across screen snapshots using legal-move matching."""

import chess

import vision

PIECE_COLOR = {
    "P": chess.WHITE, "N": chess.WHITE, "B": chess.WHITE,
    "R": chess.WHITE, "Q": chess.WHITE, "K": chess.WHITE,
    "p": chess.BLACK, "n": chess.BLACK, "b": chess.BLACK,
    "r": chess.BLACK, "q": chess.BLACK, "k": chess.BLACK,
}


def flatten_rows(rows):
    return [ch for row in rows for ch in row]


def conf_flat(conf_rows):
    return [c for row in conf_rows for c in row]


def board_labels(board):
    """Flat 64 labels in canonical rank8..rank1, a..h order."""
    out = []
    for r in range(8):
        for c in range(8):
            p = board.piece_at(chess.square(c, 7 - r))
            out.append(p.symbol() if p else ".")
    return out


def valid_castling_xfen(board):
    """Castling rights that are still supported by the pieces on the board."""
    parts = []
    if board.king(chess.WHITE) == chess.E1:
        p = board.piece_at(chess.H1)
        if p and p.piece_type == chess.ROOK and p.color == chess.WHITE:
            parts.append("K")
        p = board.piece_at(chess.A1)
        if p and p.piece_type == chess.ROOK and p.color == chess.WHITE:
            parts.append("Q")
    if board.king(chess.BLACK) == chess.E8:
        p = board.piece_at(chess.H8)
        if p and p.piece_type == chess.ROOK and p.color == chess.BLACK:
            parts.append("k")
        p = board.piece_at(chess.A8)
        if p and p.piece_type == chess.ROOK and p.color == chess.BLACK:
            parts.append("q")
    return "".join(parts) or "-"


def rows_to_board(rows, turn=chess.WHITE, castling="-", ep="-"):
    fen = vision.rows_to_fen_board(rows)
    return chess.Board(f"{fen} {('w' if turn else 'b')} {castling} {ep} 0 1")


def _match_cost(cand_board, rec_flat, rec_conf):
    labels = board_labels(cand_board)
    mismatches = 0
    conf_sum = 0.0
    for i in range(64):
        if labels[i] == rec_flat[i]:
            conf_sum += max(0.0, rec_conf[i])
        else:
            mismatches += 1
    return mismatches, -conf_sum


def _search(prev_board, rec_flat, rec_conf, depth):
    """Best legal move sequence from prev_board matching the recognized grid."""
    initial = _match_cost(prev_board, rec_flat, rec_conf)[0]
    frontier = [(prev_board, [])]
    best = None
    for ply in range(depth):
        new_frontier = []
        for board, moves in frontier:
            for mv in board.legal_moves:
                nb = board.copy()
                nb.push(mv)
                cost = _match_cost(nb, rec_flat, rec_conf)
                if best is None or cost < best[0]:
                    best = (cost, nb, moves + [mv])
                if ply + 1 < depth and cost[0] < initial:
                    new_frontier.append((nb, moves + [mv]))
        frontier = new_frontier
        if not frontier:
            break
        if best is not None and best[0][0] == 0:
            break
    return best


def _looks_like_premove(prev_board, rec_flat):
    """True when the grid shows one piece relocated by the side not to move."""
    prev = board_labels(prev_board)
    diffs = [i for i in range(64) if prev[i] != rec_flat[i]]
    if len(diffs) != 2:
        return False
    premover = not prev_board.turn
    for origin, dest in (diffs, diffs[::-1]):
        if prev[origin] == "." or rec_flat[origin] != ".":
            continue
        moved = prev[origin]
        if PIECE_COLOR.get(moved) != premover:
            continue
        landed = rec_flat[dest]
        if landed == "." or PIECE_COLOR.get(landed) != premover:
            continue
        if landed == moved:
            return True
        if moved.upper() == "P" and landed.upper() in "QRBN":
            return True
    return False


def _premove_match(prev_board, rec_flat, rec_conf, max_cost):
    """Match a premove by the side not to move without changing the turn."""
    probe = prev_board.copy()
    probe.turn = not prev_board.turn
    best = _search(probe, rec_flat, rec_conf, depth=1)
    if best is not None and best[0][0] <= max_cost:
        return best
    if _looks_like_premove(prev_board, rec_flat):
        return (0, 0.0), prev_board, []
    return None


def _infer_turn(prev_board, rec_flat):
    """Fallback: guess whose pieces moved by looking at changed squares."""
    prev = board_labels(prev_board)
    ev = {chess.WHITE: 0, chess.BLACK: 0}
    for i in range(64):
        if prev[i] != rec_flat[i]:
            if prev[i] in PIECE_COLOR:
                ev[PIECE_COLOR[prev[i]]] += 1
            if rec_flat[i] in PIECE_COLOR:
                ev[PIECE_COLOR[rec_flat[i]]] += 1
    mover = chess.WHITE if ev[chess.WHITE] >= ev[chess.BLACK] else chess.BLACK
    return not mover


def track(prev_board, rec_rows, rec_conf_rows, max_cost=4.0):
    """Update the tracked board from a recognized grid.

    Returns (board, kind, move) where kind is one of:
      'new'     - no previous board
      'same'    - position unchanged
      'move'    - a legal move (or two) was matched
      'premove' - an out-of-turn premove is visible; keep the old board
      'guess'   - could not match legally, built directly from recognition
    """
    rec_flat = flatten_rows(rec_rows)
    rc = conf_flat(rec_conf_rows)

    if sum(1 for x in rec_flat if x != ".") < 2:
        return prev_board, "same", None

    if prev_board is None:
        if rec_flat == board_labels(chess.Board()):
            return chess.Board(), "new", None
        for turn in (chess.WHITE, chess.BLACK):
            board = rows_to_board(rec_rows, turn)
            if board.is_valid():
                return board, "new", None
        board = rows_to_board(rec_rows, chess.WHITE)
        return board, "new", None

    if rec_flat == board_labels(prev_board):
        return prev_board, "same", None

    best = _search(prev_board, rec_flat, rc, depth=1)
    if best is None or best[0][0] > 0:
        best2 = _search(prev_board, rec_flat, rc, depth=2)
        if best2 is not None and (
                best is None or best2[0][0] < best[0][0]):
            best = best2

    premove = _premove_match(prev_board, rec_flat, rc, max_cost)
    if premove is not None and (
            best is None or premove[0] < best[0]):
        return prev_board, "premove", premove[2]

    if best is not None and best[0][0] <= max_cost:
        _, nb, moves = best
        return nb, "move", moves

    turn = _infer_turn(prev_board, rec_flat)
    prev_castling = valid_castling_xfen(prev_board)
    for try_turn in (turn, not turn):
        try:
            probe = rows_to_board(rec_rows, try_turn, "-", "-")
            if not probe.is_valid():
                continue
            allowed = valid_castling_xfen(probe)
            castling = "".join(
                ch for ch in prev_castling if ch in allowed) or "-"
            board = rows_to_board(rec_rows, try_turn, castling, "-")
            return board, "guess", None
        except Exception:
            continue
    return prev_board, "same", None
