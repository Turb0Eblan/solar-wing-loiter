"""Search the panel layouts of the catalogue again and write data/panel_layouts.json."""
import json
import os
import sys
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from solarwing import layout, panels  # noqa: E402


def one(size):
    layout.SAVED.clear()
    return f"{size[0]:g}x{size[1]:g}", [[[round(c, 2) for c in p] for p in q] for q in layout.pack(*size)]


if __name__ == "__main__":
    sizes = sorted({(m["w"], m["h"]) for m in panels.CATALOG})
    with Pool(4) as p:
        out = dict(p.map(one, sizes, chunksize=1))
    with open(layout.FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print({k: 2 * len(v) for k, v in out.items()})
