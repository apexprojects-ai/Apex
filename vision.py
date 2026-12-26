"""Screen-reading chess board detection and piece recognition.

Self-calibrating: at the starting position or from a supplied FEN board,
the app slices the board into 64 squares, builds templates for all visible
piece types, and later classifies each square against those templates. This
adapts to whatever board/piece theme the phone app uses.
"""

import json

import cv2
import numpy as np

CELL = 48  # feature image size
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
PIECE_LABELS = ["P", "N", "B", "R", "Q", "K", "p", "n", "b", "r", "q", "k"]


# --------------------------------------------------------------------------
# board geometry helpers
# --------------------------------------------------------------------------

def _canonical_start_rows():
    return [
        list("rnbqkbnr"),
        list("pppppppp"),
        list("........"),
        list("........"),
        list("........"),
        list("........"),
        list("PPPPPPPP"),
        list("RNBQKBNR"),
    ]


def start_vis(flipped=False):
    """Expected start position as visual 8x8 rows (row 0 = top of screen)."""
    rows = _canonical_start_rows()
    if flipped:
        rows = [list(reversed(r)) for r in reversed(rows)]
    return rows


def vis_to_canonical(vis, flipped):
    """Convert visual grid (row0=top) to canonical rows (rank8..rank1, a..h)."""
    if not flipped:
        return [list(r) for r in vis]
    return [list(reversed(r)) for r in reversed(vis)]


def canonical_to_vis(rows, flipped):
    """Inverse of vis_to_canonical."""
    if not flipped:
        return [list(r) for r in rows]
    return [list(reversed(r)) for r in reversed(rows)]


def square_to_vis_xy(square, flipped):
    """Map a python-chess square name ('e4') to visual (col,row) indices."""
    file = ord(square[0]) - ord("a")
    rank = int(square[1]) - 1
    if not flipped:
        col = file
        row = 7 - rank
    else:
        col = 7 - file
        row = rank
    return col, row


def compress_row(row):
    out = []
    empty = 0
    for ch in row:
        if ch == ".":
            empty += 1
        else:
            if empty:
                out.append(str(empty))
                empty = 0
            out.append(ch)
    if empty:
        out.append(str(empty))
    return "".join(out)


def rows_to_fen_board(rows):
    return "/".join(compress_row(r) for r in rows)


def board_rows_from_fen(fen):
    """Parse the board placement field of a FEN into canonical rows."""
    rows = []
    for rank in fen.strip().split()[0].split("/"):
        row = []
        for ch in rank:
            if ch.isdigit():
                row.extend(["."] * int(ch))
            else:
                row.append(ch)
        if len(row) != 8:
            raise ValueError("Invalid FEN board placement")
        rows.append(row)
    if len(rows) != 8:
        raise ValueError("Invalid FEN board placement")
    return rows


# --------------------------------------------------------------------------
# board detection
# --------------------------------------------------------------------------

def _rect_clamp(rect, w, h):
    x, y, rw, rh = rect
    x = max(0, min(int(x), w - 2))
    y = max(0, min(int(y), h - 2))
    rw = max(2, min(int(rw), w - x))
    rh = max(2, min(int(rh), h - y))
    return x, y, rw, rh


def _cell_bg_lab(lab, x0, y0, cw, ch):
    """Median LAB colour of the inner-corner patches of one cell."""
    lh, lw = lab.shape[:2]
    cw = int(round(cw))
    ch = int(round(ch))
    inset_x = max(1, int(round(cw * 0.10)))
    inset_y = max(1, int(round(ch * 0.10)))
    pw = max(2, int(round(cw * 0.14)))
    ph = max(2, int(round(ch * 0.14)))
    patches = []
    for px in (x0 + inset_x, x0 + cw - inset_x - pw):
        for py in (y0 + inset_y, y0 + ch - inset_y - ph):
            px = int(max(0, min(px, lw - pw)))
            py = int(max(0, min(py, lh - ph)))
            patches.append(lab[py:py + ph, px:px + pw].reshape(-1, 3))
    vals = np.concatenate(patches, axis=0)
    return np.median(vals, axis=0)


