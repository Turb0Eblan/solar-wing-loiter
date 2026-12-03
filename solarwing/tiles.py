"""A canvas made of tiles.

Tk redraws one rectangle per canvas per frame: the bounding box of everything that changed. In the animation
the gauges, the motor and the chart all move at once, so a single canvas repaints the whole window every
frame (~25 ms on a Retina screen). Here the picture is split over a grid of small canvases. Every item lives
in a hidden "master" canvas (which gives its exact bounding box) and is copied into the tiles it overlaps,
so each tile repaints only its own small changes.

The class offers the part of the tk.Canvas interface the animation uses: create_*, coords, itemconfigure,
delete, after, bind, winfo_width / winfo_height.
"""
import bisect
import tkinter as tk


class TiledCanvas:
    def __init__(self, parent, rows=4, cols=4, background="white"):
        self.frame = tk.Frame(parent, background=background, highlightthickness=0, borderwidth=0)
        self.rows, self.cols, self.bg = rows, cols, background
        self.master = tk.Canvas(self.frame)            # never shown: geometry and options only
        self.tiles = []
        for _ in range(rows * cols):
            c = tk.Canvas(self.frame, background=background, highlightthickness=0, borderwidth=0,
                          xscrollincrement=1, yscrollincrement=1)
            self.tiles.append({"c": c, "box": (0, 0, 0, 0), "ids": {}, "order": []})
        self.items = {}       # master id -> {"type", "tiles": set of tile indexes}
        self.w = self.h = 1
        self.frame.bind("<Configure>", self._layout, add="+")

    # ------------------------------------------------------------ layout
    def pack(self, **kw):
        self.frame.pack(**kw)

    def bind(self, seq, fn):
        self.frame.bind(seq, fn, add="+")

    def after(self, ms, fn):
        return self.frame.after(ms, fn)

    def after_cancel(self, job):
        self.frame.after_cancel(job)

    def winfo_width(self):
        return self.frame.winfo_width()

    def winfo_height(self):
        return self.frame.winfo_height()

    def _layout(self, _e=None):
        w, h = max(self.frame.winfo_width(), 1), max(self.frame.winfo_height(), 1)
        if (w, h) == (self.w, self.h):
            return
        self.w, self.h = w, h
        xs = [round(w * i / self.cols) for i in range(self.cols + 1)]
        ys = [round(h * i / self.rows) for i in range(self.rows + 1)]
        for r in range(self.rows):
            for k in range(self.cols):
                t = self.tiles[r * self.cols + k]
                x0, x1, y0, y1 = xs[k], xs[k + 1], ys[r], ys[r + 1]
                t["box"] = (x0, y0, x1, y1)
                c = t["c"]
                c.place(x=x0, y=y0, width=x1 - x0, height=y1 - y0)
                c.configure(scrollregion=(x0, y0, x1, y1))
                c.xview_moveto(0)
                c.yview_moveto(0)

    # ------------------------------------------------------------ helpers
    def _tiles_for(self, bb):
        if not bb:
            return set()
        x0, y0, x1, y1 = bb
        out = set()
        for i, t in enumerate(self.tiles):
            a, b, c, d = t["box"]
            if x1 >= a and x0 <= c and y1 >= b and y0 <= d:
                out.add(i)
        return out

    def _insert(self, ti, mid, lid):
        t = self.tiles[ti]
        t["ids"][mid] = lid
        order = t["order"]
        if not order or mid > order[-1]:
            order.append(mid)
            return
        k = bisect.bisect_left(order, mid)
        order.insert(k, mid)
        # keep the drawing order of the master
        t["c"].tag_lower(lid, t["ids"][order[k + 1]])

    def _clone(self, ti, mid):
        m = self.master
        opts = {k: v[-1] for k, v in m.itemconfigure(mid).items()}
        lid = getattr(self.tiles[ti]["c"], "create_" + self.items[mid]["type"])(*m.coords(mid), **opts)
        self._insert(ti, mid, lid)

    def _create(self, kind, args, kw):
        mid = getattr(self.master, "create_" + kind)(*args, **kw)
        tiles = self._tiles_for(self.master.bbox(mid))
        for ti in tiles:
            lid = getattr(self.tiles[ti]["c"], "create_" + kind)(*args, **kw)
            self._insert(ti, mid, lid)
        self.items[mid] = {"type": kind, "tiles": tiles}
        return mid

    def _apply(self, mid, fn):
        """Run fn(canvas, id) on the master and on every tile the item covers before or after the change."""
        it = self.items[mid]
        fn(self.master, mid)
        new = self._tiles_for(self.master.bbox(mid))
        old = it["tiles"]
        for ti in old | new:
            t = self.tiles[ti]
            lid = t["ids"].get(mid)
            if lid is None:
                self._clone(ti, mid)      # copies the current coords and options
            elif ti in old:
                fn(t["c"], lid)
            else:
                # the copy here missed changes while the item was elsewhere or hidden: bring it up to date
                m = self.master
                t["c"].itemconfigure(lid, **{k: v[-1] for k, v in m.itemconfigure(mid).items()})
                t["c"].coords(lid, *m.coords(mid))
        # a tile the item has left still holds a copy, moved out of its view by the call above
        it["tiles"] = new

    # ------------------------------------------------------------ canvas interface
    def create_line(self, *a, **kw):
        return self._create("line", a, kw)

    def create_rectangle(self, *a, **kw):
        return self._create("rectangle", a, kw)

    def create_oval(self, *a, **kw):
        return self._create("oval", a, kw)

    def create_polygon(self, *a, **kw):
        return self._create("polygon", a, kw)

    def create_arc(self, *a, **kw):
        return self._create("arc", a, kw)

    def create_text(self, *a, **kw):
        return self._create("text", a, kw)

    def coords(self, mid, *a):
        if not a:
            return self.master.coords(mid)
        self._apply(mid, lambda c, i: c.coords(i, *a))

    def itemconfigure(self, mid, **kw):
        self._apply(mid, lambda c, i: c.itemconfigure(i, **kw))

    def delete(self, what):
        if what == "all":
            self.master.delete("all")
            for t in self.tiles:
                t["c"].delete("all")
                t["ids"].clear()
                t["order"].clear()
            self.items.clear()
            return
        it = self.items.pop(what, None)
        self.master.delete(what)
        if it is None:
            return
        for t in self.tiles:
            lid = t["ids"].pop(what, None)
            if lid is not None:
                t["c"].delete(lid)
                t["order"].remove(what)

    def find_all(self):
        return self.master.find_all()

    def type(self, mid):
        return self.master.type(mid)
