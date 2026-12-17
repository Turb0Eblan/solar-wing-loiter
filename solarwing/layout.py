"""Where rigid panels fit on the wing: half-wing outline without the pod and the elevons, and a packing search.

The search takes seconds, so the layouts of the catalogue are kept in data/panel_layouts.json
(tools/pack_panels.py writes it again).
"""
import functools
import json
import math
import os

import numpy as np

STEP = 1.5                  # search step, mm
FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "panel_layouts.json")
try:
    with open(FILE, encoding="utf-8") as _f:
        SAVED = json.load(_f)
except OSError:
    SAVED = {}


# ---------------------------------------------------------------- room on the wing (right half, mm)
def leading(x):
    return 104 - (x - 62) * 167 / 338


def rear(x):
    """Trailing edge near the pod, the elevon hinge line further out."""
    if x < 74:
        return -18 - (x - 62) * 88 / 12
    return max(-106 - (x - 74) * 120 / 307, -76 - (x - 100) * 110 / 281)


def free_area():
    """Free surface of both halves, m²."""
    return 2 * sum(max(0.0, leading(x + .5) - rear(x + .5)) for x in range(62, 400)) / 1e6


@functools.lru_cache(maxsize=None)
def pack(w, h, gap=1.5):
    """Most w x h rectangles on one half-wing: every angle in 3° steps, rows that slide independently.
    Returns a tuple of (four corners), the piece farthest from the pod first."""
    key = f"{w:g}x{h:g}"
    if gap == 1.5 and key in SAVED:
        return tuple(tuple(map(tuple, q)) for q in SAVED[key])
    best = []
    e = np.linspace(0, 1, 9)                              # corners first, then points along the edges
    a = np.concatenate([[0, 1, 1, 0], e, e, 0 * e, 0 * e + 1])
    b = np.concatenate([[0, 0, 1, 1], 0 * e, 0 * e + 1, e, e])
    us = np.arange(-150.0, 520.0, STEP)
    for ww, hh in sorted({(w, h), (h, w)}):
        step = math.ceil((ww + gap) / STEP)
        for ang in range(-45, 46, 3):
            c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
            z0 = np.arange(-8 * int(hh + gap), 9 * int(hh + gap), STEP)
            p = us[:, None, None] + a * ww                       # position, row, point
            q = z0[None, :, None] + b * hh
            x, z = p * c - q * s, p * s + q * c
            xc = np.clip(x, 62, 400)
            low = np.where(xc < 74, -18 - (xc - 62) * 88 / 12,
                           np.maximum(-106 - (xc - 74) * 120 / 307, -76 - (xc - 100) * 110 / 281))
            ok = ((x >= 63) & (x <= 398) & (z <= leading(xc) - 3) & (z >= low + 1)).all(axis=2)
            rows = []
            for j in range(len(z0)):
                i, got = 0, []
                col = ok[:, j]
                if col.any():
                    while i < len(us):
                        if col[i]:
                            got.append(tuple((float(x[i, j, k]), float(z[i, j, k])) for k in range(4)))
                            i += step
                        else:
                            i += 1
                rows.append(got)
            # rows at least one height apart: best[j] = most pieces in rows 0..j
            need = math.ceil((hh + gap) / STEP)
            acc = [[]]
            for j, got in enumerate(rows):
                take = acc[max(0, j + 1 - need)] + got
                acc.append(take if len(take) > len(acc[-1]) else acc[-1])
            if len(acc[-1]) > len(best):
                best = acc[-1]
    return tuple(sorted(best, key=lambda t: -sum(pt[0] for pt in t)))
