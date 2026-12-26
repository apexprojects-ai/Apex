#!/usr/bin/env python3
"""Apex — reads a mirrored iPhone screen and coaches chess with Stockfish."""

import json
import hmac
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

import chess
import chess.engine
import cv2
import mss
import numpy as np

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QIcon, QImage, QLinearGradient, QPainter,
    QPainterPath, QPen, QPolygonF, QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

import tracking
import vision
import maia3

APP_NAME = "Apex"
AUTH_USER = "Apex"
AUTH_PASSWORD = "barokki"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
TEMPLATES_PATH = os.path.join(HERE, "templates.npz")
ICON_PATH = os.path.join(HERE, "apex.png")
STOCKFISH_PATHS = ["/usr/games/stockfish", "/usr/bin/stockfish"]
SF19_DIR = os.path.join(HERE, "engines", "sf19")
SF19_JS = os.path.join(SF19_DIR, "stockfish-19-lite-single.js")
SF19_WASM = os.path.join(SF19_DIR, "stockfish-19-lite-single.wasm")
SF19_BRIDGE = os.path.join(SF19_DIR, "sf19_uci_bridge.js")
UXPLAY_DIR = os.path.join(HERE, "engines", "uxplay")
UXPLAY_PATH = os.path.join(UXPLAY_DIR, "uxplay")
UXPLAY_LOG = "/tmp/uxplay.log"
HUMAN_ELOS = ["800", "1000", "1200", "1400", "1600", "1800", "2000", "2200", "2400"]
PIECE_NAMES = {
    "P": "pawn", "N": "knight", "B": "bishop",
    "R": "rook", "Q": "queen", "K": "king",
}
ANALYSIS_MODES = {
    "Turbo": (0.16, 0.55),
    "Balanced": (0.25, 0.90),
    "Strong": (0.35, 1.50),
}
LOOP_MS = 110
IDLE_MS = 350
SIG_THRESHOLD = 12.0

PILL_STYLES = {
    "ok": ("#0b2b1e", "#62e39c", "#2a7f5a"),
    "warn": ("#30230d", "#f8c661", "#80622a"),
    "off": ("#101c27", "#91a7ba", "#294053"),
    "err": ("#34171a", "#fca5a5", "#7a3037"),
}


DEBUG = os.environ.get("APEX_DEBUG", "") not in ("", "0", "false", "False")


def verify_credentials(username, password):
    return (hmac.compare_digest(username, AUTH_USER)
            and hmac.compare_digest(password, AUTH_PASSWORD))


def dlog(*parts):
    if not DEBUG:
        return
    try:
        with open("/tmp/apex_debug.log", "a") as f:
            f.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in parts) + "\n")
    except Exception:
        pass