def checkerboard_score(img, rect, lab=None):
    """Higher = more likely a correctly aligned 8x8 alternating board."""
    h, w = img.shape[:2]
    x, y, rw, rh = _rect_clamp(rect, w, h)
    if rw < 40 or rh < 40:
        return -1.0
    if lab is None:
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    cw = rw / 8.0
    ch = rh / 8.0
    bgs = np.zeros((64, 3), dtype=np.float32)
    k = 0
    for r in range(8):
        cy = int(y + r * ch)
        for c in range(8):
            bgs[k] = _cell_bg_lab(lab, int(x + c * cw), cy, cw, ch)
            k += 1
    par = np.array([(r + c) % 2 for r in range(8) for c in range(8)])
    m0 = bgs[par == 0].mean(axis=0)
    m1 = bgs[par == 1].mean(axis=0)
    sep = float(np.linalg.norm(m0 - m1))
    d0 = np.linalg.norm(bgs[par == 0] - m0, axis=1).mean()
    d1 = np.linalg.norm(bgs[par == 1] - m1, axis=1).mean()
    noise = float((d0 + d1) / 2.0)
    return sep / (1.0 + noise)


def _fit_grid_axis(profile, approx_start, approx_len, search):
    """Fit origin & spacing of 8 equal cells to edge-energy profile."""
    n = len(profile)
    cell = approx_len / 8.0
    weights = np.array([0.5, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.5])
    ks = np.arange(9)

    def score(origin, sp):
        pos = np.round(origin + ks * sp).astype(int)
        if pos[0] < 1 or pos[-1] >= n - 1:
            return -1e18
        vals = np.array([profile[p - 1:p + 2].max() for p in pos])
        return float((vals * weights).sum())

    best = (-1e18, approx_start, cell)
    for origin in np.arange(approx_start - search, approx_start + search + 0.01, 2.0):
        for sp in np.arange(cell - 3.0, cell + 3.01, 0.5):
            s = score(origin, sp)
            if s > best[0]:
                best = (s, origin, sp)
    _, o, sp = best
    for origin in np.arange(o - 2.0, o + 2.01, 0.5):
        for spp in np.arange(sp - 0.5, sp + 0.51, 0.1):
            s = score(origin, spp)
            if s > best[0]:
                best = (s, origin, spp)
    return best[1], best[2], best[0]


