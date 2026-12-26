import io
import os
import sys

import chess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(__file__))
import vision

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
GLYPHS = {
    "K": "\u265a", "Q": "\u265b", "R": "\u265c",
    "B": "\u265d", "N": "\u265e", "P": "\u265f",
}
LIGHT = (238, 238, 210)
DARK = (118, 150, 86)


def render_board(board, rect, size=(900, 900), highlight=None, dot=None):
    img = Image.new("RGB", size, (30, 30, 40))
    draw = ImageDraw.Draw(img)
    x0, y0, w, h = rect
    cw, ch = w / 8.0, h / 8.0
    font = ImageFont.truetype(FONT_PATH, int(min(cw, ch) * 0.72))
    for r in range(8):
        for c in range(8):
            light = (r + c) % 2 == 0
            color = LIGHT if light else DARK
            cx0, cy0 = x0 + c * cw, y0 + r * ch
            if highlight and (r, c) in highlight:
                color = (205, 210, 106)
            draw.rectangle([cx0, cy0, cx0 + cw, cy0 + ch], fill=color)
    for r in range(8):
        for c in range(8):
            sq = chess.square(c, 7 - r)
            piece = board.piece_at(sq)
            if piece:
                ch_ = piece.symbol().upper()
                glyph = GLYPHS[ch_]
                cx = x0 + (c + 0.5) * cw
                cy = y0 + (r + 0.5) * ch
                if piece.color == chess.WHITE:
                    fill, stroke = (250, 250, 250), (20, 20, 20)
                else:
                    fill, stroke = (25, 25, 25), (220, 220, 220)
                draw.text((cx, cy), glyph, font=font, fill=fill,
                          anchor="mm", stroke_width=2, stroke_fill=stroke)
    if dot:
        r, c = dot
        cx = x0 + (c + 0.5) * cw
        cy = y0 + (r + 0.5) * ch
        rad = min(cw, ch) * 0.16
        draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad],
                     fill=(40, 40, 40))
    return np.array(img)[:, :, ::-1].copy()  # RGB -> BGR


def board_to_rows(board):
    rows = []
    for r in range(8):
        row = []
        for c in range(8):
            p = board.piece_at(chess.square(c, 7 - r))
            row.append(p.symbol() if p else ".")
        rows.append(row)
    return rows


def main():
    rect = (120, 100, 640, 640)
    start = chess.Board()

    img = render_board(start, rect)
    det = vision.auto_detect_board(img)
    print("auto_detect:", det, "true:", rect)
    assert det is not None
    err = max(abs(a - b) for a, b in zip(det, rect))
    print("detect max err px:", err)

    rec = vision.Recognizer()
    flipped = rec.detect_flipped(img, det)
    print("detected flipped:", flipped)
    assert flipped is False
    info = rec.calibrate(img, det, flipped=flipped)
    print("calibrate:", info)

    moves = ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6", "Ba4", "Nf6", "O-O"]
    b = chess.Board()
    ok = True
    for i, san in enumerate(moves):
        b.push_san(san)
        # highlight last move squares in yellow, plus a move dot on a legal target
        last = b.peek() if False else None
        move = b.move_stack[-1]
        fr, to = move.from_square, move.to_square
        hl = {
            (7 - chess.square_rank(fr), chess.square_file(fr)),
            (7 - chess.square_rank(to), chess.square_file(to)),
        }
        img = render_board(b, det, highlight=hl)
        rows, conf, _ = rec.recognize(img)
        exp = board_to_rows(b)
        mism = []
        for r in range(8):
            for c in range(8):
                if rows[r][c] != exp[r][c]:
                    mism.append((r, c, rows[r][c], exp[r][c], conf[r][c]))
        print(f"after {san:4s}: mismatches={len(mism)} {mism[:5]}")
        if mism:
            ok = False
    print("RESULT:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