def load_config():
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def find_node():
    candidates = [
        shutil.which("node"),
        os.path.expanduser("~/.local/bin/node"),
        "/usr/local/bin/node",
        "/usr/bin/node",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def find_sf19_command():
    node = find_node()
    if not node or not os.path.isfile(SF19_JS) or not os.path.isfile(SF19_WASM):
        return None
    if not os.path.isfile(SF19_BRIDGE):
        return None
    return [node, SF19_BRIDGE, SF19_JS]


def find_uxplay_command():
    candidates = [
        UXPLAY_PATH,
        os.path.join(os.path.expanduser("~"), ".local", "bin", "uxplay"),
        "/usr/local/bin/uxplay",
        shutil.which("uxplay"),
        "/usr/bin/uxplay",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def game_over_summary(board):
    """Terminal state for a board, or None when play continues."""
    if board.is_checkmate():
        white_won = board.turn == chess.BLACK
        return {
            "label": "1-0" if white_won else "0-1",
            "reason": "Checkmate",
            "desc": "Checkmate — White wins" if white_won
                    else "Checkmate — Black wins",
            "winner": 1 if white_won else -1,
        }
    if board.is_stalemate():
        return {"label": "½-½", "reason": "Stalemate",
                "desc": "Draw by stalemate", "winner": 0}
    if board.is_insufficient_material():
        return {"label": "½-½", "reason": "Insufficient material",
                "desc": "Draw — insufficient material", "winner": 0}
    if board.is_seventyfive_moves():
        return {"label": "½-½", "reason": "75-move rule",
                "desc": "Draw by 75-move rule", "winner": 0}
    if board.is_fivefold_repetition():
        return {"label": "½-½", "reason": "Fivefold repetition",
                "desc": "Draw by fivefold repetition", "winner": 0}
    return None


def set_pill(lbl, text, state):
    bg, fg, border = PILL_STYLES.get(state, PILL_STYLES["off"])
    lbl.setText(f"●  {text}")
    lbl.setStyleSheet(
        f"background:{bg}; color:{fg}; border:1px solid {border};"
        "border-radius:12px; padding:5px 12px; font-size:10px; font-weight:800;")


STYLE = """
QWidget {
    color: #dce8f3;
    font-family: "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 13px;
}
QWidget#root {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #071016, stop:0.48 #09141c, stop:1 #081513);
}
QLabel { background: transparent; }
QFrame#topBar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #0e1d27, stop:0.55 #0d1922, stop:1 #0b1b18);
    border: 1px solid #1f3341;
    border-radius: 16px;
}
QFrame#card {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #101d27, stop:1 #0c161f);
    border: 1px solid #1e3040;
    border-radius: 16px;
}
QFrame#controlsCard {
    background: #0d1821;
    border: 1px solid #1c2d3b;
    border-radius: 14px;
}
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #1a2937, stop:1 #14212d);
    color: #e7f1fa;
    border: 1px solid #2b4053;
    border-radius: 10px;
    padding: 9px 15px;
    font-weight: 700;
    min-height: 18px;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #213649, stop:1 #1a2c3b);
    border-color: #3d5a72;
}
QPushButton:pressed { background: #101b25; }
QPushButton:focus { border-color: #4ade80; }
QPushButton:disabled {
    color: #5f7386; background: #111b24; border-color: #1c2a36;
}
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #1c9c58, stop:1 #147a45);
    border-color: #37c97a;
    color: #f4fff9;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #25b268, stop:1 #188b50);
    border-color: #5ee59a;
}
QPushButton#primary:pressed { background: #106439; }
QPushButton#ghost { background: transparent; border-color: transparent; }
QPushButton#ghost:hover { background: #172633; border-color: #2b4053; }
QComboBox, QLineEdit {
    background: #081119;
    color: #edf5fb;
    border: 1px solid #24384a;
    border-radius: 9px;
    padding: 7px 10px;
    selection-background-color: #15803d;
}
QComboBox:hover, QLineEdit:hover { border-color: #33516a; }
QComboBox:focus, QLineEdit:focus {
    border-color: #34d399;
    background: #0a151e;
}
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #101c26;
    border: 1px solid #2b4255;
    border-radius: 8px;
    selection-background-color: #15803d;
    outline: 0;
}
QCheckBox { color: #c6d6e5; spacing: 9px; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border-radius: 5px;
    border: 1px solid #385066;
    background: #081119;
}
QCheckBox::indicator:hover { border-color: #4ade80; }
QCheckBox::indicator:checked {
    background: #22c55e;
    border-color: #4ade80;
}
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { width: 7px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical {
    background: #2a4054; border-radius: 3px; min-height: 26px;
}
QScrollBar::handle:vertical:hover { background: #3a5872; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QWidget#loginRoot {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #050a0f, stop:0.5 #0a131b, stop:1 #071713);
}
QFrame#loginCard {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #111f2b, stop:1 #0b151e);
    border: 1px solid #223849;
    border-radius: 20px;
}
QLabel#loginLogo {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #145c3b, stop:1 #0c332b);
    color: #7af0b8;
    border: 1px solid #2d9b6b;
    border-radius: 20px;
    font-size: 42px;
    font-weight: 800;
}
QLabel#loginBrand {
    color: #f2fbf7;
    font-size: 34px;
    font-weight: 900;
}
QLabel#loginTagline {
    color: #7591a4;
    font-size: 12px;
    font-weight: 600;
}
QLabel#loginHeading {
    color: #f2fbf7;
    font-size: 22px;
    font-weight: 800;
}
QLabel#loginDesc {
    color: #849eb2;
    font-size: 12px;
}
QLabel#fieldLabel {
    color: #6f8ea4;
    font-size: 10px;
    font-weight: 800;
}
QLineEdit#loginInput {
    background: #071119;
    border: 1px solid #22394a;
    border-radius: 10px;
    padding: 11px 13px;
    color: #eef7fd;
    font-size: 13px;
}
QLineEdit#loginInput:hover { border-color: #35566e; }
QLineEdit#loginInput:focus { border-color: #34d399; background: #091720; }
QPushButton#loginButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #15803d, stop:1 #0d9488);
    border: 1px solid #34d399;
    border-radius: 10px;
    color: #f3fff9;
    font-size: 13px;
    font-weight: 800;
    padding: 12px 16px;
}
QPushButton#loginButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #1a9a4a, stop:1 #10aaa0);
    border-color: #6ee7b7;
}
QPushButton#loginButton:pressed { background: #0f6b3d; }
QLabel#loginError {
    color: #fca5a5;
    font-size: 12px;
    font-weight: 600;
}
QLabel#loginMeta {
    color: #547084;
    font-size: 10px;
    font-weight: 700;
}
QLabel#loginFooter {
    color: #4e677a;
    font-size: 11px;
}
"""


class ScreenCapture:
    def __init__(self):
        self.mss = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        self.rect = None
        self.win_id = None
        self.kind = "none"
        self.last_lookup = 0.0
        self.lookup_every = 0.4
        self._last_rect = None

    @staticmethod
    def uxplay_pids():
        try:
            out = subprocess.check_output(
                ["pgrep", "-x", "uxplay"], text=True, stderr=subprocess.DEVNULL)
            return [int(x) for x in out.split() if x.strip().isdigit()]
        except Exception:
            return []

    @staticmethod
    def _win_geometry(win):
        try:
            out = subprocess.check_output(
                ["xwininfo", "-id", str(win)], text=True,
                stderr=subprocess.DEVNULL, timeout=1.0)
        except Exception:
            return None
        if "IsViewable" not in out:
            return None
        mx = re.search(r"Absolute upper-left X:\s+(-?\d+)", out)
        my = re.search(r"Absolute upper-left Y:\s+(-?\d+)", out)
        mw = re.search(r"Width:\s+(\d+)", out)
        mh = re.search(r"Height:\s+(\d+)", out)
        if not (mx and my and mw and mh):
            return None
        return int(mx.group(1)), int(my.group(1)), int(mw.group(1)), int(mh.group(1))

    @staticmethod
    def _looks_like_mirror_window(win, pids):
        try:
            out = subprocess.check_output(
                ["xprop", "-id", str(win), "WM_CLASS", "WM_NAME",
                 "_NET_WM_NAME", "_NET_WM_PID"],
                text=True, stderr=subprocess.DEVNULL, timeout=1.0)
        except Exception:
            return False
        low = out.lower()
        if "iphone chess coach" in low or "apex.py" in low:
            return False
        m = re.search(r"_NET_WM_PID\(CARDINAL\) = (\d+)", out)
        if m and int(m.group(1)) in pids:
            return True
        if any(x in low for x in ("terminal", "chromium", "helium", "browser",
                                  "github", "editor", "desktop", "panel", "plank")):
            return False
        return ("uxplay" in low or "airplay" in low or "gstreamer" in low
                or '"apex"' in low or '= "apex"' in low)

    @staticmethod
    def _run_quiet(args):
        try:
            subprocess.run(args, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=1.0)
        except Exception:
            pass

    def _find_uxplay_window(self):
        pids = self.uxplay_pids()
        if not pids:
            return None
        mon = self.mss.monitors[1]
        wins = {}

        def add(win, matched):
            win = str(win).strip()
            if not win or win in ("0", "None"):
                return
            wins[win] = wins.get(win, False) or bool(matched)

        try:
            out = subprocess.check_output(
                ["wmctrl", "-lp"], text=True, stderr=subprocess.DEVNULL)
            for line in out.splitlines():
                parts = line.split(None, 4)
                if len(parts) < 5:
                    continue
                win, _desk, pid_s, _host, title = parts
                try:
                    pid = int(pid_s)
                except ValueError:
                    pid = -1
                if pid == os.getpid():
                    continue
                tl = title.lower()
                if pid in pids:
                    add(win, True)
                elif (("uxplay" in tl or "airplay" in tl
                       or tl.strip() == "apex" or tl.strip() == "uxplay")
                      and not any(b in tl for b in (
                          "terminal", "chromium", "chrome", "helium", "browser",
                          "github", "editor", "apex —", "apex -",
                          "chesscoach", "chess coach", "desktop", "panel",
                          "plank"))):
                    add(win, False)
        except Exception:
            pass
        for pid in pids:
            try:
                out = subprocess.check_output(
                    ["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
                    text=True, stderr=subprocess.DEVNULL, timeout=1.0)
                for w in out.split():
                    add(w, True)
            except Exception:
                pass
        if not wins:
            for pat in ("uxplay", "airplay", "Apex"):
                try:
                    out = subprocess.check_output(
                        ["xdotool", "search", "--onlyvisible", "--name", pat],
                        text=True, stderr=subprocess.DEVNULL, timeout=1.0)
                    for w in out.split():
                        if self._looks_like_mirror_window(w, pids):
                            add(w, False)
                except Exception:
                    pass
        if not wins:
            try:
                out = subprocess.check_output(
                    ["xdotool", "search", "--onlyvisible", "--name", ".*"],
                    text=True, stderr=subprocess.DEVNULL, timeout=1.5)
                for w in out.split():
                    if self._looks_like_mirror_window(w, pids):
                        add(w, False)
            except Exception:
                pass
        best = None
        for win, matched in wins.items():
            rect = self._win_geometry(win)
            if rect is None:
                continue
            x, y, w, h = rect
            if w < 120 or h < 120:
                continue
            if (not matched and w >= mon["width"] * 0.97
                    and h >= mon["height"] * 0.97):
                continue
            area = w * h
            if best is None or area > best[0]:
                best = (area, win, matched, rect)
        if best is None:
            return None
        _, win, _matched, rect = best
        x, y, w, h = rect
        x, y, w, h = rect
        x = max(mon["left"], min(x, mon["left"] + mon["width"] - 4))
        y = max(mon["top"], min(y, mon["top"] + mon["height"] - 4))
        w = max(4, min(w, mon["left"] + mon["width"] - x))
        h = max(4, min(h, mon["top"] + mon["height"] - y))
        return win, (x, y, w, h)

    def grab(self):
        now = time.time()
        if self.rect is None or now - self.last_lookup > self.lookup_every:
            self.last_lookup = now
            found = self._find_uxplay_window()
            if found is None:
                if self.win_id is not None:
                    dlog("mirror window lost", self.win_id)
                self.win_id = None
                self.rect = None
            else:
                win, rect = found
                is_new = win != self.win_id
                self.win_id = win
                self.rect = rect
                if is_new or rect != self._last_rect:
                    dlog("mirror window", win, "rect", rect, "new" if is_new else "moved")
                    if is_new:
                        dlog("windowraise", win)
                        self._run_quiet(["xdotool", "windowraise", win])
                        time.sleep(0.04)
                self._last_rect = rect
        if not self.rect:
            self.kind = "none"
            return None, "none"
        x, y, w, h = self.rect
        region = {"left": x, "top": y, "width": w, "height": h}
        try:
            shot = self.mss.grab(region)
        except Exception:
            self.rect = None
            self.win_id = None
            self.kind = "none"
            return None, "none"
        if shot is None or shot.width < 4 or shot.height < 4:
            self.rect = None
            self.win_id = None
            self.kind = "none"
            return None, "none"
        arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(
            shot.height, shot.width, 4)
        self.kind = "uxplay"
        return arr[:, :, :3].copy(), "uxplay"


def stop_existing_uxplay():
    pids = ScreenCapture.uxplay_pids()
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    deadline = time.time() + 1.0
    while pids and time.time() < deadline:
        pids = [p for p in pids if Apex._pid_alive(p)]
        if pids:
            time.sleep(0.05)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass


def _describe_move(board, move):
    parts = []
    if board.is_castling(move):
        parts.append("castles")
    elif board.is_en_passant(move):
        parts.append("en passant capture")
    elif board.is_capture(move):
        cap = board.piece_at(move.to_square)
        if cap:
            parts.append("captures " + PIECE_NAMES[cap.symbol().upper()])
        else:
            parts.append("captures")
    if move.promotion:
        parts.append("promotes to " + PIECE_NAMES[chess.piece_symbol(move.promotion).upper()])
    if board.gives_check(move):
        after = board.copy()
        after.push(move)
        if after.is_checkmate():
            parts.append("checkmate!")
        else:
            parts.append("check")
    if not parts:
        parts.append("quiet move")
    return ", ".join(parts)


class Analyzer(QObject):
    resultReady = pyqtSignal(dict)

    def __init__(self, engine_path, parent=None):
        super().__init__(parent)
        self.engine_path = engine_path
        self.q = queue.Queue()
        self._stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def request(self, fen, seq, multipv=1, fast_t=0.16, deep_t=0.55):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put((fen, seq, multipv, fast_t, deep_t))

    def stop(self):
        self._stop = True
        self.q.put(None)

    def _run(self):
        engine = None
        spawn_err = None
        threads = max(1, min(4, os.cpu_count() or 2))

        def spawn():
            try:
                e = chess.engine.SimpleEngine.popen_uci(self.engine_path)
                try:
                    e.configure({"Threads": threads, "Hash": 64})
                except Exception:
                    try:
                        e.configure({"Threads": 1, "Hash": 64})
                    except Exception:
                        pass
                return e, None
            except Exception as ex:
                return None, str(ex)

        if self.engine_path:
            engine, spawn_err = spawn()
        while not self._stop:
            try:
                item = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            fen, seq, multipv, fast_t, deep_t = item
            if not self.engine_path:
                self.resultReady.emit(
                    {"fen": fen, "seq": seq, "error": "Stockfish not found"})
                continue
            if engine is None:
                engine, spawn_err = spawn()
                if engine is None:
                    self.resultReady.emit(
                        {"fen": fen, "seq": seq,
                         "error": spawn_err or "Stockfish failed to start"})
                    continue
            try:
                board = chess.Board(fen)
                if (board.king(chess.WHITE) is None
                        or board.king(chess.BLACK) is None
                        or not board.is_valid()):
                    if self.q.empty():
                        self.resultReady.emit({
                            "fen": fen, "seq": seq,
                            "error": "Invalid board position"})
                    continue
                terminal = game_over_summary(board)
                if terminal is not None:
                    if self.q.empty():
                        self.resultReady.emit({
                            "fen": fen, "seq": seq, "error": None,
                            "moves": [], "terminal": terminal})
                    continue

                def analyse(t):
                    infos = engine.analyse(
                        board, chess.engine.Limit(time=t), multipv=multipv)
                    if isinstance(infos, dict):
                        infos = [infos]
                    return infos

                infos = analyse(fast_t)
                if not self.q.empty():
                    continue
                res = self._format(board, infos)
                res.update(seq=seq, stage="fast")
                self.resultReady.emit(res)
                if deep_t > fast_t + 0.02:
                    infos = analyse(deep_t)
                    if not self.q.empty():
                        continue
                    res = self._format(board, infos)
                    res.update(seq=seq, stage="deep")
                    self.resultReady.emit(res)
            except Exception as e:
                if self.q.empty():
                    self.resultReady.emit({"fen": fen, "seq": seq, "error": str(e)})
        if engine is not None:
            try:
                engine.quit()
            except Exception:
                pass

    @staticmethod
    def _format(board, infos):
        moves = []
        depth = 0
        white_cp = None
        white_mate = None
        for info in infos:
            depth = max(depth, int(info.get("depth") or 0))
            score = info.get("score")
            pv = info.get("pv") or []
            if score is None or not pv:
                continue
            move = pv[0]
            if not moves:
                sw = score.pov(chess.WHITE)
                white_mate = sw.mate()
                if white_mate is None:
                    white_cp = int(sw.score(mate_score=10000))
            score = score.pov(board.turn)
            mate = score.mate()
            cp = score.score(mate_score=100000)
            if mate is not None:
                eval_str = f"mate in {mate}" if mate > 0 else f"mated in {-mate}"
                key = (1e9 - mate * 1e6) if mate > 0 else (-1e9 - mate * 1e6)
            else:
                eval_str = f"{cp / 100.0:+.2f}"
                key = float(cp)
            try:
                pv_str = board.variation_san(pv[:6])
            except Exception:
                pv_str = " ".join(m.uci() for m in pv[:6])
            moves.append({
                "san": board.san(move),
                "uci": move.uci(),
                "from": chess.square_name(move.from_square),
                "to": chess.square_name(move.to_square),
                "eval_str": eval_str,
                "key": key,
                "desc": _describe_move(board, move),
                "pv": pv_str,
            })
        moves.sort(key=lambda m: m["key"], reverse=True)
        return {
            "fen": board.fen(),
            "turn": board.turn,
            "side": "White" if board.turn == chess.WHITE else "Black",
            "moves": moves,
            "error": None,
            "depth": depth,
            "white_cp": white_cp,
            "white_mate": white_mate,
        }


class Humanizer(QObject):
    resultReady = pyqtSignal(dict)
    status = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.q = queue.Queue()
        self._stop = False
        self.engine = None
        self._last_pct = -1
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def request(self, fen, history_fens, elo, seq):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put((fen, list(history_fens), elo, seq))

    def stop(self):
        self._stop = True
        self.q.put(None)

    def _progress(self, done, total):
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            if pct == self._last_pct:
                return
            self._last_pct = pct
            self.status.emit(f"Downloading Maia-3 model… {pct}%")
        else:
            self.status.emit("Downloading Maia-3 model…")

    def _run(self):
        while not self._stop:
            try:
                item = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break
            fen, history, elo, seq = item
            try:
                if self.engine is None:
                    self.status.emit("Loading Maia-3…")
                    self.engine = maia3.Maia3(progress=self._progress)
                board = chess.Board(fen)
                res = self.engine.predict(
                    board, self_elo=elo, prior_fens=history)
                res.update(fen=fen, seq=seq, error=None)
                if self.q.empty() and not self._stop:
                    self.resultReady.emit(res)
            except Exception as e:
                if self.q.empty() and not self._stop:
                    self.resultReady.emit(
                        {"fen": fen, "seq": seq, "error": str(e)})


class EvalBar(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cp = None
        self.mate = None
        self.text = None

    def set_eval(self, cp=None, mate=None, text=None):
        self.cp = cp
        self.mate = mate
        self.text = text
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        r = QRectF(1, 5, w - 2, h - 10)
        has_eval = self.mate is not None or self.cp is not None
        if self.mate is not None:
            frac = 1.0 if self.mate > 0 else 0.0
        elif self.cp is not None:
            frac = 0.5 + 0.5 * math.tanh(self.cp / 450.0)
        else:
            frac = 0.5
        path = QPainterPath()
        path.addRoundedRect(r, 11, 11)

        dark = QLinearGradient(r.left(), r.top(), r.left(), r.bottom())
        dark.setColorAt(0.0, QColor("#101f2b"))
        dark.setColorAt(0.5, QColor("#0a141d"))
        dark.setColorAt(1.0, QColor("#060c12"))
        p.fillPath(path, dark)

        p.save()
        p.setClipPath(path)
        if has_eval and frac > 0:
            wr = QRectF(r.x(), r.y(), r.width() * frac, r.height())
            white = QLinearGradient(r.left(), r.top(), r.left(), r.bottom())
            white.setColorAt(0.0, QColor("#fbfdff"))
            white.setColorAt(0.45, QColor("#e4ebf2"))
            white.setColorAt(1.0, QColor("#b7c6d4"))
            p.fillRect(wr, white)
            p.fillRect(QRectF(wr.x(), wr.y(), wr.width(), wr.height() * 0.42),
                       QColor(255, 255, 255, 46))
            if 0.0 < frac < 1.0:
                bx = r.x() + r.width() * frac
                p.setPen(QPen(QColor(6, 12, 18, 170), 2.0))
                p.drawLine(QPointF(bx, r.top()), QPointF(bx, r.bottom()))
                p.setPen(QPen(QColor(255, 255, 255, 105), 1.0))
                p.drawLine(QPointF(bx + 1.2, r.top()),
                           QPointF(bx + 1.2, r.bottom()))
            p.fillRect(QRectF(r.x(), r.y(), r.width(), 1.4),
                       QColor(255, 255, 255, 24))
        elif not has_eval:
            cx = r.center().x()
            p.setPen(QPen(QColor(71, 103, 128, 125), 1.4))
            p.drawLine(QPointF(cx, r.top() + 6), QPointF(cx, r.bottom() - 6))
            p.fillRect(QRectF(r.x(), r.y(), r.width(), 1.4),
                       QColor(255, 255, 255, 18))
        p.restore()

        p.setPen(QPen(QColor("#284052"), 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        if self.text is not None:
            txt = self.text
        elif self.mate is not None:
            txt = f"+M{self.mate}" if self.mate > 0 else f"-M{-self.mate}"
        elif self.cp is not None:
            txt = f"{self.cp / 100.0:+.2f}"
        else:
            txt = "—"
        f = QFont()
        f.setBold(True)
        f.setPointSize(10)
        p.setFont(f)
        fm = p.fontMetrics()
        tw = max(fm.horizontalAdvance(txt) + 24, 52)
        pill = QRectF(r.center().x() - tw / 2.0, r.center().y() - 11, tw, 22)
        shadow = pill.translated(0, 1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 95))
        p.drawRoundedRect(shadow, 9, 9)
        p.setPen(QPen(QColor(57, 86, 108), 1))
        p.setBrush(QColor(6, 14, 21, 232))
        p.drawRoundedRect(pill, 9, 9)
        if self.cp is None and self.mate is None:
            fg = QColor("#829db1")
        elif self.mate is not None:
            fg = QColor("#86efac") if self.mate > 0 else QColor("#fca5a5")
        elif self.cp > 45:
            fg = QColor("#86efac")
        elif self.cp < -45:
            fg = QColor("#fca5a5")
        else:
            fg = QColor("#eef7fd")
        p.setPen(fg)
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, txt)
        p.end()


class PreviewWidget(QWidget):
    rectSelected = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 480)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.frame = None
        self.qimage = None
        self.board_rect = None
        self.flipped = False
        self.arrows = []
        self.fit = (0.0, 0.0, 1.0)
        self.selecting = False
        self.sel_start = None
        self.sel_end = None
        self.chip_state = "none"
        self.chip_text = "NO SIGNAL"
        self.placeholder_title = "Waiting for iPhone mirror"
        self.placeholder_sub = "Control Center → Screen Mirroring → Apex"

    def set_frame(self, frame):
        if frame is None:
            if self.frame is None:
                return
            self.frame = None
            self.qimage = None
            self.update()
            return
        if (self.frame is not None and self.frame.shape == frame.shape
                and np.array_equal(self.frame, frame)):
            return
        self.frame = frame
        h, w = frame.shape[:2]
        self.qimage = QImage(
            frame.data, w, h, 3 * w, QImage.Format.Format_BGR888).copy()
        self.update()

    def set_placeholder(self, title, sub):
        if (title, sub) != (self.placeholder_title, self.placeholder_sub):
            self.placeholder_title = title
            self.placeholder_sub = sub
            self.update()

    def set_chip(self, state, text):
        if (state, text) != (self.chip_state, self.chip_text):
            self.chip_state = state
            self.chip_text = text
            self.update()

    def set_board_rect(self, rect, flipped=None):
        new = tuple(rect) if rect else None
        newf = self.flipped if flipped is None else bool(flipped)
        if new == self.board_rect and newf == self.flipped:
            return
        self.board_rect = new
        self.flipped = newf
        self.update()

    def set_arrows(self, arrows):
        self.arrows = arrows or []
        self.update()

    def _compute_fit(self):
        if self.qimage is None:
            self.fit = (0.0, 0.0, 1.0)
            return self.fit
        iw, ih = self.qimage.width(), self.qimage.height()
        cw, ch = self.width(), self.height()
        m = 12
        s = min((cw - 2 * m) / float(iw), (ch - 2 * m) / float(ih))
        dw, dh = iw * s, ih * s
        self.fit = ((cw - dw) / 2.0, (ch - dh) / 2.0, s)
        return self.fit

    def _widget_to_img(self, wx, wy):
        ox, oy, s = self.fit
        if s <= 0:
            return 0.0, 0.0
        return (wx - ox) / s, (wy - oy) / s

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor("#071119"))
        bg.setColorAt(0.5, QColor("#0a161f"))
        bg.setColorAt(1.0, QColor("#081512"))
        p.fillRect(self.rect(), bg)
        glow = QRadialGradient(w * 0.25, h * 0.18, max(w, h) * 0.62)
        glow.setColorAt(0.0, QColor(52, 211, 153, 30))
        glow.setColorAt(1.0, QColor(52, 211, 153, 0))
        p.fillRect(self.rect(), glow)
        glow2 = QRadialGradient(w * 0.8, h * 0.9, max(w, h) * 0.55)
        glow2.setColorAt(0.0, QColor(45, 212, 191, 22))
        glow2.setColorAt(1.0, QColor(45, 212, 191, 0))
        p.fillRect(self.rect(), glow2)
        if self.qimage is None:
            cx, cy = w / 2.0, h / 2.0
            tile = QRectF(cx - 42, cy - 146, 84, 84)
            tg = QLinearGradient(tile.left(), tile.top(),
                                 tile.right(), tile.bottom())
            tg.setColorAt(0.0, QColor("#176844"))
            tg.setColorAt(1.0, QColor("#0b2f28"))
            p.setPen(QPen(QColor("#35b27c"), 1.3))
            p.setBrush(QBrush(tg))
            p.drawRoundedRect(tile, 22, 22)
            f = QFont("Noto Sans", 44)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#8ff5c4"))
            p.drawText(tile, Qt.AlignmentFlag.AlignCenter, "♞")
            f = QFont("Noto Sans", 15)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#eef8fd"))
            p.drawText(QRectF(20, cy - 44, w - 40, 30),
                       Qt.AlignmentFlag.AlignCenter, self.placeholder_title)
            f = QFont("Noto Sans", 10)
            p.setFont(f)
            p.setPen(QColor("#8aa7ba"))
            p.drawText(QRectF(20, cy - 10, w - 40, 24),
                       Qt.AlignmentFlag.AlignCenter, self.placeholder_sub)
            hint = "CONTROL CENTER   →   SCREEN MIRRORING   →   APEX"
            fh = QFont("DejaVu Sans Mono", 8)
            fh.setBold(True)
            p.setFont(fh)
            fm = p.fontMetrics()
            bw = fm.horizontalAdvance(hint) + 34
            hr = QRectF(cx - bw / 2.0, cy + 42, bw, 28)
            p.setPen(QPen(QColor("#255f48"), 1))
            p.setBrush(QColor("#0b2119"))
            p.drawRoundedRect(hr, 14, 14)
            p.setPen(QColor("#7ee4b5"))
            p.drawText(hr, Qt.AlignmentFlag.AlignCenter, hint)
            p.end()
            return
        ox, oy, s = self._compute_fit()
        iw, ih = self.qimage.width(), self.qimage.height()
        img_rect = QRectF(ox, oy, iw * s, ih * s)
        path = QPainterPath()
        path.addRoundedRect(img_rect, 10, 10)
        p.save()
        p.setClipPath(path)
        p.drawImage(img_rect, self.qimage)
        p.restore()
        p.setPen(QPen(QColor("#273f52"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        if self.board_rect:
            bx, by, bw, bh = self.board_rect
            wx0, wy0 = ox + bx * s, oy + by * s
            bw_s, bh_s = bw * s, bh * s
            p.setPen(QPen(QColor(52, 211, 153, 44), 11))
            p.drawRoundedRect(QRectF(wx0, wy0, bw_s, bh_s), 5, 5)
            p.setPen(QPen(QColor(52, 211, 153, 72), 6))
            p.drawRoundedRect(QRectF(wx0, wy0, bw_s, bh_s), 4, 4)
            p.setPen(QPen(QColor("#34d399"), 2))
            p.drawRoundedRect(QRectF(wx0, wy0, bw_s, bh_s), 3.5, 3.5)
            p.setPen(QPen(QColor(255, 255, 255, 35), 1))
            for i in range(1, 8):
                x = wx0 + bw_s * i / 8.0
                y = wy0 + bh_s * i / 8.0
                p.drawLine(QPointF(x, wy0), QPointF(x, wy0 + bh_s))
                p.drawLine(QPointF(wx0, y), QPointF(wx0 + bw_s, y))
            if self.arrows:
                self._draw_arrows(p, ox, oy, s)

        if self.selecting and self.sel_start and self.sel_end:
            qr = QRectF(self.sel_start, self.sel_end).normalized()
            p.setPen(QPen(QColor(255, 215, 0), 2))
            p.setBrush(QColor(255, 215, 0, 50))
            p.drawRoundedRect(qr, 4, 4)

        f = QFont()
        f.setBold(True)
        f.setPointSize(8)
        p.setFont(f)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(self.chip_text)
        chip = QRectF(18, 18, tw + 38, 26)
        colors = {
            "live": ("#0b2a1e", "#62e39c", "#2a7f5a"),
            "waiting": ("#2b2210", "#f8c661", "#7e612b"),
            "none": ("#101c27", "#91a7ba", "#294053"),
        }
        bgc, fg, border = colors.get(self.chip_state, colors["none"])
        p.setPen(QPen(QColor(border), 1))
        p.setBrush(QColor(bgc))
        p.drawRoundedRect(chip, 13, 13)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(fg))
        p.drawEllipse(QPointF(chip.left() + 14, chip.center().y()), 3.2, 3.2)
        p.setPen(QColor(fg))
        p.drawText(chip.adjusted(23, 0, -8, 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self.chip_text)
        p.end()

    def _draw_arrows(self, p, ox, oy, s):
        bx, by, bw, bh = self.board_rect
        unit = min(bw, bh) * s
        for arr in self.arrows:
            c1, r1 = vision.square_to_vis_xy(arr["from_sq"], self.flipped)
            c2, r2 = vision.square_to_vis_xy(arr["to_sq"], self.flipped)
            x1 = ox + (bx + (c1 + 0.5) * bw / 8.0) * s
            y1 = oy + (by + (r1 + 0.5) * bh / 8.0) * s
            x2 = ox + (bx + (c2 + 0.5) * bw / 8.0) * s
            y2 = oy + (by + (r2 + 0.5) * bh / 8.0) * s
            dx, dy = x2 - x1, y2 - y1
            L = math.hypot(dx, dy)
            if L < 1:
                continue
            ux, uy = dx / L, dy / L
            px, py = -uy, ux
            scale = float(arr.get("scale", 1.0))
            head_len = max(15.0, 0.125 * unit * (0.85 + 0.15 * min(scale, 1.5)))
            head_half = head_len * 0.58
            shaft_w = max(4.0, 0.052 * unit * scale)
            color = QColor(arr.get("color", "#34d399"))
            if not color.isValid():
                color = QColor("#34d399")
            accent = QColor(color)
            accent.setAlpha(236)
            bright = QColor(color.lighter(138))
            bright.setAlpha(248)
            deep = QColor(color.darker(145))
            deep.setAlpha(232)
            dark = QColor(3, 9, 13, 190)
            glow = QColor(color.red(), color.green(), color.blue(), 40)

            tip_x, tip_y = x2, y2
            notch_x = x2 - ux * head_len * 0.70
            notch_y = y2 - uy * head_len * 0.70
            base_x = x2 - ux * head_len
            base_y = y2 - uy * head_len
            wing_lx = base_x + px * head_half
            wing_ly = base_y + py * head_half
            wing_rx = base_x - px * head_half
            wing_ry = base_y - py * head_half
            tip = QPointF(tip_x, tip_y)
            notch = QPointF(notch_x, notch_y)
            wing_l = QPointF(wing_lx, wing_ly)
            wing_r = QPointF(wing_rx, wing_ry)
            head_poly = QPolygonF([tip, wing_l, notch, wing_r])
            head_shadow = QPolygonF([
                QPointF(tip_x + 1.5, tip_y + 2.0),
                QPointF(wing_lx + 1.5, wing_ly + 2.0),
                QPointF(notch_x + 1.5, notch_y + 2.0),
                QPointF(wing_rx + 1.5, wing_ry + 2.0),
            ])

            p.save()
            p.setBrush(Qt.BrushStyle.NoBrush)
            gp = QPen(glow, shaft_w + 12.0, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap)
            p.setPen(gp)
            p.drawLine(QPointF(x1, y1), notch)
            p.setPen(QPen(glow, 4.5, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(glow)
            p.drawPolygon(head_poly)

            p.setBrush(Qt.BrushStyle.NoBrush)
            shp = QPen(QColor(0, 0, 0, 100), shaft_w + 5.0,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(shp)
            p.drawLine(QPointF(x1 + 1.3, y1 + 2.0),
                       QPointF(notch_x + 1.3, notch_y + 2.3))

            p.setPen(QPen(dark, shaft_w + 3.6, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x1, y1), notch)

            grad = QLinearGradient(x1, y1, notch_x, notch_y)
            grad.setColorAt(0.0, deep)
            grad.setColorAt(0.45, accent)
            grad.setColorAt(1.0, bright)
            body_pen = QPen(QBrush(grad), shaft_w)
            body_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(body_pen)
            p.drawLine(QPointF(x1, y1), notch)

            hi_off = shaft_w * 0.22
            hi_pen = QPen(QColor(255, 255, 255, 72),
                          max(1.2, shaft_w * 0.22),
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(hi_pen)
            p.drawLine(QPointF(x1 + px * hi_off, y1 + py * hi_off),
                       QPointF(notch_x + px * hi_off, notch_y + py * hi_off))

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 100))
            p.drawPolygon(head_shadow)
            head_grad = QLinearGradient(base_x, base_y, tip_x, tip_y)
            head_grad.setColorAt(0.0, deep)
            head_grad.setColorAt(0.5, accent)
            head_grad.setColorAt(1.0, bright)
            hp = QPen(dark, 2.4, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(hp)
            p.setBrush(QBrush(head_grad))
            p.drawPolygon(head_poly)

            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 72), 1.2,
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawLine(wing_l, QPointF(tip_x - ux * head_len * 0.16,
                                       tip_y - uy * head_len * 0.16))

            label = arr.get("label")
            if label:
                f = QFont("Noto Sans")
                f.setBold(True)
                f.setPointSize(max(9, int(0.022 * unit)))
                p.setFont(f)
                mx = x1 + dx * 0.43
                my = y1 + dy * 0.43
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(label)
                th = fm.height()
                box = QRectF(mx - tw / 2.0 - 9, my - th / 2.0 - 4,
                             tw + 18, th + 8)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 115))
                p.drawRoundedRect(box.translated(0, 2), 9, 9)
                pg = QLinearGradient(box.left(), box.top(),
                                     box.left(), box.bottom())
                pg.setColorAt(0.0, QColor(13, 27, 36, 244))
                pg.setColorAt(1.0, QColor(5, 12, 17, 240))
                p.setPen(QPen(QColor(color.red(), color.green(),
                                     color.blue(), 155), 1.1))
                p.setBrush(QBrush(pg))
                p.drawRoundedRect(box, 9, 9)
                p.setPen(QColor("#f3fbff"))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
            p.restore()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.qimage is not None:
            self.selecting = True
            self.sel_start = e.position()
            self.sel_end = e.position()
            self.update()

    def mouseMoveEvent(self, e):
        if self.selecting:
            self.sel_end = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        if self.selecting and e.button() == Qt.MouseButton.LeftButton:
            self.selecting = False
            self.sel_end = e.position()
            self.update()
            if self.sel_start and self.sel_end and self.qimage is not None:
                x0, y0 = self._widget_to_img(self.sel_start.x(), self.sel_start.y())
                x1, y1 = self._widget_to_img(self.sel_end.x(), self.sel_end.y())
                ix0, ix1 = sorted((x0, x1))
                iy0, iy1 = sorted((y0, y1))
                iw, ih = self.qimage.width(), self.qimage.height()
                ix0 = max(0, min(ix0, iw - 1))
                iy0 = max(0, min(iy0, ih - 1))
                ix1 = max(ix0 + 1, min(ix1, iw))
                iy1 = max(iy0 + 1, min(iy1, ih))
                if ix1 - ix0 >= 20 and iy1 - iy0 >= 20:
                    self.rectSelected.emit(
                        (int(ix0), int(iy0), int(ix1 - ix0), int(iy1 - iy0)))
            self.sel_start = None
            self.sel_end = None


def _sig_diff(a, b):
    d = np.abs(a - b)
    return float(np.percentile(d, 99))


def _caption(text):
    lbl = QLabel(text.upper())
    lbl.setStyleSheet(
        "color:#78b99c; font-size:10px; font-weight:800; padding-bottom:2px;")
    return lbl


def _card():
    f = QFrame()
    f.setObjectName("card")
    return f


def _center_window(widget):
    scr = QApplication.primaryScreen()
    if scr is None:
        return
    geo = scr.availableGeometry()
    widget.move(geo.x() + (geo.width() - widget.width()) // 2,
                geo.y() + (geo.height() - widget.height()) // 2)


class LoginWindow(QWidget):
    authenticated = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("loginRoot")
        self.setWindowTitle("Apex — Sign in")
        self.setFixedSize(520, 660)
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 34, 40, 24)
        layout.setSpacing(8)

        logo_row = QHBoxLayout()
        logo_row.addStretch(1)
        logo = QLabel("♞")
        logo.setObjectName("loginLogo")
        logo.setFixedSize(72, 72)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_row.addWidget(logo)
        logo_row.addStretch(1)
        layout.addLayout(logo_row)

        brand = QLabel("APEX")
        brand.setObjectName("loginBrand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(brand)
        tagline = QLabel("iPhone chess coach")
        tagline.setObjectName("loginTagline")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(tagline)
        layout.addSpacing(12)

        card = QFrame()
        card.setObjectName("loginCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(28, 24, 28, 22)
        cl.setSpacing(8)

        heading = QLabel("Sign in to Apex")
        heading.setObjectName("loginHeading")
        cl.addWidget(heading)
        desc = QLabel(
            "Unlock live AirPlay mirroring, Stockfish 19 analysis, and "
            "Maia-3 human-like coaching.")
        desc.setObjectName("loginDesc")
        desc.setWordWrap(True)
        cl.addWidget(desc)
        cl.addSpacing(4)

        user_lbl = QLabel("USERNAME")
        user_lbl.setObjectName("fieldLabel")
        cl.addWidget(user_lbl)
        self.user_edit = QLineEdit()
        self.user_edit.setObjectName("loginInput")
        self.user_edit.setPlaceholderText("Enter username")
        self.user_edit.setClearButtonEnabled(True)
        self.user_edit.setMinimumHeight(46)
        self.user_edit.setMaxLength(64)
        self.user_edit.returnPressed.connect(self._focus_password)
        cl.addWidget(self.user_edit)

        pass_lbl = QLabel("PASSWORD")
        pass_lbl.setObjectName("fieldLabel")
        cl.addWidget(pass_lbl)
        self.pass_edit = QLineEdit()
        self.pass_edit.setObjectName("loginInput")
        self.pass_edit.setPlaceholderText("Enter password")
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pass_edit.setMinimumHeight(46)
        self.pass_edit.setMaxLength(128)
        self.pass_edit.returnPressed.connect(self._attempt_login)
        cl.addWidget(self.pass_edit)

        self.error_label = QLabel("")
        self.error_label.setObjectName("loginError")
        self.error_label.setWordWrap(True)
        self.error_label.setMinimumHeight(18)
        cl.addWidget(self.error_label)
        cl.addSpacing(2)

        self.btn_login = QPushButton("Sign in")
        self.btn_login.setObjectName("loginButton")
        self.btn_login.setMinimumHeight(48)
        self.btn_login.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login.clicked.connect(self._attempt_login)
        cl.addWidget(self.btn_login)
        meta = QLabel("AIRPLAY STARTS ONLY AFTER SIGN-IN")
        meta.setObjectName("loginMeta")
        meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(meta)

        layout.addWidget(card)
        layout.addStretch(1)
        footer = QLabel("Protected local workspace · Apex")
        footer.setObjectName("loginFooter")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(footer)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_placed", False):
            self._placed = True
            _center_window(self)
        if not self.user_edit.text().strip():
            self.user_edit.setFocus()
        else:
            self.pass_edit.setFocus()

    def _focus_password(self):
        if self.user_edit.text().strip():
            self.error_label.setText("")
            self.pass_edit.setFocus()
        else:
            self.error_label.setText("Enter your username to continue.")
            self.user_edit.setFocus()

    def _attempt_login(self):
        username = self.user_edit.text().strip()
        password = self.pass_edit.text()
        if verify_credentials(username, password):
            self.error_label.setText("")
            self.pass_edit.clear()
            self.btn_login.setEnabled(False)
            self.authenticated.emit()
            return
        self.error_label.setText(
            "Incorrect username or password. Check your details and try again.")
        self.pass_edit.clear()
        self.pass_edit.setFocus()


class LoadingScreen(QWidget):
    finished = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Apex — Loading")
        self.setWindowIcon(QIcon(ICON_PATH) if os.path.exists(ICON_PATH) else QIcon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.SplashScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(560, 330)
        self.progress = 0.0
        self.started = time.time()
        self.done = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._advance)
        self.timer.start(28)
        _center_window(self)

    def _advance(self):
        elapsed = time.time() - self.started
        self.progress = min(100.0, elapsed / 2.2 * 100.0)
        if self.progress >= 100.0:
            self.timer.stop()
            QTimer.singleShot(180, self._finish)
        self.update()

    def _finish(self):
        if not self.done:
            self.done = True
            self.finished.emit()

    def closeEvent(self, event):
        self.timer.stop()
        event.accept()

    def _stage_text(self):
        if self.progress < 28:
            return "Verifying secure session"
        if self.progress < 56:
            return "Booting Stockfish 19"
        if self.progress < 82:
            return "Preparing board recognition"
        return "Opening Apex workspace"

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        outer = QRectF(1, 1, w - 2, h - 2)
        path = QPainterPath()
        path.addRoundedRect(outer, 26, 26)
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor("#071119"))
        bg.setColorAt(0.55, QColor("#0b1923"))
        bg.setColorAt(1.0, QColor("#0a1c17"))
        p.fillPath(path, bg)
        p.save()
        p.setClipPath(path)
        glow = QRadialGradient(w * 0.16, 0, w * 0.58)
        glow.setColorAt(0.0, QColor(52, 211, 153, 46))
        glow.setColorAt(1.0, QColor(52, 211, 153, 0))
        p.fillRect(outer, glow)
        glow2 = QRadialGradient(w * 0.9, h * 0.92, w * 0.5)
        glow2.setColorAt(0.0, QColor(45, 212, 191, 30))
        glow2.setColorAt(1.0, QColor(45, 212, 191, 0))
        p.fillRect(outer, glow2)
        p.restore()
        p.setPen(QPen(QColor(72, 198, 143, 120), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        cx = w / 2.0
        tile = QRectF(cx - 36, 38, 72, 72)
        tile_grad = QLinearGradient(tile.left(), tile.top(), tile.right(), tile.bottom())
        tile_grad.setColorAt(0.0, QColor("#176844"))
        tile_grad.setColorAt(1.0, QColor("#0b2f28"))
        p.setPen(QPen(QColor("#39b982"), 1.3))
        p.setBrush(QBrush(tile_grad))
        p.drawRoundedRect(tile, 19, 19)
        f = QFont("Noto Sans", 38)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#8ff5c4"))
        p.drawText(tile, Qt.AlignmentFlag.AlignCenter, "♞")

        f = QFont("Noto Sans", 24)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#f3fbf8"))
        p.drawText(QRectF(0, 118, w, 36), Qt.AlignmentFlag.AlignCenter, "APEX")
        f = QFont("Noto Sans", 10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#7f9cae"))
        p.drawText(QRectF(0, 155, w, 22), Qt.AlignmentFlag.AlignCenter,
                   "Preparing your private chess workspace")

        track = QRectF(64, 207, w - 128, 10)
        p.setPen(QPen(QColor("#213648"), 1))
        p.setBrush(QColor("#081119"))
        p.drawRoundedRect(track, 5, 5)
        frac = max(0.0, min(1.0, self.progress / 100.0))
        if frac > 0:
            fill = QRectF(track.left(), track.top(),
                          max(10.0, track.width() * frac), track.height())
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(track, 5, 5)
            p.setClipPath(clip)
            fg = QLinearGradient(track.left(), 0, track.right(), 0)
            fg.setColorAt(0.0, QColor("#16a34a"))
            fg.setColorAt(0.55, QColor("#22c55e"))
            fg.setColorAt(1.0, QColor("#2dd4bf"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(fg))
            p.drawRoundedRect(fill, 5, 5)
            p.setBrush(QColor(255, 255, 255, 40))
            p.drawRoundedRect(QRectF(fill.left() + 2, fill.top() + 1.5,
                                     max(0.0, fill.width() - 4), 2.5), 1.5, 1.5)
            p.restore()

        f = QFont("Noto Sans", 10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#b5ccdc"))
        p.drawText(QRectF(64, 224, 320, 22),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self._stage_text())
        p.setPen(QColor("#6ee7b7"))
        p.drawText(QRectF(w - 130, 224, 66, 22),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"{int(self.progress)}%")

        f = QFont("Noto Sans", 8)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#4e7084"))
        p.drawText(QRectF(0, 276, w, 18), Qt.AlignmentFlag.AlignCenter,
                   "AUTHENTICATED · PREPARING AIRPLAY")
        p.end()


class AppFlow(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.login = None
        self.loading = None
        self.window = None

    def start(self):
        self.login = LoginWindow()
        self.login.authenticated.connect(self._on_login)
        self.login.show()

    def _on_login(self):
        login = self.login
        self.login = None
        self.loading = LoadingScreen()
        self.loading.finished.connect(self._on_loaded)
        self.loading.show()
        if login is not None:
            login.close()
            login.deleteLater()

    def _on_loaded(self):
        self.window = Apex(authenticated=True)
        self.window.show()
        loading = self.loading
        self.loading = None
        if loading is not None:
            loading.close()
            loading.deleteLater()


class Apex(QMainWindow):
    def __init__(self, authenticated=False):
        if not authenticated:
            raise PermissionError("Apex requires sign-in before starting.")
        super().__init__()
        self.authenticated = True
        self.setWindowTitle("Apex — iPhone chess coach")
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))
        self.resize(1380, 860)
        self.setMinimumSize(1080, 680)

        self.cfg = load_config()
        self.capture = ScreenCapture()
        self.board_rect = tuple(self.cfg["board_rect"]) if self.cfg.get("board_rect") else None
        self.flipped = bool(self.cfg.get("flipped", False))
        self.user_color = chess.BLACK if self.flipped else chess.WHITE
        self.calibrated = False
        self.last_frame = None
        self.last_result = None
        self.current_board = None
        self.uxplay_proc = None
        self.uxplay_stopping = False
        self.uxplay_log_pos = 0
        self.uxplay_log_buf = ""
        self.uxplay_stream_started = 0.0
        self.uxplay_fail_times = []
        self.uxplay_restart_at = 0.0
        self.calib_size = None
        self.last_board_detect = 0.0
        self.last_auto_calib = 0.0
        self.prev_sig = None
        self.applied_sig = None
        self.stable_count = 0
        self.mirror_was_active = False
        self.mirror_ui_state = None
        self.analysis_seq = 0
        self.human_seq = 0
        self.human_pending_fen = None
        self.history_fens = []
        self.humanizer = None
        self.engine_specs = {}
        native_engine = self._find_engine()
        if native_engine:
            self.engine_specs["Stockfish (native)"] = native_engine
        sf19_engine = find_sf19_command()
        if sf19_engine:
            self.engine_specs["Stockfish 19 (WASM)"] = sf19_engine
        saved_engine = self.cfg.get("engine")
        if saved_engine in self.engine_specs:
            self.engine_label = saved_engine
        elif "Stockfish 19 (WASM)" in self.engine_specs:
            self.engine_label = "Stockfish 19 (WASM)"
        elif self.engine_specs:
            self.engine_label = next(iter(self.engine_specs))
        else:
            self.engine_label = None
        self.engine_path = self.engine_specs.get(self.engine_label)

        self.rec = vision.Recognizer()
        cs = self.cfg.get("calib_size")
        if cs:
            self.calib_size = (int(cs[0]), int(cs[1]))
        if os.path.exists(TEMPLATES_PATH):
            try:
                self.rec = vision.Recognizer.load(TEMPLATES_PATH)
                if self.board_rect is None and self.rec.rect:
                    self.board_rect = tuple(self.rec.rect)
                if self.rec.rect is not None and self.board_rect is not None:
                    self.rec.rect = self.board_rect
                self.flipped = bool(self.rec.flipped)
                self.user_color = chess.BLACK if self.flipped else chess.WHITE
                self.calibrated = bool(self.rec.templates)
            except Exception:
                self.calibrated = False

        self._build_ui()
        if self.calibrated:
            self.current_board = chess.Board(vision.START_FEN)
            self.update_fen_display()
            self.update_turn_label()
            self._set_board_pill("Board: calibrated", "ok")
            self.set_status("Calibration loaded — reconnect the iPhone mirror to start.")

        self.analyzer = Analyzer(self.engine_path)
        self.analyzer.resultReady.connect(self.on_analysis)
        self._set_engine_pill()
        if self.chk_human.isChecked():
            QTimer.singleShot(0, self._request_human)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.on_tick)
        self.timer.start(IDLE_MS)
        QTimer.singleShot(350, self._autostart_uxplay)

    def _place_on_screen(self):
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        geo = scr.availableGeometry()
        w = min(self.width(), geo.width() - 40)
        h = min(self.height(), geo.height() - 40)
        self.resize(w, h)
        self.move(geo.x() + (geo.width() - w) // 2,
                  geo.y() + (geo.height() - h) // 2)
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_placed", False):
            self._placed = True
            QTimer.singleShot(0, self._place_on_screen)
            QTimer.singleShot(800, self._place_on_screen)

    def _find_engine(self):
        path = shutil.which("stockfish")
        if path:
            return path
        for p in STOCKFISH_PATHS:
            if os.path.exists(p):
                return p
        return None

    def _set_engine_pill(self):
        if not self.engine_path:
            set_pill(self.engine_pill, "Engine: missing", "err")
        elif self.engine_label == "Stockfish 19 (WASM)":
            set_pill(self.engine_pill, "Engine: SF 19 WASM", "ok")
        else:
            set_pill(self.engine_pill, "Engine: Stockfish", "ok")

    def _save_cfg(self):
        self.cfg["board_rect"] = list(self.board_rect) if self.board_rect else None
        self.cfg["flipped"] = self.flipped
        self.cfg["auto_analyze"] = self.chk_auto.isChecked()
        self.cfg["show_arrows"] = self.chk_arrows.isChecked()
        self.cfg["analysis_mode"] = self.combo_mode.currentText()
        self.cfg["calib_size"] = list(self.calib_size) if self.calib_size else None
        if (hasattr(self, "combo_engine") and self.combo_engine.isEnabled()
                and self.combo_engine.currentText() in self.engine_specs):
            self.cfg["engine"] = self.combo_engine.currentText()
        if hasattr(self, "chk_human"):
            self.cfg["humanize"] = self.chk_human.isChecked()
        if hasattr(self, "combo_elo"):
            self.cfg["human_elo"] = self.combo_elo.currentText()
        save_config(self.cfg)

    def set_status(self, msg):
        if self.status_msg.text() != msg:
            self.status_msg.setText(msg)

    def _set_board_pill(self, text, state):
        set_pill(self.board_pill, text, state)

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(12)

        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        header = QHBoxLayout(top_bar)
        header.setContentsMargins(12, 10, 12, 10)
        header.setSpacing(12)
        logo = QLabel("♞")
        logo.setFixedSize(46, 46)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet(
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            "stop:0 #176844, stop:1 #0b2f28);"
            "color:#8ff5c4; font-size:25px; border:1px solid #2d9b6b;"
            "border-radius:13px;")
        header.addWidget(logo)
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("APEX")
        title.setStyleSheet(
            "font-size:21px; font-weight:900; color:#f2fbf7;")
        sub = QLabel("iPhone chess coach  ·  Stockfish 19 + Maia-3")
        sub.setStyleSheet("color:#7995aa; font-size:11px; font-weight:600;")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        header.addLayout(title_col)
        header.addStretch(1)
        self.mirror_pill = QLabel()
        self.board_pill = QLabel()
        self.engine_pill = QLabel()
        set_pill(self.mirror_pill, "Mirror: off", "off")
        set_pill(self.board_pill, "Board: —", "off")
        set_pill(self.engine_pill, "Engine: …", "off")
        for pill in (self.mirror_pill, self.board_pill, self.engine_pill):
            header.addWidget(pill)
        outer.addWidget(top_bar)

        body = QHBoxLayout()
        body.setSpacing(14)
        outer.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(10)
        body.addLayout(left, 1)

        preview_card = _card()
        pcl = QVBoxLayout(preview_card)
        pcl.setContentsMargins(8, 8, 8, 8)
        self.preview = PreviewWidget()
        self.preview.set_board_rect(self.board_rect, self.flipped)
        self.preview.rectSelected.connect(self.on_rect_selected)
        pcl.addWidget(self.preview)
        left.addWidget(preview_card, 1)

        self.status_msg = QLabel("")
        self.status_msg.setWordWrap(True)
        self.status_msg.setStyleSheet(
            "color:#a8bfd2; font-size:12px; font-weight:500;")
        self.status_msg.setMinimumHeight(30)
        self.status_msg.setContentsMargins(2, 0, 2, 0)

        controls_card = QFrame()
        controls_card.setObjectName("controlsCard")
        ccl = QVBoxLayout(controls_card)
        ccl.setContentsMargins(14, 10, 14, 12)
        ccl.setSpacing(9)
        ccl.addWidget(self.status_msg)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(9)
        self.btn_mirror = QPushButton("Start AirPlay")
        self.btn_mirror.setObjectName("primary")
        self.btn_mirror.setToolTip("Start or restart AirPlay mirroring")
        self.btn_mirror.clicked.connect(lambda: self.start_uxplay())
        btn_row.addWidget(self.btn_mirror)
        self.btn_detect = QPushButton("Auto-detect board")
        self.btn_detect.clicked.connect(self.on_autodetect)
        btn_row.addWidget(self.btn_detect)
        self.btn_calibrate = QPushButton("Calibrate at start")
        self.btn_calibrate.clicked.connect(self.on_calibrate)
        btn_row.addWidget(self.btn_calibrate)
        btn_row.addStretch(1)
        hint = QLabel("Auto-detect + auto-calibrate always on")
        hint.setStyleSheet("color:#5f7b8f; font-size:11px; font-weight:600;")
        btn_row.addWidget(hint)
        ccl.addLayout(btn_row)
        left.addWidget(controls_card)

        right = QVBoxLayout()
        right.setSpacing(10)
        body.addLayout(right, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(430)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        panel = QWidget()
        panel.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(panel)
        rl.setContentsMargins(0, 0, 8, 0)
        rl.setSpacing(10)
        scroll.setWidget(panel)
        right.addWidget(scroll)

        self.turn_card = _card()
        tcl = QVBoxLayout(self.turn_card)
        tcl.setContentsMargins(16, 12, 16, 14)
        tcl.setSpacing(4)
        tcl.addWidget(_caption("Turn"))
        self.turn_label = QLabel("Waiting for game…")
        self.turn_label.setStyleSheet(
            "font-size:20px; font-weight:800; color:#f3fbff;")
        tcl.addWidget(self.turn_label)
        rl.addWidget(self.turn_card)

        eval_card = _card()
        ecl = QVBoxLayout(eval_card)
        ecl.setContentsMargins(16, 12, 16, 14)
        ecl.setSpacing(8)
        erow = QHBoxLayout()
        erow.addWidget(_caption("Evaluation"))
        erow.addStretch(1)
        self.stage_label = QLabel("")
        self.stage_label.setStyleSheet(
            "color:#7b98ac; font-size:10px; font-weight:700;")
        erow.addWidget(self.stage_label)
        ecl.addLayout(erow)
        self.eval_bar = EvalBar()
        ecl.addWidget(self.eval_bar)
        rl.addWidget(eval_card)

        best_card = _card()
        bcl = QVBoxLayout(best_card)
        bcl.setContentsMargins(16, 12, 16, 14)
        bcl.setSpacing(4)
        self.best_caption = _caption("Best move")
        bcl.addWidget(self.best_caption)
        self.best_label = QLabel("—")
        self.best_label.setStyleSheet(
            "font-size:34px; font-weight:900; color:#5a768b;")
        self.best_label.setWordWrap(True)
        bcl.addWidget(self.best_label)
        self.best_desc = QLabel("")
        self.best_desc.setStyleSheet("color:#b6cadb; font-size:12px;")
        self.best_desc.setWordWrap(True)
        bcl.addWidget(self.best_desc)
        self.pv_label = QLabel("")
        self.pv_label.setStyleSheet(
            "color:#829db1; font-size:11px; font-family:'DejaVu Sans Mono',monospace;")
        self.pv_label.setWordWrap(True)
        bcl.addWidget(self.pv_label)
        rl.addWidget(best_card)

        human_card = _card()
        hcl = QVBoxLayout(human_card)
        hcl.setContentsMargins(16, 12, 16, 14)
        hcl.setSpacing(4)
        self.human_caption = _caption("Human move · Maia-3")
        hcl.addWidget(self.human_caption)
        self.human_label = QLabel("—")
        self.human_label.setStyleSheet(
            "font-size:22px; font-weight:900; color:#5a768b;")
        hcl.addWidget(self.human_label)
        self.human_desc = QLabel("Enable “Human-like move” in Settings")
        self.human_desc.setStyleSheet("color:#829db1; font-size:11px;")
        self.human_desc.setWordWrap(True)
        hcl.addWidget(self.human_desc)
        rl.addWidget(human_card)

        settings_card = _card()
        scl = QVBoxLayout(settings_card)
        scl.setContentsMargins(16, 12, 16, 14)
        scl.setSpacing(8)
        scl.addWidget(_caption("Settings"))
        orow = QHBoxLayout()
        l1 = QLabel("I play")
        l1.setStyleSheet("color:#b6cadb; font-weight:600;")
        orow.addWidget(l1)
        orow.addStretch(1)
        self.combo_color = QComboBox()
        self.combo_color.addItems(["White", "Black"])
        self.combo_color.setCurrentIndex(0 if self.user_color == chess.WHITE else 1)
        self.combo_color.currentIndexChanged.connect(self.on_color_changed)
        self.combo_color.setFixedWidth(160)
        orow.addWidget(self.combo_color)
        scl.addLayout(orow)
        engrow = QHBoxLayout()
        l_eng = QLabel("Engine")
        l_eng.setStyleSheet("color:#b6cadb; font-weight:600;")
        engrow.addWidget(l_eng)
        engrow.addStretch(1)
        self.combo_engine = QComboBox()
        engine_labels = list(self.engine_specs.keys())
        self.combo_engine.addItems(engine_labels or ["No engine"])
        if self.engine_label:
            self.combo_engine.setCurrentText(self.engine_label)
        self.combo_engine.setEnabled(bool(engine_labels))
        self.combo_engine.setFixedWidth(220)
        self.combo_engine.currentTextChanged.connect(self.on_engine_changed)
        engrow.addWidget(self.combo_engine)
        scl.addLayout(engrow)
        mrow = QHBoxLayout()
        l2 = QLabel("Analysis")
        l2.setStyleSheet("color:#b6cadb; font-weight:600;")
        mrow.addWidget(l2)
        mrow.addStretch(1)
        self.combo_mode = QComboBox()
        self.combo_mode.addItems(list(ANALYSIS_MODES.keys()))
        self.combo_mode.setCurrentText(self.cfg.get("analysis_mode", "Turbo"))
        self.combo_mode.setFixedWidth(160)
        self.combo_mode.setToolTip(
            "Turbo: instant quick move, then ~0.5s refinement\n"
            "Balanced: quick then ~0.9s\n"
            "Strong: deeper ~1.5s")
        self.combo_mode.currentTextChanged.connect(self._on_mode_changed)
        mrow.addWidget(self.combo_mode)
        scl.addLayout(mrow)
        elorow = QHBoxLayout()
        l_elo = QLabel("Human Elo")
        l_elo.setStyleSheet("color:#b6cadb; font-weight:600;")
        elorow.addWidget(l_elo)
        elorow.addStretch(1)
        self.combo_elo = QComboBox()
        self.combo_elo.addItems(HUMAN_ELOS)
        saved_elo = str(self.cfg.get("human_elo", "1600"))
        self.combo_elo.setCurrentText(
            saved_elo if saved_elo in HUMAN_ELOS else "1600")
        self.combo_elo.setFixedWidth(160)
        self.combo_elo.setToolTip(
            "Target playing strength for the Maia-3 human-like model.")
        self.combo_elo.currentTextChanged.connect(self.on_human_elo_changed)
        elorow.addWidget(self.combo_elo)
        scl.addLayout(elorow)
        self.chk_human = QCheckBox("Human-like move (Maia-3)")
        self.chk_human.setChecked(bool(self.cfg.get("humanize", False)))
        self.chk_human.setToolTip(
            "Shows Maia-3's human-like move suggestion for the current "
            "position (downloads the model on first use).")
        self.chk_human.toggled.connect(self.on_human_toggled)
        scl.addWidget(self.chk_human)
        self.chk_auto = QCheckBox("Auto-analyze after each move")
        self.chk_auto.setChecked(bool(self.cfg.get("auto_analyze", True)))
        self.chk_auto.toggled.connect(lambda _: self._save_cfg())
        scl.addWidget(self.chk_auto)
        self.chk_arrows = QCheckBox("Draw arrows on the mirror")
        self.chk_arrows.setChecked(bool(self.cfg.get("show_arrows", True)))
        self.chk_arrows.toggled.connect(self.on_arrows_toggled)
        scl.addWidget(self.chk_arrows)
        rl.addWidget(settings_card)

        pos_card = _card()
        pocl = QVBoxLayout(pos_card)
        pocl.setContentsMargins(16, 12, 16, 14)
        pocl.setSpacing(8)
        pocl.addWidget(_caption("Position"))
        self.fen_edit = QLineEdit(vision.START_FEN)
        self.fen_edit.setStyleSheet(
            "font-family:'DejaVu Sans Mono',monospace; font-size:11px;")
        pocl.addWidget(self.fen_edit)
        prow = QHBoxLayout()
        prow.setSpacing(6)
        btn_load = QPushButton("Load FEN")
        btn_load.clicked.connect(self.on_load_fen)
        prow.addWidget(btn_load)
        btn_reset = QPushButton("Start")
        btn_reset.clicked.connect(self.on_reset)
        prow.addWidget(btn_reset)
        btn_analyze = QPushButton("Analyze")
        btn_analyze.setObjectName("primary")
        btn_analyze.clicked.connect(self.request_analysis)
        prow.addWidget(btn_analyze)
        pocl.addLayout(prow)
        rl.addWidget(pos_card)
        rl.addStretch(1)

    def _on_mode_changed(self, _text):
        self._save_cfg()
        if self.current_board is not None and self.last_result is not None:
            self.request_analysis()

    def on_engine_changed(self, label):
        if not label or label not in self.engine_specs:
            return
        self._save_cfg()
        if label == self.engine_label:
            return
        self.engine_label = label
        self.engine_path = self.engine_specs.get(label)
        self._restart_analyzer()

    def _restart_analyzer(self):
        old = getattr(self, "analyzer", None)
        if old is not None:
            try:
                old.resultReady.disconnect(self.on_analysis)
            except Exception:
                pass
            try:
                old.stop()
            except Exception:
                pass
            try:
                old.thread.join(timeout=2.0)
            except Exception:
                pass
        self.analysis_seq += 1
        self.analyzer = Analyzer(self.engine_path)
        self.analyzer.resultReady.connect(self.on_analysis)
        self._set_engine_pill()
        if (self.current_board is not None and self.chk_auto.isChecked()
                and self.engine_path):
            self.request_analysis()

    def _ensure_humanizer(self):
        if self.humanizer is None:
            self.humanizer = Humanizer(self)
            self.humanizer.resultReady.connect(self.on_human_result)
            self.humanizer.status.connect(self.on_human_status)
        return self.humanizer

    def _reset_human_ui(self, label, desc):
        self.human_label.setText(label)
        self.human_label.setStyleSheet(
            "font-size:20px; font-weight:800; color:#66879d;")
        self.human_desc.setText(desc)

    def on_human_status(self, text):
        if not self.chk_human.isChecked() or self.current_board is None:
            return
        if self.human_pending_fen != self.current_board.fen():
            return
        self.human_label.setText("…")
        self.human_label.setStyleSheet(
            "font-size:20px; font-weight:800; color:#66879d;")
        self.human_desc.setText(text)

    def on_human_toggled(self, checked):
        self._save_cfg()
        if not checked:
            self.human_seq += 1
            self.human_pending_fen = None
            self._reset_human_ui("—", "Enable “Human-like move” in Settings")
            return
        self._request_human()

    def on_human_elo_changed(self, _text):
        self._save_cfg()
        if self.chk_human.isChecked():
            self._request_human()

    def _request_human(self):
        if not hasattr(self, "chk_human") or not self.chk_human.isChecked():
            return
        b = self.current_board
        if b is None:
            self.human_pending_fen = None
            self._reset_human_ui("—", "Waiting for a position…")
            return
        if (b.king(chess.WHITE) is None or b.king(chess.BLACK) is None
                or not b.is_valid()):
            self.human_pending_fen = None
            self._reset_human_ui("—", "Invalid position")
            return
        terminal = game_over_summary(b)
        if terminal is not None:
            self.human_pending_fen = None
            self._reset_human_ui("—", "Game over — " + terminal["reason"])
            return
        try:
            elo = int(self.combo_elo.currentText())
        except Exception:
            elo = 1600
        self.human_seq += 1
        seq = self.human_seq
        self.human_pending_fen = b.fen()
        humanizer = self._ensure_humanizer()
        self.human_label.setText("…")
        self.human_label.setStyleSheet(
            "font-size:20px; font-weight:800; color:#66879d;")
        self.human_desc.setText(
            f"Maia-3 · {elo} Elo — loading model…"
            if humanizer.engine is None
            else f"Maia-3 · {elo} Elo — thinking…")
        humanizer.request(b.fen(), self.history_fens, elo, seq)

    def on_human_result(self, result):
        if not self.chk_human.isChecked():
            return
        if self.current_board is None:
            return
        if result.get("fen") != self.current_board.fen():
            return
        seq = result.get("seq")
        if seq is not None and seq < self.human_seq:
            return
        self.human_pending_fen = None
        if result.get("error"):
            self._reset_human_ui("—", "Maia-3 error: " + str(result["error"]))
            self.set_status("Maia-3 error: " + str(result["error"]))
            return
        moves = result.get("moves") or []
        if not moves:
            self._reset_human_ui("—", "No human move available")
            return
        best = moves[0]
        wdl = result.get("wdl") or {}
        second = ""
        if len(moves) > 1:
            second = (f" · next {moves[1]['san']} "
                      f"{moves[1]['prob'] * 100:.0f}%")
        self.human_label.setText(best["san"])
        self.human_label.setStyleSheet(
            "font-size:20px; font-weight:800; color:#a78bfa;")
        elo = result.get("elo", self.combo_elo.currentText())
        self.human_desc.setText(
            f"{best['prob'] * 100:.0f}% likely · Elo {elo} · "
            f"W {wdl.get('win', 0) * 100:.0f}% / D {wdl.get('draw', 0) * 100:.0f}%"
            f" / L {wdl.get('loss', 0) * 100:.0f}%{second}")

    def _show_terminal(self, terminal):
        self._reset_analysis_ui()
        self.turn_label.setText("Game over · " + terminal["label"])
        self.turn_card.setStyleSheet(
            "QFrame#card { background:qlineargradient(x1:0,y1:0,x2:0,y2:1, "
            "stop:0 #101d27, stop:1 #0c161f); border:1px solid #1e3040; "
            "border-radius:16px; }")
        self.best_label.setText(terminal["label"])
        self.best_label.setStyleSheet(
            "font-size:32px; font-weight:800; color:#f2f7fc;")
        self.best_desc.setText(terminal["desc"])
        self.pv_label.setText("")
        self.stage_label.setText("game over")
        self.best_caption.setText("GAME OVER")
        winner = terminal.get("winner", 0)
        if winner > 0:
            self.eval_bar.set_eval(None, 1, text=terminal["label"])
        elif winner < 0:
            self.eval_bar.set_eval(None, -1, text=terminal["label"])
        else:
            self.eval_bar.set_eval(0, None, text=terminal["label"])

    def update_turn_label(self):
        neutral = ("QFrame#card { background:qlineargradient(x1:0,y1:0,"
                   "x2:0,y2:1, stop:0 #101d27, stop:1 #0c161f); "
                   "border:1px solid #1e3040; border-radius:16px; }")
        user_s = ("QFrame#card { background:qlineargradient(x1:0,y1:0,"
                  "x2:0,y2:1, stop:0 #10281f, stop:1 #0b1b17); "
                  "border:1px solid #2a8b5d; border-radius:16px; }")
        opp_s = ("QFrame#card { background:qlineargradient(x1:0,y1:0,"
                 "x2:0,y2:1, stop:0 #251b12, stop:1 #17110c); "
                 "border:1px solid #8a5522; border-radius:16px; }")
        if self.current_board is None:
            self.turn_label.setText("Waiting for game…")
            self.turn_card.setStyleSheet(neutral)
            self.best_caption.setText("BEST MOVE")
            return
        side = "White" if self.current_board.turn == chess.WHITE else "Black"
        if self.current_board.turn == self.user_color:
            self.turn_label.setText(f"Your move · {side}")
            self.turn_card.setStyleSheet(user_s)
            self.best_caption.setText("YOUR BEST MOVE")
        else:
            self.turn_label.setText(f"Opponent's move · {side}")
            self.turn_card.setStyleSheet(opp_s)
            self.best_caption.setText("BEST REPLY FOR OPPONENT")

    def update_fen_display(self):
        if self.current_board is not None:
            self.fen_edit.setText(self.current_board.fen())

    def _reset_analysis_ui(self):
        self.last_result = None
        self.best_label.setText("—")
        self.best_label.setStyleSheet(
            "font-size:32px; font-weight:800; color:#66879d;")
        self.best_desc.setText("")
        self.pv_label.setText("")
        self.stage_label.setText("")
        self.eval_bar.set_eval(None, None)
        self.preview.set_arrows([])

    def _autostart_uxplay(self):
        if not getattr(self, "authenticated", False):
            return
        self.start_uxplay(auto=True)

    @staticmethod
    def _pid_alive(pid):
        try:
            with open(f"/proc/{pid}/stat") as f:
                state = f.read().rsplit(")", 1)[1].split()[0]
            if state == "Z":
                return False
        except FileNotFoundError:
            return False
        except Exception:
            pass
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:
            return False

    def _stop_uxplay(self):
        self.uxplay_stopping = True
        try:
            proc = self.uxplay_proc
            pids = {p for p in ScreenCapture.uxplay_pids() if self._pid_alive(p)}
            if proc is not None and proc.poll() is None and proc.pid not in pids:
                pids.add(proc.pid)
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except Exception:
                    pass
            deadline = time.time() + 1.2
            while time.time() < deadline:
                if proc is not None and proc.poll() is None:
                    try:
                        proc.wait(timeout=0.05)
                    except subprocess.TimeoutExpired:
                        pass
                else:
                    time.sleep(0.05)
                if not any(self._pid_alive(p) for p in pids):
                    break
            for pid in pids:
                if self._pid_alive(pid):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except Exception:
                        pass
            if proc is not None:
                try:
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            deadline = time.time() + 0.4
            while time.time() < deadline and any(self._pid_alive(p) for p in pids):
                time.sleep(0.03)
        finally:
            self.uxplay_stopping = False
            self.uxplay_proc = None
            self.capture.rect = None
            self.capture.win_id = None
            self.capture.last_lookup = 0.0
            self.capture.kind = "none"

    def _reset_uxplay_log_state(self):
        self.uxplay_log_pos = 0
        self.uxplay_log_buf = ""
        self.uxplay_stream_started = 0.0
        self.uxplay_restart_at = 0.0

    def start_uxplay(self, auto=False, reason="start"):
        if not getattr(self, "authenticated", False):
            set_pill(self.mirror_pill, "Mirror: locked", "err")
            self.set_status("Sign in required before starting AirPlay.")
            return
        self._stop_uxplay()
        exe = find_uxplay_command()
        if not exe:
            QMessageBox.warning(self, "Apex", "UxPlay is not installed.")
            set_pill(self.mirror_pill, "Mirror: no uxplay", "err")
            return
        try:
            cmd = []
            stdbuf = shutil.which("stdbuf")
            if stdbuf:
                cmd.extend([stdbuf, "-oL", "-eL"])
            cmd.extend([
                exe, "-n", "Apex", "-nh", "-nohold", "-reset", "6",
                "-vs", "ximagesink", "-as", "0", "-nc"])
            with open(UXPLAY_LOG, "wb") as logf:
                self.uxplay_proc = subprocess.Popen(
                    cmd, stdin=subprocess.DEVNULL, stdout=logf,
                    stderr=subprocess.STDOUT, start_new_session=True)
        except Exception as e:
            QMessageBox.warning(self, "Apex", str(e))
            set_pill(self.mirror_pill, "Mirror: uxplay failed", "err")
            self.set_status("Could not start AirPlay: " + str(e))
            return
        self._reset_uxplay_log_state()
        if reason != "auto_retry":
            self.uxplay_fail_times = []
        set_pill(self.mirror_pill, "Mirror: waiting", "warn")
        if reason == "auto_retry":
            self.set_status(
                "AirPlay restarted after the connection dropped — try "
                "Screen Mirroring again.")
        else:
            self.set_status(
                "AirPlay started — on the iPhone open Control Center → "
                "Screen Mirroring → “Apex”.")
        dlog("uxplay started", exe, "pid", self.uxplay_proc.pid,
             "reason", reason, "auto", auto)

    def _schedule_uxplay_retry(self, delay=0.7):
        if self.uxplay_restart_at:
            return
        now = time.time()
        self.uxplay_fail_times = [
            t for t in self.uxplay_fail_times if now - t < 30.0]
        if len(self.uxplay_fail_times) >= 3:
            self.uxplay_restart_at = 0.0
            set_pill(self.mirror_pill, "Mirror: reconnect failed", "err")
            self.set_status(
                "Phone connects but mirroring keeps dropping — unlock the "
                "iPhone, check Wi-Fi, then click Start AirPlay.")
            return
        self.uxplay_fail_times.append(now)
        self.uxplay_restart_at = now + delay
        set_pill(self.mirror_pill, "Mirror: restarting", "warn")
        self.set_status("Mirror connection dropped — restarting AirPlay…")
        dlog("uxplay restart scheduled in", delay)

    def _handle_uxplay_line(self, line):
        if not line:
            return
        if "Begin streaming to GStreamer video pipeline" in line:
            self.uxplay_stream_started = time.time()
            self.uxplay_restart_at = 0.0
            dlog("uxplay stream begin")
            return
        if ("Connection closed on socket" in line
                or "raop_rtp_mirror->running is no longer true" in line
                or "GStreamer error (video)" in line
                or "initializing socket failed" in line):
            if self.uxplay_stream_started:
                elapsed = time.time() - self.uxplay_stream_started
                if elapsed < 8.0:
                    dlog("uxplay stream dropped after", round(elapsed, 2))
                    self._schedule_uxplay_retry()
                self.uxplay_stream_started = 0.0

    def _poll_uxplay_log(self):
        try:
            with open(UXPLAY_LOG, "rb") as f:
                f.seek(self.uxplay_log_pos)
                chunk = f.read(65536)
                self.uxplay_log_pos = f.tell()
        except Exception:
            return
        if not chunk:
            return
        text = self.uxplay_log_buf + chunk.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        if lines and not lines[-1].endswith(("\n", "\r")):
            self.uxplay_log_buf = lines.pop()
        else:
            self.uxplay_log_buf = ""
        for line in lines:
            self._handle_uxplay_line(line.strip())

    def _check_uxplay_health(self):
        self._poll_uxplay_log()
        proc = self.uxplay_proc
        if proc is not None and proc.poll() is not None and not self.uxplay_stopping:
            code = proc.returncode
            self.uxplay_proc = None
            self.uxplay_stream_started = 0.0
            dlog("uxplay exited unexpectedly", code)
            self._schedule_uxplay_retry(delay=0.5)
        if self.uxplay_restart_at and time.time() >= self.uxplay_restart_at:
            self.uxplay_restart_at = 0.0
            self.start_uxplay(auto=True, reason="auto_retry")

    def on_rect_selected(self, rect):
        if self.last_frame is not None:
            refined, _ = vision.refine_rect(self.last_frame, rect)
            if refined:
                rect = refined
        self.set_board_rect(rect)
        if self.last_frame is not None and not self.calibrated:
            self._try_auto_calibrate(self.last_frame, silent=False)

    def set_board_rect(self, rect, frame_shape=None):
        self.board_rect = tuple(int(v) for v in rect)
        self.rec.rect = self.board_rect
        if frame_shape is not None:
            self.calib_size = tuple(frame_shape)
        elif self.last_frame is not None:
            self.calib_size = self.last_frame.shape[:2]
        self.preview.set_board_rect(self.board_rect, self.flipped)
        self.prev_sig = None
        self.applied_sig = None
        self.stable_count = 0
        self._save_cfg()

    def on_autodetect(self):
        if self.last_frame is None:
            self.set_status("No mirror video yet — connect the iPhone mirror first.")
            return
        rect = vision.auto_detect_board(self.last_frame)
        if rect is None:
            self.set_status("Could not find a chessboard in the mirror — keep the board fully visible.")
            return
        self.set_board_rect(rect)
        self._set_board_pill("Board: detected", "ok" if self.calibrated else "warn")
        self.set_status(f"Board auto-detected: {rect}")
        if not self.calibrated:
            self._try_auto_calibrate(self.last_frame, silent=False)

    def _try_auto_calibrate(self, frame, silent=True):
        if self.board_rect is None:
            return False
        rect = self.board_rect
        try:
            refined, _ = vision.refine_rect(frame, rect)
            if refined:
                rect = refined
            flipped = vision.Recognizer.detect_flipped(frame, rect)
            self.rec.calibrate(frame, rect, flipped=flipped)
        except Exception as e:
            if getattr(self, "_last_calib_err", None) != str(e):
                self._last_calib_err = str(e)
                dlog("auto-calibrate rejected:", e)
            if not silent:
                self._set_board_pill("Board: calibration failed", "warn")
                self.set_status(
                    "Calibration failed (" + str(e) + "). Put the game on the "
                    "starting position — Apex will calibrate itself automatically.")
            else:
                self._set_board_pill("Board: show start position", "warn")
                self.set_status(
                    "Board found — show the starting position and Apex will "
                    "auto-calibrate instantly.")
            return False

        self.flipped = flipped
        self.user_color = chess.BLACK if flipped else chess.WHITE
        self.combo_color.blockSignals(True)
        self.combo_color.setCurrentIndex(1 if flipped else 0)
        self.combo_color.blockSignals(False)
        self.rec.rect = rect
        self.rec.flipped = flipped
        self.calibrated = True
        self.board_rect = rect
        self.calib_size = frame.shape[:2]
        self.preview.set_board_rect(rect, flipped)
        self.rec.save(TEMPLATES_PATH)
        self._save_cfg()

        self.current_board = chess.Board(vision.START_FEN)
        self.history_fens = []
        self.prev_sig = None
        self.applied_sig = None
        self.stable_count = 0
        self._reset_analysis_ui()
        self.update_fen_display()
        self.update_turn_label()
        self._set_board_pill("Board: calibrated", "ok")
        self.set_status(
            "Auto-calibrated from the starting position — coaching is live.")
        dlog("auto-calibrated rect", rect, "flipped", flipped)
        if self.chk_auto.isChecked():
            self.request_analysis()
        self._request_human()
        return True

    def on_calibrate(self):
        if self.last_frame is None:
            self.set_status("No mirror video yet — connect the iPhone mirror first.")
            return
        if self.board_rect is None:
            rect = vision.auto_detect_board(self.last_frame)
            if rect is None:
                self.set_status("Show the chessboard in the mirror first.")
                return
            self.set_board_rect(rect)
        if self._try_auto_calibrate(self.last_frame, silent=False):
            self.set_status(
                "Calibrated! Orientation: black at bottom."
                if self.flipped else
                "Calibrated! Orientation: white at bottom.")

    def on_color_changed(self):
        self.user_color = (chess.WHITE if self.combo_color.currentIndex() == 0
                           else chess.BLACK)
        self.flipped = self.user_color == chess.BLACK
        self.rec.flipped = self.flipped
        self.preview.set_board_rect(self.board_rect, self.flipped)
        self.applied_sig = None
        self.prev_sig = None
        if self.calibrated:
            self.set_status(
                "Color set to {} — use Auto-detect / Calibrate if the board "
                "orientation changed.".format(
                    "White" if self.user_color == chess.WHITE else "Black"))
        self._save_cfg()
        self.update_turn_label()

    def on_load_fen(self):
        text = self.fen_edit.text().strip()
        try:
            board = chess.Board(text)
        except Exception as e:
            self.set_status("Bad FEN: " + str(e))
            return
        if not board.is_valid():
            self.set_status("Invalid position (check kings etc.)")
            return
        self.current_board = board
        self.history_fens = []
        self._reset_analysis_ui()
        self.update_turn_label()
        self.set_status("Position loaded from FEN")
        if self.chk_auto.isChecked():
            self.request_analysis()
        self._request_human()

    def on_reset(self):
        self.current_board = chess.Board(vision.START_FEN)
        self.history_fens = []
        self._reset_analysis_ui()
        self.update_fen_display()
        self.update_turn_label()
        if self.calibrated:
            self.set_status("Reset to starting position")
        if self.chk_auto.isChecked():
            self.request_analysis()
        self._request_human()

    def on_arrows_toggled(self, checked):
        if not checked:
            self.preview.set_arrows([])
        elif self.last_result is not None:
            self.apply_arrows(self.last_result)
        self._save_cfg()

    def request_analysis(self):
        if self.current_board is None:
            self.set_status("No position yet — connect the mirror or load a FEN.")
            return
        b = self.current_board
        if (b.king(chess.WHITE) is None or b.king(chess.BLACK) is None
                or not b.is_valid()):
            self.analysis_seq += 1
            self._reset_analysis_ui()
            self.set_status(
                "Position looks invalid (missing king?) — recognition issue.")
            return
        terminal = game_over_summary(b)
        if terminal is not None:
            self.analysis_seq += 1
            self._show_terminal(terminal)
            return
        if not self.engine_path:
            self.set_status("Stockfish is not installed.")
            return
        self.update_turn_label()
        self.analysis_seq += 1
        seq = self.analysis_seq
        fast, deep = ANALYSIS_MODES.get(
            self.combo_mode.currentText(), ANALYSIS_MODES["Turbo"])
        self.analyzer.request(b.fen(), seq, multipv=1, fast_t=fast, deep_t=deep)
        self.stage_label.setText("analyzing…")
        self.best_label.setText("…")
        self.best_label.setStyleSheet(
            "font-size:32px; font-weight:800; color:#66879d;")
        self.best_desc.setText("")
        self.pv_label.setText("")
        self.preview.set_arrows([])

    def _board_sig(self, frame):
        if not self.board_rect:
            return None
        fh, fw = frame.shape[:2]
        x, y, w, h = self.board_rect
        x = max(0, min(int(x), fw - 2))
        y = max(0, min(int(y), fh - 2))
        w = max(2, min(int(w), fw - x))
        h = max(2, min(int(h), fh - y))
        roi = frame[y:y + h, x:x + w]
        g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32)

    def _set_interval(self, ms):
        if self.timer.interval() != ms:
            self.timer.setInterval(ms)

    def on_tick(self):
        try:
            frame, kind = self.capture.grab()
        except Exception as e:
            self.set_status("Capture error: " + str(e))
            return

        if frame is None or kind != "uxplay":
            self._set_interval(IDLE_MS)
            waiting = bool(ScreenCapture.uxplay_pids())
            state = "waiting" if waiting else "off"
            was_active = self.mirror_was_active
            self.mirror_was_active = False
            self.last_frame = None
            if was_active or state != self.mirror_ui_state:
                self.prev_sig = None
                self.applied_sig = None
                self.stable_count = 0
                self.preview.set_frame(None)
                self.preview.set_arrows([])
                self.preview.set_board_rect(None)
                if waiting:
                    set_pill(self.mirror_pill, "Mirror: waiting", "warn")
                    self.preview.set_chip("waiting", "WAITING FOR IPHONE")
                    self.preview.set_placeholder(
                        "Waiting for iPhone mirror",
                        "Control Center → Screen Mirroring → Apex")
                    self.set_status(
                        "AirPlay ready — open Control Center → "
                        "Screen Mirroring → Apex.")
                else:
                    set_pill(self.mirror_pill, "Mirror: off", "off")
                    self.preview.set_chip("none", "NO SIGNAL")
                    self.preview.set_placeholder(
                        "AirPlay not running",
                        "Click Start AirPlay, then mirror from the iPhone")
                    self.set_status("AirPlay is off — click Start AirPlay.")
            self.mirror_ui_state = state
            self._check_uxplay_health()
            return

        self.last_frame = frame
        if not self.mirror_was_active:
            self.mirror_was_active = True
            self.mirror_ui_state = "live"
            self._set_interval(LOOP_MS)
            self.prev_sig = None
            self.applied_sig = None
            self.stable_count = 0
            set_pill(self.mirror_pill, "Mirror: live", "ok")
            self.preview.set_chip("live", "● LIVE")
            self.preview.set_board_rect(self.board_rect, self.flipped)
            self.set_status("Mirror live — Apex is reading the phone screen.")
            dlog("live frame", frame.shape, "rect", self.board_rect,
                 "calibrated", self.calibrated)
        self._check_uxplay_health()
        self.preview.set_frame(frame)

        fh, fw = frame.shape[:2]
        if fw > fh:
            self._set_board_pill("Board: rotate to portrait", "warn")
            self.preview.set_board_rect(None)
            self.set_status(
                "Mirror is landscape — keep the iPhone in portrait so the "
                "board can be read.")
            return

        now = time.time()
        size_mismatch = (self.calib_size is not None
                         and (fh, fw) != tuple(self.calib_size))
        if self.board_rect is None or size_mismatch:
            if size_mismatch:
                self._set_board_pill("Board: scanning", "warn")
                self.preview.set_board_rect(None)
                self.set_status("Mirror size changed — locating the board…")
            elif not self.calibrated:
                self._set_board_pill("Board: scanning", "warn")
                self.preview.set_board_rect(None)
            if now - self.last_board_detect >= 0.3:
                self.last_board_detect = now
                rect = vision.auto_detect_board(frame)
                if rect is not None:
                    self.set_board_rect(rect, (fh, fw))
                    self.preview.set_arrows([])
                    self._set_board_pill(
                        "Board: calibrated" if self.calibrated else "Board: detected",
                        "ok" if self.calibrated else "warn")
                    self.set_status(f"Board auto-detected: {rect}")
                    dlog("board auto-detected", rect, "shape", (fh, fw))
                else:
                    dlog("board detect failed shape", (fh, fw))
            if self.board_rect is None or (
                    self.calib_size is not None
                    and (fh, fw) != tuple(self.calib_size)):
                return

        if not self.calibrated:
            if now - self.last_auto_calib >= 0.6:
                self.last_auto_calib = now
                self._try_auto_calibrate(frame, silent=True)
            if not self.calibrated:
                return

        sig = self._board_sig(frame)
        if sig is None:
            return
        if self.prev_sig is not None:
            if _sig_diff(sig, self.prev_sig) <= SIG_THRESHOLD:
                self.stable_count += 1
            else:
                self.stable_count = 0
        else:
            self.stable_count = 0
        self.prev_sig = sig
        changed = (self.applied_sig is None
                   or _sig_diff(sig, self.applied_sig) > SIG_THRESHOLD)
        if self.stable_count >= 1 and changed:
            self.applied_sig = sig
            self._recognize_and_track(frame)

    def _recognize_and_track(self, frame):
        try:
            rows, conf, _ = self.rec.recognize(frame, self.board_rect, self.flipped)
        except Exception as e:
            self.set_status("Recognition error: " + str(e))
            return
        self.handle_new_grid(rows, conf)

    def handle_new_grid(self, rows, conf):
        prev = self.current_board
        board, kind, moves = tracking.track(prev, rows, conf)
        if kind == "same":
            if self.last_result is None and self.chk_auto.isChecked():
                self.request_analysis()
            return
        self.current_board = board
        if kind == "move" and moves and prev is not None:
            hist = list(self.history_fens)
            hist.append(prev.fen())
            tmp = prev.copy()
            for m in moves[:-1]:
                try:
                    tmp.push(m)
                except Exception:
                    break
                hist.append(tmp.fen())
            self.history_fens = hist[-64:]
        else:
            self.history_fens = []
        self.update_fen_display()
        self.update_turn_label()
        self._reset_analysis_ui()
        if kind == "move" and moves:
            tmp = prev.copy() if prev is not None else chess.Board()
            sans = []
            for m in moves:
                try:
                    sans.append(tmp.san(m))
                    tmp.push(m)
                except Exception:
                    sans.append(m.uci())
            self.set_status("Recognized move: " + " ".join(sans))
            self._set_board_pill("Board: tracking", "ok")
            dlog("tracked move", " ".join(sans))
        elif kind == "guess":
            self.set_status("No legal move matched — corrected from recognition.")
            self._set_board_pill("Board: tracking", "warn")
            dlog("track guess", board.fen())
        else:
            self.set_status("Position loaded from mirror.")
            self._set_board_pill("Board: tracking", "ok")
        if self.chk_auto.isChecked():
            self.request_analysis()
        self._request_human()

    def on_analysis(self, result):
        if self.current_board is None or result.get("fen") != self.current_board.fen():
            return
        seq = result.get("seq")
        if seq is not None and seq < self.analysis_seq:
            return
        if result.get("error"):
            self.best_label.setText("—")
            self.best_desc.setText("")
            self.pv_label.setText("")
            self.stage_label.setText("")
            self.preview.set_arrows([])
            self.set_status("Engine error: " + str(result["error"]))
            return
        if result.get("terminal"):
            self._show_terminal(result["terminal"])
            return
        moves = result.get("moves") or []
        if not moves:
            return
        self.last_result = result
        best = moves[0]
        is_user = (result["turn"] == self.user_color)
        accent = "#4ade80" if is_user else "#fb923c"
        self.best_label.setText(best["san"])
        self.best_label.setStyleSheet(
            f"font-size:32px; font-weight:800; color:{accent};")
        self.best_desc.setText(f"{best['eval_str']} · {best['desc']}")
        self.pv_label.setText("Line: " + best.get("pv", ""))
        self.eval_bar.set_eval(result.get("white_cp"), result.get("white_mate"))
        stage = result.get("stage")
        depth = result.get("depth") or 0
        self.stage_label.setText(
            f"{'quick' if stage == 'fast' else 'refined'} · depth {depth}")
        dlog("analysis", stage, "best", best["san"], best["eval_str"], "depth", depth)
        self.apply_arrows(result)

    def apply_arrows(self, result):
        if not self.chk_arrows.isChecked() or self.current_board is None:
            self.preview.set_arrows([])
            return
        moves = result.get("moves") or []
        if not moves:
            self.preview.set_arrows([])
            return
        m = moves[0]
        is_user = (result.get("turn") == self.user_color)
        color = "#34d399" if is_user else "#fb923c"
        label = m["san"] if is_user else "opp " + m["san"]
        self.preview.set_arrows([{
            "from_sq": m["from"],
            "to_sq": m["to"],
            "color": color,
            "label": label,
            "scale": 1.0,
        }])

    def closeEvent(self, event):
        self.timer.stop()
        try:
            self.analyzer.stop()
            self.analyzer.thread.join(timeout=1.5)
        except Exception:
            pass
        if self.humanizer is not None:
            try:
                self.humanizer.stop()
                self.humanizer.thread.join(timeout=1.5)
            except Exception:
                pass
        try:
            self._stop_uxplay()
        except Exception:
            pass
        self._save_cfg()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName("apex")
    if os.path.exists(ICON_PATH):
        app.setWindowIcon(QIcon(ICON_PATH))
    app.setStyleSheet(STYLE)
    stop_existing_uxplay()
    flow = AppFlow(app)
    flow.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
