"""Maia-3 human-like move predictions using the ONNX 5m model.

Board encoding and move vocabulary mirror maia3-js 0.2.0 (the runtime used by
the BEST chess userscript) so the same public model produces the same output.
"""

import hashlib
import os
import threading
import urllib.request

import chess
import numpy as np

MODEL_NAME = "maia3_5m.onnx"
MODEL_SHA256 = "f7bd01b3e41dceb5e93eb9f4c61e9c4db8b35411effd1d8c984b006cd74bb804"
MODEL_URLS = (
    "https://cdn.jsdelivr.net/npm/maia3-js@0.2.0/models/maia3_5m.onnx",
    "https://huggingface.co/cemoss17/maia3-onnx/resolve/main/maia3_5m.onnx",
)
HISTORY = 8
NUM_MOVES = 4352
FILES = "abcdefgh"
PROMO_PIECES = ("q", "r", "b", "n")


def _generate_moves():
    moves = []
    for rank in range(8):
        for file in range(8):
            frm = FILES[file] + str(rank + 1)
            for t_rank in range(8):
                for t_file in range(8):
                    moves.append(frm + FILES[t_file] + str(t_rank + 1))
    for f in range(8):
        for t in range(8):
            for piece in PROMO_PIECES:
                moves.append(f"{FILES[f]}7{FILES[t]}8{piece}")
    return moves


MOVES = _generate_moves()
MOVE_TO_INDEX = {m: i for i, m in enumerate(MOVES)}


def default_model_path():
    override = os.environ.get("APEX_MAIA3_MODEL")
    if override:
        return override
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache")
    return os.path.join(base, "apex", MODEL_NAME)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_model(path=None, progress=None):
    """Download the Maia-3 model into the cache if it is missing or corrupt."""
    path = path or default_model_path()
    if os.path.exists(path):
        try:
            if _sha256_file(path) == MODEL_SHA256:
                return path
        except OSError:
            pass
        try:
            os.remove(path)
        except OSError:
            pass
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    errors = []
    for url in MODEL_URLS:
        tmp = path + ".part"
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Apex chess coach"})
            with urllib.request.urlopen(req, timeout=30) as resp, \
                    open(tmp, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            if _sha256_file(tmp) != MODEL_SHA256:
                raise RuntimeError("checksum mismatch")
            os.replace(tmp, path)
            return path
        except Exception as e:
            errors.append(f"{url}: {e}")
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
    raise RuntimeError("Could not download Maia-3 model (" +
                       "; ".join(errors) + ")")


def mirror_square(sq):
    return sq[0] + str(9 - int(sq[1]))


def mirror_move(uci):
    return mirror_square(uci[:2]) + mirror_square(uci[2:4]) + uci[4:]


def _tokenize(board):
    b = board
    if b.turn == chess.BLACK:
        b = b.copy()
        b.apply_mirror()
    tokens = np.zeros((64, 12), dtype=np.float32)
    for square, piece in b.piece_map().items():
        channel = (piece.piece_type - 1) + (6 if piece.color == chess.BLACK else 0)
        tokens[square, channel] = 1.0
    return tokens


def _history_tokens(boards):
    boards = list(boards)[-HISTORY:]
    per_board = [_tokenize(b) for b in boards]
    pad = HISTORY - len(per_board)
    slots = [per_board[0]] * pad + per_board
    return np.concatenate(slots, axis=1).astype(np.float32)


def _softmax(values):
    arr = np.asarray(values, dtype=np.float64)
    mx = float(np.max(arr))
    ex = np.exp(arr - mx)
    total = float(np.sum(ex))
    if not np.isfinite(total) or total <= 0:
        return np.full(arr.shape, 1.0 / arr.size)
    return ex / total


class Maia3:
    def __init__(self, model_path=None, download=True, progress=None):
        self.model_path = model_path or default_model_path()
        self.download = download
        self.progress = progress
        self._session = None
        self._lock = threading.Lock()

    def _load(self):
        if self._session is not None:
            return self._session
        try:
            import onnxruntime as ort
        except Exception as e:
            raise RuntimeError("onnxruntime is not installed (" + str(e) + ")")
        if not os.path.exists(self.model_path):
            if not self.download:
                raise RuntimeError("Maia-3 model not found: " + self.model_path)
            if self.progress:
                self.progress(0, 0)
            ensure_model(self.model_path, self.progress)
        so = ort.SessionOptions()
        cores = os.cpu_count() or 2
        so.intra_op_num_threads = max(1, min(2, cores))
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(
            self.model_path, sess_options=so, providers=["CPUExecutionProvider"])
        return self._session

    def predict(self, board, self_elo=1600, oppo_elo=None, prior_fens=None):
        if board.is_game_over():
            raise ValueError("Game is already over")
        legal = list(board.legal_moves)
        if not legal:
            raise ValueError("No legal moves")
        session = self._load()
        elo_self = int(max(0, min(5000, round(self_elo))))
        elo_opp = int(max(0, min(5000, round(
            self_elo if oppo_elo is None else oppo_elo))))
        boards = []
        for fen in (prior_fens or [])[-(HISTORY - 1):]:
            try:
                boards.append(chess.Board(fen))
            except Exception:
                continue
        boards.append(board)
        tokens = _history_tokens(boards)[None, :, :]
        feeds = {
            "tokens": tokens,
            "self_elo": np.array([elo_self], dtype=np.int64),
            "oppo_elo": np.array([elo_opp], dtype=np.int64),
        }
        with self._lock:
            logits_move, logits_value = session.run(None, feeds)
        move_logits = np.asarray(logits_move[0], dtype=np.float64)
        value_logits = np.asarray(logits_value[0], dtype=np.float64)

        mirrored = board.turn == chess.BLACK
        mask = np.zeros(NUM_MOVES, dtype=bool)
        entries = []
        for mv in legal:
            uci = mv.uci()
            lookup = mirror_move(uci) if mirrored else uci
            idx = MOVE_TO_INDEX.get(lookup)
            if idx is None:
                continue
            mask[idx] = True
            entries.append((0.0, uci, mv, idx))
        if not entries:
            raise RuntimeError("Maia-3 found no known legal moves")
        masked = np.where(mask, move_logits, -np.inf)
        finite = masked[np.isfinite(masked)]
        if finite.size == 0:
            raise RuntimeError("Maia-3 produced no legal logits")
        ex = np.exp(masked - np.max(finite))
        ex[~mask] = 0.0
        total = float(ex.sum())
        if not np.isfinite(total) or total <= 0:
            probs = np.zeros(NUM_MOVES, dtype=np.float64)
            probs[mask] = 1.0 / float(mask.sum())
        else:
            probs = ex / total
        ranked = sorted(
            ((float(probs[idx]), uci, mv) for _, uci, mv, idx in entries),
            key=lambda item: item[0], reverse=True)
        moves = [{
            "uci": uci,
            "san": board.san(mv),
            "prob": prob,
        } for prob, uci, mv in ranked[:5]]
        wdl_probs = _softmax(value_logits)
        wdl = {
            "loss": float(wdl_probs[0]),
            "draw": float(wdl_probs[1]),
            "win": float(wdl_probs[2]),
        }
        return {
            "best": moves[0],
            "moves": moves,
            "wdl": wdl,
            "win_prob": wdl["win"] + 0.5 * wdl["draw"],
            "elo": elo_self,
        }