def refine_rect(img, rect, lab=None):
    """Snap board rectangle to the periodic square grid using edge profiles."""
    h, w = img.shape[:2]
    x, y, rw, rh = _rect_clamp(rect, w, h)
    if lab is None:
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))

    yb0 = int(max(0, y + rh * 0.06))
    yb1 = int(min(h, y + rh * 0.94))
    prof_x = gx[yb0:yb1, :].sum(axis=0)
    ox, sx, _ = _fit_grid_axis(prof_x, x, rw, max(12, int(rw // 18)))

    xb0 = int(max(0, ox + rw * 0.06))
    xb1 = int(min(w, ox + 8 * sx - rw * 0.06))
    if xb1 <= xb0:
        xb0, xb1 = max(0, int(ox)), min(w, int(ox + 8 * sx))
    prof_y = gy[:, xb0:xb1].sum(axis=1)
    oy, sy, _ = _fit_grid_axis(prof_y, y, rh, max(12, int(rh // 18)))

    new_rect = _rect_clamp(
        (int(round(ox)), int(round(oy)),
         int(round(8 * sx)), int(round(8 * sy))), w, h)
    return new_rect, checkerboard_score(img, new_rect, lab)


def auto_detect_board(img):
    """Best-effort automatic board rectangle detection. Returns rect or None."""
    h, w = img.shape[:2]
    scale = min(1.0, 900.0 / max(h, w))
    small = cv2.resize(img, None, fx=scale, fy=scale) if scale < 1.0 else img
    sh, sw = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    edges0 = cv2.Canny(gray, 40, 120)
    best = None
    for kd, kc in ((3, 5), (5, 9)):
        edges = cv2.dilate(edges0, np.ones((kd, kd), np.uint8), iterations=2)
        edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE,
                                 np.ones((kc, kc), np.uint8))
        contours, _ = cv2.findContours(
            edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, cw, ch = cv2.boundingRect(c)
            if cw < sw * 0.22 or ch < sh * 0.22:
                continue
            ar = cw / float(ch)
            if not (0.70 <= ar <= 1.45):
                continue
            rect = _rect_clamp(
                (int(x / scale), int(y / scale),
                 int(cw / scale), int(ch / scale)), w, h)
            if checkerboard_score(img, rect, lab) < 2.0:
                continue
            refined, sc = refine_rect(img, rect, lab)
            if sc < 5.0:
                continue
            area = (cw * ch) / float(sw * sh)
            rank = sc * (0.4 + min(area, 1.0))
            if best is None or rank > best[0]:
                best = (rank, refined, sc)
    if best is None:
        return None
    return best[1]


# --------------------------------------------------------------------------
# square features
# --------------------------------------------------------------------------

def extract_cells(img, rect, margin=0.10):
    """Return 64 BGR crops (visual row-major order)."""
    h, w = img.shape[:2]
    x, y, rw, rh = _rect_clamp(rect, w, h)
    cw = rw / 8.0
    ch = rh / 8.0
    cells = []
    for r in range(8):
        for c in range(8):
            cx0 = x + c * cw
            cy0 = y + r * ch
            mx = cw * margin
            my = ch * margin
            x0 = int(round(cx0 + mx))
            y0 = int(round(cy0 + my))
            x1 = int(round(cx0 + cw - mx))
            y1 = int(round(cy0 + ch - my))
            x0 = max(0, min(x0, w - 2))
            y0 = max(0, min(y0, h - 2))
            x1 = max(x0 + 2, min(x1, w))
            y1 = max(y0 + 2, min(y1, h))
            cells.append(img[y0:y1, x0:x1].copy())
    return cells


def _highpass(crop):
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, (CELL, CELL), interpolation=cv2.INTER_AREA)
    gf = g.astype(np.float32)
    blur = cv2.GaussianBlur(gf, (0, 0), 4.0)
    return gf - blur


def crop_feature(crop):
    """Normalized high-pass feature vector + its energy."""
    hp = _highpass(crop)
    v = hp.ravel()
    energy = float(np.mean(np.abs(hp)))
    norm = float(np.linalg.norm(v))
    if norm < 1e-4:
        return np.zeros_like(v), energy
    return v / norm, energy


def _corner_bg_bgr(crop):
    h, w = crop.shape[:2]
    ix = max(1, int(round(w * 0.08)))
    iy = max(1, int(round(h * 0.08)))
    pw = max(2, int(round(w * 0.15)))
    ph = max(2, int(round(h * 0.15)))
    patches = []
    for px in (ix, w - ix - pw):
        for py in (iy, h - iy - ph):
            px = max(0, min(px, w - pw))
            py = max(0, min(py, h - ph))
            patches.append(crop[py:py + ph, px:px + pw].reshape(-1, 3))
    vals = np.concatenate(patches, axis=0).astype(np.float32)
    return np.median(vals, axis=0)


def bg_deviation(crop):
    """Mean colour distance of the inner region from the local background."""
    h, w = crop.shape[:2]
    bg = _corner_bg_bgr(crop)
    x0, x1 = int(w * 0.22), int(w * 0.78)
    y0, y1 = int(h * 0.22), int(h * 0.78)
    inner = crop[y0:y1, x0:x1].astype(np.float32)
    if inner.size == 0:
        return 0.0
    diff = np.linalg.norm(inner - bg.reshape(1, 1, 3), axis=2)
    return float(diff.mean())


# --------------------------------------------------------------------------
# recognizer
# --------------------------------------------------------------------------

class Recognizer:
    def __init__(self):
        self.templates = {}   # label -> ndarray (n, D)
        self.occ_dev = 10.0
        self.occ_hp = 1.5
        self.min_sim = 0.5
        self.rect = None
        self.flipped = False
        self._stack = None
        self._starts = None
        self._labels = []

    def _rebuild_stack(self):
        if not self.templates:
            self._stack = None
            self._starts = None
            self._labels = []
            return
        mats, starts, labels = [], [], []
        off = 0
        for lbl in PIECE_LABELS:
            t = self.templates.get(lbl)
            if t is None or len(t) == 0:
                continue
            t = np.asarray(t, dtype=np.float32)
            if t.ndim == 1:
                t = t.reshape(1, -1)
            mats.append(t)
            starts.append(off)
            labels.append(lbl)
            off += t.shape[0]
        self._stack = np.ascontiguousarray(np.concatenate(mats, axis=0))
        self._starts = np.asarray(starts, dtype=np.int64)
        self._labels = labels

    # ---- calibration ----
    def calibrate(self, img, rect, flipped=False, board_rows=None):
        h, w = img.shape[:2]
        rect = _rect_clamp(rect, w, h)
        if not (0.72 <= (rect[2] / float(rect[3])) <= 1.38):
            raise RuntimeError("Board region should be roughly square")
        if checkerboard_score(img, rect) < 3.0:
            raise RuntimeError("That region doesn't look like a chessboard")
        cells = extract_cells(img, rect)
        expected = (start_vis(flipped) if board_rows is None
                    else canonical_to_vis(board_rows, flipped))
        feats = {lbl: [] for lbl in PIECE_LABELS}
        occ_devs, occ_hps = [], []
        empty_devs, empty_hps = [], []
        for i, crop in enumerate(cells):
            r, c = divmod(i, 8)
            lbl = expected[r][c]
            feat, hp = crop_feature(crop)
            dev = bg_deviation(crop)
            if lbl == ".":
                empty_devs.append(dev)
                empty_hps.append(hp)
                continue
            feats[lbl].append(feat)
            occ_devs.append(dev)
            occ_hps.append(hp)
        if not occ_devs or not empty_devs:
            raise RuntimeError(
                "Start position not found on the board" if board_rows is None
                else "Loaded position not found on the board")
        templates = {
            lbl: np.asarray(v, dtype=np.float32)
            for lbl, v in feats.items() if v
        }

        empty_dev_max = float(np.max(empty_devs))
        occ_dev_min = float(np.min(occ_devs))
        empty_hp_max = float(np.max(empty_hps))
        occ_hp_min = float(np.min(occ_hps))

        if (occ_dev_min < empty_dev_max * 2.0 + 1.0
                or occ_hp_min < empty_hp_max * 1.5 + 0.3):
            raise RuntimeError(
                "Board does not show the starting position" if board_rows is None
                else "Board does not match the loaded FEN")

        stack = np.ascontiguousarray(np.concatenate(
            [templates[lbl] for lbl in PIECE_LABELS if lbl in templates]))
        starts = []
        labels = []
        off = 0
        for lbl in PIECE_LABELS:
            t = templates.get(lbl)
            if t is None:
                continue
            starts.append(off)
            labels.append(lbl)
            off += t.shape[0]
        starts_a = np.asarray(starts, dtype=np.int64)
        mism = 0
        for i, crop in enumerate(cells):
            r, c = divmod(i, 8)
            lbl = expected[r][c]
            if lbl == ".":
                continue
            feat, _ = crop_feature(crop)
            sims = stack @ feat
            by_label = np.maximum.reduceat(sims, starts_a)
            if labels[int(np.argmax(by_label))] != lbl:
                mism += 1
        if mism > 3:
            raise RuntimeError(
                "Board does not show the starting position" if board_rows is None
                else "Board does not match the loaded FEN")

        for lbl in PIECE_LABELS:
            if lbl not in templates and lbl in self.templates:
                old = np.asarray(self.templates[lbl], dtype=np.float32)
                if old.size:
                    if old.ndim == 1:
                        old = old.reshape(1, -1)
                    templates[lbl] = old

        def _threshold(empty, occ, floor):
            emax = float(np.max(empty))
            omin = float(np.min(occ))
            mid = (emax + omin) / 2.0
            return max(emax * 1.6, mid * 0.75, floor)

        self.templates = templates
        self.occ_dev = _threshold(empty_devs, occ_devs, 3.0)
        self.occ_hp = _threshold(empty_hps, occ_hps, 0.5)
        self.rect = tuple(int(v) for v in rect)
        self.flipped = bool(flipped)
        self._rebuild_stack()
        return {
            "empty_dev_max": empty_dev_max,
            "occ_dev_min": occ_dev_min,
            "empty_hp_max": empty_hp_max,
            "occ_hp_min": occ_hp_min,
            "occ_dev": self.occ_dev,
            "occ_hp": self.occ_hp,
        }

    @staticmethod
    def detect_flipped(img, rect):
        """Return True if black pieces appear at the bottom (black view)."""
        cells = extract_cells(img, rect)
        def mean_rows(rows):
            vals = []
            for r in rows:
                for c in range(8):
                    crop = cells[r * 8 + c]
                    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
                    vals.append(g.mean())
            return float(np.mean(vals))
        top = mean_rows(range(0, 2))
        bottom = mean_rows(range(6, 8))
        # white pieces are brighter, so if bottom is brighter -> white at bottom
        return bottom < top

    # ---- recognition ----
    def recognize(self, img, rect=None, flipped=None):
        rect = rect if rect is not None else self.rect
        flipped = self.flipped if flipped is None else flipped
        if rect is None or not self.templates:
            raise RuntimeError("Recognizer is not calibrated")
        if self._stack is None:
            self._rebuild_stack()
        cells = extract_cells(img, rect)
        vis = []
        confs = []
        devs = []
        stack = self._stack
        starts = self._starts
        labels = self._labels
        n_labels = len(labels)
        for i, crop in enumerate(cells):
            feat, hp = crop_feature(crop)
            dev = bg_deviation(crop)
            occupied = (dev > self.occ_dev) or (hp > self.occ_hp)
            if not occupied:
                vis.append(".")
                confs.append(0.0)
                devs.append(dev)
                continue
            sims = stack @ feat
            by_label = np.maximum.reduceat(sims, starts)
            order = np.argsort(by_label)[::-1]
            best_sim = float(by_label[order[0]])
            best_lbl = labels[int(order[0])]
            second = float(by_label[order[1]]) if n_labels > 1 else 0.0
            if best_sim < self.min_sim:
                vis.append('.')
                confs.append(0.0)
                devs.append(dev)
                continue
            vis.append(best_lbl)
            confs.append(best_sim - second)
            devs.append(dev)
        rows_vis = [vis[r * 8:(r + 1) * 8] for r in range(8)]
        conf_vis = [confs[r * 8:(r + 1) * 8] for r in range(8)]
        grid = vis_to_canonical(rows_vis, flipped)
        cgrid = vis_to_canonical(conf_vis, flipped)
        return grid, cgrid, rows_vis

    # ---- persistence ----
    def save(self, path):
        arrays = {}
        for lbl, tmpl in self.templates.items():
            arrays["t_" + lbl] = tmpl
        arrays["meta"] = np.array(json.dumps({
            "occ_dev": self.occ_dev,
            "occ_hp": self.occ_hp,
            "min_sim": self.min_sim,
            "rect": list(self.rect) if self.rect else None,
            "flipped": self.flipped,
        }))
        np.savez_compressed(path, **arrays)

    @classmethod
    def load(cls, path):
        data = np.load(path, allow_pickle=False)
        obj = cls()
        obj.templates = {}
        for lbl in PIECE_LABELS:
            key = "t_" + lbl
            if key in data:
                obj.templates[lbl] = data[key].astype(np.float32)
        meta = json.loads(str(data["meta"]))
        obj.occ_dev = float(meta.get("occ_dev", 10.0))
        obj.occ_hp = float(meta.get("occ_hp", 1.5))
        obj.min_sim = float(meta.get("min_sim", 0.5))
        r = meta.get("rect")
        obj.rect = tuple(r) if r else None
        obj.flipped = bool(meta.get("flipped", False))
        obj._rebuild_stack()
        return obj
