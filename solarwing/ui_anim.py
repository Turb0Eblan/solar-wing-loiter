"""Animation page: the loiter window as a technical drawing.

Everything is drawn in a 1600 x 900 virtual frame and scaled to the window. Static parts are drawn once
per resize / new result; each frame only moves needles, the aircraft, the belugas and the runner.
"""
import math
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from .tiles import TiledCanvas
from .i18n import tr, exact
from .style import PAPER, INK, INK2, RULE, FAINT, SUN, ADAPT, GHOST, SANS, MONO, SERIF, mix
from .sun import panel_layout

SPEEDS = [0.5, 1, 2, 4, 8, 16]
FRAME_MS = 33
ANCHOR = {"start": "w", "middle": "center", "end": "e"}

# layout (virtual px)
ORB = (24, 132, 560, 560)          # orbit view x0, y0, x1, y1
WING = (590, 132, 1180, 560)       # wing cutaway
PVB = (1205, 150, 1580, 392)       # P-V plot
MFB = (1205, 430, 1580, 560)       # adaptation panel
GY = 656                           # gauge centre line
ENB = (1010, 586, 1580, 752)       # endurance numbers
CH = (70, 792, 1560, 866)          # chart

# Rainbow planform (mm, x right, z forward), right half: wing from Модель самолёта 1.stl, pod and winglets from the
# CAD top view (pod 124 mm wide, chevron nose, tail cone to 43 mm, motor behind it)
HALF = [(0, 139), (62, 109), (62, 104), (400, -63), (400, -174), (381, -226), (74, -106), (62, -18), (22, -133),
        (0, -133)]
POD = [(0, 139), (62, 109), (62, -18), (22, -133), (0, -133)]


def rot(pts, a, cx, cy):
    c, s = math.cos(a), math.sin(a)
    return [(cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c) for x, y in pts]


def fmt_min(s):
    return f"{s / 60:.0f} min" if s >= 600 else f"{s / 60:.1f} min"


MENU = {"open": False}


def pause_for_menu(om):
    """Mark MENU while the list of `om` is open.

    On macOS a window that redraws under an open menu takes mouse clicks away from it: the choice is ignored and the
    list stays open. Nothing is drawn while the mark is set. The class binding of the button returns only when the
    list is closed, so one binding before it and one after it are enough.
    """
    tags = om.bindtags()
    om.bindtags((tags[0], "MenuOpens", tags[1], "MenuClosed") + tuple(tags[2:]))
    for ev in ("<Button-1>", "<space>", "<<Invoke>>"):
        om.bind_class("MenuOpens", ev, lambda _e: MENU.update(open=True))
        om.bind_class("MenuClosed", ev, lambda _e: MENU.update(open=False))


def option_menu(parent, options, value, command, width=None):
    """Option menu that shows translated names and reports the original ones. Returns (menu, variable)."""
    var = tk.StringVar(value=tr(value))
    om = ttk.OptionMenu(parent, var, var.get())
    om["menu"].delete(0, "end")
    for o in options:
        om["menu"].add_radiobutton(label=tr(o), variable=var, value=tr(o), command=lambda o=o: command(o))
    if width:
        om.configure(width=width)
    pause_for_menu(om)
    return om, var


class AnimPage:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="bottom", fill="x")
        self.play_btn = ttk.Button(bar, text=tr("Pause"), width=7, command=self.toggle)
        self.play_btn.pack(side="left")
        ttk.Button(bar, text=tr("Restart"), command=self.restart).pack(side="left", padx=4)
        ttk.Label(bar, text=tr("Speed")).pack(side="left", padx=(12, 2))
        for sp in SPEEDS:
            ttk.Button(bar, text=f"{sp:g}×", width=4, command=lambda s=sp: self.set_speed(s)).pack(side="left")
        self.scale = ttk.Scale(bar, from_=0, to=240, orient="horizontal", command=self._scrub)
        self.scale.pack(side="left", fill="x", expand=True, padx=10)
        self.t_lab = ttk.Label(bar, text="", width=18, font=(MONO, 11))
        self.t_lab.pack(side="left")
        self.cv = TiledCanvas(self.frame, rows=3, cols=4, background=PAPER)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self._later_rebuild())
        self.fonts = {}
        self.t, self.speed, self.playing = 0.0, 2.0, True
        self.active = False
        self._job = self._rb = None
        self._last = None
        self.view = None
        self._scrubbing = False
        self.s, self.ox, self.oy = 1.0, 0.0, 0.0

    # ------------------------------------------------------------ control
    def set_speed(self, s):
        self.speed = s

    def speed_step(self, k):
        i = SPEEDS.index(self.speed) if self.speed in SPEEDS else 1
        self.speed = SPEEDS[max(0, min(len(SPEEDS) - 1, i + k))]

    def toggle(self):
        self.playing = not self.playing
        self.play_btn.configure(text=tr("Pause" if self.playing else "Play"))

    def restart(self):
        self.t = 0.0

    def _scrub(self, val):
        if not self._scrubbing:
            self.t = float(val)

    def refresh(self):
        self.active = True
        self._last = None
        self.result_changed()
        if self._job is None:
            self._tick()

    def hide(self):
        self.active = False
        if self._job is not None:
            self.cv.after_cancel(self._job)
            self._job = None
        if self._rb is not None:
            self.cv.after_cancel(self._rb)
            self._rb = None

    def result_changed(self):
        self._later_rebuild()

    def _later_rebuild(self):
        if self._rb is not None:
            self.cv.after_cancel(self._rb)
        self._rb = self.cv.after(120, self.rebuild)

    # ------------------------------------------------------------ primitives
    def X(self, x):
        return self.ox + x * self.s

    def Y(self, y):
        return self.oy + y * self.s

    def P(self, pts):
        out = []
        for x, y in pts:
            out += [self.X(x), self.Y(y)]
        return out

    def font(self, size, weight="normal", fam=SANS, slant="roman"):
        px = max(6, round(size * self.s))
        key = (fam, px, weight, slant)
        if key not in self.fonts:
            self.fonts[key] = tkfont.Font(family=fam, size=-px, weight=weight, slant=slant)
        return self.fonts[key]

    def text(self, x, y, s, size=13, anchor="start", mono=False, bold=False, fill=INK, serif=False, italic=False):
        fam = SERIF if serif else MONO if mono else SANS
        f = self.font(size, "bold" if bold else "normal", fam, "italic" if italic else "roman")
        return self.cv.create_text(self.X(x), self.Y(y), text=tr(s), anchor=ANCHOR[anchor], font=f, fill=fill)

    def line(self, pts, fill=INK, width=1.4, dash=None, arrow=None):
        kw = dict(fill=fill, width=max(1, width * self.s), capstyle="round", joinstyle="round")
        if dash:
            kw["dash"] = dash
        if arrow:
            kw["arrow"] = arrow
            kw["arrowshape"] = (8 * self.s, 10 * self.s, 3.5 * self.s)
        return self.cv.create_line(*self.P(pts), **kw)

    def rect(self, x0, y0, x1, y1, fill="", outline=INK, width=1.2, dash=None):
        kw = dict(fill=fill, outline=outline, width=max(1, width * self.s) if outline else 0)
        if dash:
            kw["dash"] = dash
        return self.cv.create_rectangle(self.X(x0), self.Y(y0), self.X(x1), self.Y(y1), **kw)

    def oval(self, cx, cy, rx, ry=None, fill="", outline=INK, width=1.2, dash=None):
        ry = rx if ry is None else ry
        kw = dict(fill=fill, outline=outline, width=max(1, width * self.s) if outline else 0)
        if dash:
            kw["dash"] = dash
        return self.cv.create_oval(self.X(cx - rx), self.Y(cy - ry), self.X(cx + rx), self.Y(cy + ry), **kw)

    def poly(self, pts, fill="", outline=INK, width=1.2):
        return self.cv.create_polygon(*self.P(pts), fill=fill, outline=outline,
                                      width=max(1, width * self.s) if outline else 0)

    def cfg(self, item, translate=tr, **kw):
        key = (item, tuple(sorted(kw.items())))
        if self._cache.get(item) == key:
            return
        self._cache[item] = key
        if "text" in kw:
            kw["text"] = translate(kw["text"])
        self.cv.itemconfigure(item, **kw)

    def xy(self, item, pts):
        c = [round(v, 1) for v in self.P(pts)]
        if self._cache.get(("xy", item)) == c:
            return
        self._cache[("xy", item)] = c
        self.cv.coords(item, *c)

    def frame_box(self, box, title, sub=""):
        x0, y0, x1, y1 = box
        self.line([(x0, y0), (x1, y0)], INK, 1.6)
        self.text(x0, y0 - 11, title, 11.5, bold=True)
        if sub:
            self.text(x1, y0 - 11, sub, 10.5, "end", fill=INK2)

    def callout(self, at, to, lines, anchor="start", width=172):
        """Label with an underline; the leader meets the underline at the end nearer to the part."""
        x0, x1 = (to[0], to[0] + width) if anchor == "start" else (to[0] - width, to[0])
        yl = to[1] + 9
        end = (x0, yl) if abs(at[0] - x0) < abs(at[0] - x1) else (x1, yl)
        self.oval(at[0], at[1], 2.4, fill=INK, outline="")
        self.line([at, end], INK, 0.8)
        self.line([(x0, yl), (x1, yl)], INK, 0.8)
        items = []
        for i, s in enumerate(lines):
            items.append(self.text(to[0], to[1] + i * 15 + (4 if i else 0), s, 12.5 if i == 0 else 11, anchor,
                                   bold=(i == 0), mono=(i > 0), fill=INK if i == 0 else INK2))
        return items

    # ------------------------------------------------------------ build
    def rebuild(self):
        self._rb = None
        cv = self.cv
        cv._layout()
        cv.delete("all")
        self._cache = {}
        w, h = max(cv.winfo_width(), 50), max(cv.winfo_height(), 50)
        self.s = min(w / 1600, h / 900)
        self.ox, self.oy = (w - 1600 * self.s) / 2, (h - 900 * self.s) / 2
        self.view = self.app.view()
        if self.view is None:
            cv.create_text(w / 2, h / 2, text=tr("Calculating…"), fill=INK2, font=(SANS, 16))
            return
        V = self.view
        self.T = float(V.a["t"][-1])
        self.scale.configure(to=self.T)
        self._header()
        self._orbit()
        self._wing()
        self._pv()
        self._mfac()
        self._gauges()
        self._endurance()
        self._chart()
        self.text(800, 893, V.footer, 9.5, "middle", fill=INK2)
        self.update(self.t, 0.0)

    # ---------------------------------------------------------------- header + formula
    def _header(self):
        V = self.view
        self.text(24, 26, "SOLAR FLYING WING  ·  LOITER AROUND HOME", 15, bold=True)
        self.text(24, 50, V.subtitle, 11.5, fill=INK2)
        self.fx_cap = self.text(1000, 26, "", 11, "middle", bold=True, fill=INK2)
        self.fx = self.text(1000, 62, "", 23, "middle", serif=True, italic=True)
        self.fx_note = self.text(1000, 96, "", 11, "middle", mono=True, fill=INK2)
        self.line([(24, 112), (1580, 112)], RULE, 1)

    # ---------------------------------------------------------------- orbit
    def _orbit(self):
        V = self.view
        x0, y0, x1, y1 = ORB
        self.frame_box(ORB, "LOITER, TOP VIEW", f"WP_LOITER_RAD {V.v['loiter_rad']:.0f} m · north up")
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + 8
        self.ocx, self.ocy = cx, cy
        self.mpx = 150.0 / max(V.v["loiter_rad"], 1.0)        # px per metre (circle = 150 px)
        R = V.v["loiter_rad"] * self.mpx
        # grid rings every 20 m
        for rr in range(20, 101, 20):
            self.oval(cx, cy, rr * self.mpx, outline=FAINT, width=1)
        self.oval(cx, cy, R, outline=INK2, width=1.1, dash=(4, 4))
        self.line([(cx - 8, cy), (cx + 8, cy)], INK, 1)
        self.line([(cx, cy - 8), (cx, cy + 8)], INK, 1)
        self.text(cx + 10, cy + 12, "H  home / take-off", 10.5, fill=INK2)
        # north arrow + scale bar
        self.line([(x1 - 22, y0 + 58), (x1 - 22, y0 + 30)], INK, 1.4, arrow="last")
        self.text(x1 - 22, y0 + 68, "N", 11, "middle", bold=True)
        sb = 20 * self.mpx
        self.line([(x0 + 14, y1 - 14), (x0 + 14 + sb, y1 - 14)], INK, 2)
        self.text(x0 + 14 + sb / 2, y1 - 26, "20 m", 10, "middle", fill=INK2)
        # wind streaks
        self.streaks = []
        import random
        rnd = random.Random(3)
        for _ in range(26):
            px, py = rnd.uniform(x0 + 10, x1 - 10), rnd.uniform(y0 + 20, y1 - 10)
            self.streaks.append([px, py, self.line([(px, py), (px + 1, py)], GHOST, 1)])
        # wind arrow (top-left)
        self.wind_arrow = self.line([(x0 + 40, y0 + 46), (x0 + 41, y0 + 46)], INK, 2.2, arrow="last")
        self.wind_txt = self.text(x0 + 14, y0 + 82, "", 11, mono=True)
        self.text(x0 + 14, y0 + 20, "wind", 10.5, fill=INK2)
        # sun marker on the ring of the frame
        self.sun_c = self.oval(0, 0, 8, fill=PAPER, outline=SUN, width=2)
        self.sun_rays = self.line([(0, 0), (0, 0)], SUN, 1.5)
        self.sun_txt = self.text(0, 0, "", 10.5, "middle", mono=True, fill=SUN)
        # trails
        self.ghost_trail = self.line([(cx, cy), (cx, cy)], GHOST, 1.2, dash=(3, 3))
        self.trail = self.line([(cx, cy), (cx, cy)], INK, 1.8)
        self.ghost_dot = self.oval(cx, cy, 3, fill=GHOST, outline="")
        self.icon = self.poly([(0, 0), (1, 0), (0, 1)], fill=PAPER, outline=INK, width=1.6)
        self.icon_mfac = self.oval(cx, cy, 3, outline=ADAPT, width=1.4)
        self.event_txt = self.text(cx, y1 - 18, "", 12, "middle", bold=True, fill=ADAPT)
        self.legend_ap = self.text(x0 + 14, y1 - 46, "", 10.5, fill=INK)
        self.legend_gh = self.text(x0 + 14, y1 - 62, "", 10.5, fill=GHOST)
        self.xt_txt = self.text(x1 - 14, y1 - 14, "", 11, "end", mono=True)

    # ---------------------------------------------------------------- wing cutaway
    def _wing(self):
        V = self.view
        self.frame_box(WING, "THE AIRCRAFT, CUTAWAY", "DW Hobby E05 Rainbow V2 · 0.81 m · " +
                       f"{V.mass * 1000:.0f} g")
        x0, y0, x1, y1 = WING
        cx = (x0 + x1) / 2
        k = 0.68                                   # px per mm
        top = y0 + 96
        self.wk, self.wcx, self.wtop = k, cx, top

        def W(x, z):
            return cx + x * k, top + (139 - z) * k
        self.W = W
        right = [W(x, z) for x, z in HALF]
        left = [W(-x, z) for x, z in reversed(HALF)]
        self.poly(right + left, fill=PAPER, outline=INK, width=1.8)
        for sgn in (-1, 1):                         # winglets, seen edge-on
            a_, b_ = W(sgn * 400, -61), W(sgn * 406, -231)
            self.rect(a_[0], a_[1], b_[0], b_[1], fill=FAINT, outline=INK, width=1)
        # spar + ribs (EPP wing: carbon spar)
        for sgn in (-1, 1):                         # carbon spar along the sweep, through the pod box
            self.line([W(sgn * 370, -125), W(sgn * 62, 15)], INK2, 0.8, dash=(6, 3))
        self.line([W(-62, 15), W(62, 15)], INK2, 0.8, dash=(6, 3))
        self.text(*W(-345 if V.strips else -320, -100 if V.strips else -128), "carbon spar", 9.5, "middle", fill=INK2)
        # elevons (hinge line + surface)
        self.elevons = []
        for sgn in (-1, 1):
            a, b = (100, -116), (381, -226)
            hinge = [W(sgn * a[0], a[1] + 40), W(sgn * b[0], b[1] + 40)]
            te = [W(sgn * b[0], b[1]), W(sgn * a[0], a[1])]
            self.line(hinge, INK, 1)
            surf = self.poly(hinge + te, fill=FAINT, outline=INK, width=1)
            self.elevons.append(surf)
        # panels
        self.panels = []
        n = V.n_panels
        if V.strips:
            for sgn in (-1, 1):
                ids = [self.poly([W(sgn * x, z) for x, z in q], fill=mix(PAPER, SUN, 0.1), outline=INK, width=1.1)
                       for q in V.strips]
                x0s = [sgn * p[0] for q in V.strips for p in q]
                z0s = [p[1] for q in V.strips for p in q]
                self.panels.append(dict(strips=ids, a=W(min(x0s), max(z0s)), b=W(max(x0s), min(z0s)), y=sgn * 0.2))
        elif n:
            lay = panel_layout(n)
            for (xm, ym) in lay:
                px = ym * 1000
                zc = 0.0 if abs(px) < 180 else -45
                pw, pc = 70, 70
                a = W(px - pw / 2, zc + pc / 2)
                b = W(px + pw / 2, zc - pc / 2)
                cell = self.rect(a[0], a[1], b[0], b[1], fill=mix(PAPER, SUN, 0.1), outline=INK, width=1.3)
                shade = self.rect(a[0], a[1], a[0], b[1], fill=mix(INK, PAPER, 0.55), outline="")
                # cell grid
                cols = 11
                for i in range(1, cols):
                    xx = a[0] + (b[0] - a[0]) * i / cols
                    self.line([(xx, a[1]), (xx, b[1])], mix(INK, PAPER, 0.7), 0.6)
                self.panels.append(dict(cell=cell, shade=shade, a=a, b=b, y=ym))
        # pod (3D print) with parts
        pod = [W(x, z) for x, z in POD] + [W(-x, z) for x, z in reversed(POD)]
        self.poly(pod, fill=PAPER, outline=INK, width=1.8)
        self.line([W(-62, -18), W(62, -18)], INK2, 0.8)
        pa = W(-62, 109)
        self.text(pa[0], pa[1] - 8, "pod, 3D print", 9, "end", fill=INK2)

        def part(x0_, z0_, x1_, z1_, label, fill=PAPER):
            a_, b_ = W(x0_, z0_), W(x1_, z1_)
            self.rect(a_[0], a_[1], b_[0], b_[1], fill=fill, outline=INK, width=1)
            if label:
                self.text((a_[0] + b_[0]) / 2, (a_[1] + b_[1]) / 2, label, 9, "middle", mono=True)
            return ((a_[0] + b_[0]) / 2, (a_[1] + b_[1]) / 2)
        # layout inside the pod, nose up: GPS ahead, battery on the CG, motor on the rear firewall (pusher)
        self.p_bat = part(-17, 84, 17, -10, "")
        self.bat_fill = self.rect(0, 0, 0, 0, fill=mix(PAPER, INK, 0.25), outline="")
        a_, b_ = W(-17, 84), W(17, -10)
        self.bat_box = (a_, b_)
        self.text((a_[0] + b_[0]) / 2, a_[1] + 12, "3S", 9.5, "middle", bold=True)
        self.p_fc = part(-38, -14, 38, -60, "PIXHAWK")
        self.p_mppt = part(22, 84, 56, 34, "")
        self.p_pm = part(-56, 84, -24, 60, "PM")
        self.p_rx = part(-56, 52, -24, 28, "RX")
        self.p_esc = part(-16, -68, 16, -90, "ESC")
        gx, gy = W(0, 110)
        self.oval(gx, gy, 17, fill=PAPER, outline=INK, width=1.3)
        self.text(gx, gy, "GPS", 8.5, "middle", mono=True)
        self.p_gps = (gx, gy)
        # motor on the rear firewall, prop behind the pod between the elevons
        fa, fb = W(-22, -130), W(22, -134)
        self.rect(fa[0], fa[1], fb[0], fb[1], fill=INK2, outline="")
        ma, mb = W(-13, -134), W(13, -150)
        self.rect(ma[0], ma[1], mb[0], mb[1], fill=INK, outline="")
        mx, my = W(0, -150)
        self.line([(mx, my), (mx, my + 9)], INK, 2)
        self.p_mot = ((ma[0] + mb[0]) / 2, (ma[1] + mb[1]) / 2)
        self.prop_y = my + 9
        self.prop = self.line([(mx - 40, self.prop_y), (mx + 40, self.prop_y)], INK, 3)
        self.prop_disk = self.oval(mx, self.prop_y, 42, 4, outline=GHOST, width=0.8, dash=(2, 3))
        # energy wires
        self.wires = []
        if n:
            for pnl in self.panels:
                a, b = pnl["a"], pnl["b"]
                sx = (a[0] + b[0]) / 2
                pts = [(sx, a[1]), (sx, a[1] - 6), (self.p_mppt[0], a[1] - 6), (self.p_mppt[0], self.p_mppt[1] - 18)]
                if pnl["y"] < 0:
                    pts = [(sx, a[1]), (sx, a[1] - 10), (self.p_mppt[0] + 6, a[1] - 10),
                           (self.p_mppt[0] + 6, self.p_mppt[1] - 18)]
                self.line(pts, mix(SUN, PAPER, 0.55), 1)
            self.w_sun = self.line([self.p_mppt, (self.p_mppt[0], self.p_mppt[1] + 26), (self.p_bat[0] + 14, self.p_mppt[1] + 26)],
                                   SUN, 2.6, dash=(6, 6))
        else:
            self.w_sun = None
        # power: battery -> ESC -> motor, along the side of the pod (the Pixhawk is not on the power path)
        self.w_mot = self.line([W(10, -10), W(10, -12), W(44, -12), W(44, -64), W(6, -64), W(6, -68)], INK, 2.6,
                               dash=(6, 6))
        self.line([W(0, -90), W(0, -134)], INK, 2.6)
        self.flow_ph = 0.0
        # callouts (left and right of the wing)
        lx, rx = x0 + 6, x1 - 6
        self.co_pan = self.callout(W(-230, -45), (lx, y0 + 30),
                                   ["Solar panels" if n else "No panels", "", ""]) if n else []
        self.co_mppt = self.callout(self.p_mppt, (rx, y0 + 24), ["Step-up MPPT" if V.boost else "4 A buck MPPT", "", ""], "end") if n else []
        self.co_bat = self.callout(self.p_bat, (rx, y0 + 76), ["LiPo 3S 2200 mAh", "", ""], "end")
        self.co_fc = self.callout(self.p_fc, (lx, y1 - 40), ["Pixhawk 2.4.8 · ArduPlane", "", ""])
        self.co_mot = self.callout(self.p_mot, (cx - 60, y1 - 40), ["MM1404 2900KV · 5030", "", ""])
        self.co_elv = self.callout(W(300, -180), (rx, y1 - 40), ["Elevons", ""], "end", 110)

    # ---------------------------------------------------------------- P-V curve and belugas
    def _pv(self):
        V = self.view
        x0, y0, x1, y1 = PVB
        self.frame_box(PVB, "PANEL CURVE P(V)", V.tracker_short)
        if not V.n_panels:
            self.text((x0 + x1) / 2, (y0 + y1) / 2, "no panels in this case", 12, "middle", fill=INK2)
            self.pv_ok = False
            return
        self.pv_ok = True
        self.vmax = max(max(c[0][0] for c in V.a["curve"][::20]), 1.0) * 1.05
        self.pmax = max(max(max(c[1]) for c in V.a["curve"][::5]), 0.1) * 1.15
        self.pvx = lambda vv: x0 + 30 + (x1 - x0 - 40) * vv / self.vmax
        self.pvy = lambda pp: y1 - 24 - (y1 - y0 - 48) * pp / self.pmax
        self.line([(x0 + 30, y1 - 24), (x1 - 8, y1 - 24)], INK, 1)
        self.line([(x0 + 30, y1 - 24), (x0 + 30, y0 + 16)], INK, 1)
        self.text(x1 - 8, y1 - 10, "V", 10.5, "end", fill=INK2)
        self.text(x0 + 34, y0 + 22, "P, W", 10.5, fill=INK2)
        for vv in range(0, int(self.vmax) + 1, 5):
            self.text(self.pvx(vv), y1 - 12, str(vv), 9, "middle", mono=True, fill=INK2)
        self.pv_block = self.rect(x0 + 30, y0 + 16, x0 + 31, y1 - 24, fill=FAINT, outline="")
        self.pv_block_t = self.text(x0 + 36, y1 - 36, "", 9, fill=INK2)
        self.pv_curve = self.line([(x0, y0), (x0 + 1, y0)], INK, 1.8)
        self.pv_po = self.rect(0, 0, 0, 0, outline=GHOST, width=1.6)
        self.belugas = []
        for _ in range(int(V.v["hb_pop"])):
            body = self.oval(0, 0, 7, 4, fill=PAPER, outline=INK, width=1.3)
            tail = self.poly([(0, 0), (1, 0), (0, 1)], fill=PAPER, outline=INK, width=1.1)
            self.belugas.append((body, tail))
        self.pv_best = self.oval(0, 0, 4, fill=SUN, outline=INK, width=1)
        self.pv_gmp = self.line([(0, 0), (0, 0)], SUN, 1, dash=(2, 2))
        self.pv_txt = self.text(x0 + 36, y0 + 40, "", 10.5, mono=True)
        self.pv_phase = self.text(x1 - 8, y0 + 22, "", 10.5, "end", bold=True)
        self.text(x0 + 30, y1 + 8, "○ belugas (HBWO population)   ● best   □ P&O", 9.5, fill=INK2)

    # ---------------------------------------------------------------- MFAC panel
    def _mfac(self):
        V = self.view
        x0, y0, x1, y1 = MFB
        self.frame_box(MFB, "ADAPTATION (MFAC)", "PID + σ·u_MFAC")
        self.mf_bars = {}
        rows = [("roll", "roll  δa", 45 * 0.35), ("pitch", "pitch δe", 45 * 0.35), ("tecs1", "TECS1 thr", 0.175),
                ("tecs2", "TECS2 θc", 0.0875)]
        mid = (x0 + x1) / 2 + 30
        hw = (x1 - mid) - 10
        for i, (k, lab, lim) in enumerate(rows):
            y = y0 + 22 + i * 24
            self.text(x0 + 4, y, lab, 10.5, mono=True)
            self.rect(mid - hw, y - 6, mid + hw, y + 6, fill=FAINT, outline="")
            self.line([(mid, y - 9), (mid, y + 9)], INK2, 1)
            bar = self.rect(mid, y - 6, mid, y + 6, fill=ADAPT, outline="")
            self.mf_bars[k] = (bar, y, lim, mid, hw)
        self.mf_txt = self.text(x0 + 4, y1 - 8, "", 10, mono=True, fill=INK2)
        if not V.adaptive:
            self.text(mid, y0 + 60, "off: ArduPilot PID only", 12, "middle", bold=True, fill=INK2)

    # ---------------------------------------------------------------- gauges
    def _gauge(self, cx, cy, r, vmin, vmax, major, title, unit, marks=(), col=INK, fmt=lambda v: f"{v:g}"):
        g = dict(cx=cx, cy=cy, r=r, vmin=vmin, vmax=vmax)
        self.oval(cx, cy, r + 6, fill=PAPER, outline=INK, width=2.4)
        bb = (self.X(cx - r + 3), self.Y(cy - r + 3), self.X(cx + r - 3), self.Y(cy + r - 3))
        self.cv.create_arc(*bb, start=-30, extent=240, style="arc", outline=FAINT, width=max(1, 4 * self.s))
        g["prog"] = self.cv.create_arc(*bb, start=-150, extent=0, style="arc", outline=col, width=max(1, 4 * self.s))
        n = int(round((vmax - vmin) / major))
        for i in range(n + 1):
            v = vmin + i * major
            a = math.radians(150 + 240 * (v - vmin) / (vmax - vmin))
            self.line([(cx + (r - 11) * math.cos(a), cy + (r - 11) * math.sin(a)),
                       (cx + (r - 1) * math.cos(a), cy + (r - 1) * math.sin(a))], INK, 1.5)
            self.text(cx + (r - 21) * math.cos(a), cy + (r - 21) * math.sin(a), fmt(v), 9.5, "middle", mono=True)
        for v, lab, c in marks:
            a = math.radians(150 + 240 * (min(max(v, vmin), vmax) - vmin) / (vmax - vmin))
            self.line([(cx + (r + 1) * math.cos(a), cy + (r + 1) * math.sin(a)),
                       (cx + (r + 12) * math.cos(a), cy + (r + 12) * math.sin(a))], c, 2.2)
            lx, ly = cx + (r + 20) * math.cos(a), cy + (r + 20) * math.sin(a)
            self.text(lx, ly, lab, 9, "end" if lx < cx - 4 else "start" if lx > cx + 4 else "middle",
                      mono=True, fill=c)
        self.text(cx, cy - r - 18, title, 10, "middle", bold=True, fill=INK2)
        self.text(cx, cy + 20, unit, 9, "middle", fill=INK2)
        g["cmd"] = self.line([(cx, cy), (cx, cy)], ADAPT, 1.4, dash=(3, 2))
        g["needle"] = self.poly([(0, 0), (1, 1), (0, 1)], fill=col, outline="")
        self.oval(cx, cy, 5, fill=INK, outline="")
        g["big"] = self.text(cx, cy + r + 18, "", 15, "middle", mono=True, bold=True)
        g["sub"] = self.text(cx, cy + r + 33, "", 9.5, "middle", mono=True, fill=INK2)
        return g

    def _gset(self, g, v, big, sub="", cmd=None):
        cx, cy, r = g["cx"], g["cy"], g["r"]

        def ang(x):
            x = min(max(x, g["vmin"]), g["vmax"])
            return 150 + 240 * (x - g["vmin"]) / (g["vmax"] - g["vmin"])
        a = round(ang(v) * 2) / 2
        pts = rot([(cx - 10, cy - 2.6), (cx + r - 10, cy), (cx - 10, cy + 2.6)], math.radians(a), cx, cy)
        self.xy(g["needle"], pts)
        if a > 150.5:
            self.cfg(g["prog"], start=-a, extent=a - 150, state="normal")
        else:
            self.cfg(g["prog"], state="hidden")
        if cmd is not None:
            ac = math.radians(ang(cmd))
            self.xy(g["cmd"], [(cx + 0.3 * r * math.cos(ac), cy + 0.3 * r * math.sin(ac)),
                               (cx + (r - 4) * math.cos(ac), cy + (r - 4) * math.sin(ac))])
        self.cfg(g["big"], text=big)
        self.cfg(g["sub"], text=sub)

    def _gauges(self):
        V = self.view
        self.line([(24, 578), (990, 578)], INK, 1.6)
        self.text(24, 567, "INSTRUMENTS", 11.5, bold=True)
        self.text(990, 567, "red dashed needle = command", 10, "end", fill=INK2)
        r = 50
        xs = [100, 285, 470, 655, 840]
        vstall = V.v_stall
        self.g_spd = self._gauge(xs[0], GY, r, 0, 20, 4, "AIRSPEED", "m/s",
                                 [(vstall, "", ADAPT), (V.v["v_cruise"], "", INK2)])
        self.g_bank = self._gauge(xs[1], GY, r, -15, 45, 15, "BANK", "deg")
        self.g_thr = self._gauge(xs[2], GY, r, 0, 100, 20, "THROTTLE", "%",
                                 [(V.thr_esc * 100, "ESC 10 A", ADAPT)])
        pst = max(V.p_stc, 0.5)
        top = 2.5 if pst <= 2.5 else math.ceil(pst / 5) * 5
        self.g_sun = self._gauge(xs[3], GY, r, 0, top, top / 5, "SOLAR IN", "W", [(pst, "STC", SUN)], col=SUN,
                                 fmt=lambda v: f"{v:.1f}" if top < 5 else f"{v:.0f}")
        self.g_soc = self._gauge(xs[4], GY, r, 0, 100, 20, "BATTERY", "% SoC",
                                 [(V.v["reserve"], "RTL", ADAPT)])

    # ---------------------------------------------------------------- endurance numbers
    def _endurance(self):
        V = self.view
        x0, y0, x1, y1 = ENB
        self.frame_box(ENB, "HOW LONG IT STAYS UP", f"take-off {V.takeoff} · reserve {V.v['reserve']:.0f} %")
        rows = V.endurance_rows
        tmax = max(r[1] for r in rows) if rows else 1
        bx0, bx1 = x0 + 230, x1 - 90
        for i, (lab, tsec, sub, hi) in enumerate(rows):
            y = y0 + 28 + i * 36
            self.text(x0, y - 6, lab, 11.5, bold=hi, fill=INK if hi else INK2)
            self.text(x0, y + 9, sub, 9.5, mono=True, fill=INK2)
            w = (bx1 - bx0) * tsec / tmax
            self.rect(bx0, y - 7, bx0 + w, y + 7, fill=INK if hi else mix(PAPER, INK, 0.35), outline="")
            self.text(x1, y, fmt_min(tsec), 20 if hi else 15, "end", mono=True, bold=hi)

    # ---------------------------------------------------------------- chart
    def _chart(self):
        V = self.view
        x0, y0, x1, y1 = CH
        a = V.a
        T = self.T
        self.cx_ = lambda t: x0 + (x1 - x0) * t / T
        lanes = [("altitude error, m", y0, y0 + 32), ("solar power, W", y0 + 42, y1)]
        self.line([(x0, y0 - 14), (x1, y0 - 14)], INK, 1.6)
        self.text(x0 - 46, y0 - 26, "DETAILED WINDOW", 11.5, bold=True)
        g = V.ghost
        # lane 1: altitude error
        ly0, ly1 = lanes[0][1], lanes[0][2]
        hmax = max(3.0, max(abs(x - V.v["alt_rel"]) for x in list(a["h"]) + list(g["h"])))
        yy = lambda e: (ly0 + ly1) / 2 - (ly1 - ly0) / 2 * e / hmax  # noqa: E731
        self.line([(x0, yy(0)), (x1, yy(0))], RULE, 1)
        step = max(1, len(a["t"]) // 600)
        self.line([(self.cx_(t), yy(h - V.v["alt_rel"])) for t, h in zip(g["t"][::step], g["h"][::step])], GHOST, 1)
        self.line([(self.cx_(t), yy(h - V.v["alt_rel"])) for t, h in zip(a["t"][::step], a["h"][::step])],
                  ADAPT if V.adaptive else INK, 1.4)
        self.text(x0 - 6, ly0 + 4, f"+{hmax:.0f}", 9, "end", mono=True, fill=INK2)
        self.text(x0 - 6, ly1 - 4, f"−{hmax:.0f}", 9, "end", mono=True, fill=INK2)
        self.text(x0 + 4, ly0 + 2, "altitude error, m   " + V.ap_short + " (colour) vs " + V.ghost_short + " (grey)",
                  9.5, fill=INK2)
        # lane 2: solar
        ly0, ly1 = lanes[1][1], lanes[1][2]
        if V.n_panels:
            pm = max(max(a["p_avail"]), 0.1) * 1.1
            ys = lambda p: ly1 - (ly1 - ly0) * p / pm  # noqa: E731
            self.line([(x0, ly1), (x1, ly1)], RULE, 1)
            self.line([(self.cx_(t), ys(p)) for t, p in zip(a["t"][::step], a["p_avail"][::step])], INK2, 1,
                      dash=(2, 2))
            if "P_P&O" in a:
                self.line([(self.cx_(t), ys(p)) for t, p in zip(a["t"][::step], a["P_P&O"][::step])], GHOST, 1)
            self.line([(self.cx_(t), ys(p)) for t, p in zip(a["t"][::step], a["P_" + V.tracker][::step])], SUN, 1.4)
            self.text(x0 + 4, ly0 + 2, f"solar W:  available (dotted) · {V.tracker_short} (ochre) · P&O (grey)",
                      9.5, fill=INK2)
            self.text(x0 - 6, ly0 + 4, f"{pm:.1f}", 9, "end", mono=True, fill=INK2)
        else:
            self.text(x0 + 4, ly0 + 10, "no panels in this case", 10, fill=INK2)
        # events
        for t_ev, lab in V.events:
            if 0 < t_ev < T:
                self.line([(self.cx_(t_ev), y0 - 6), (self.cx_(t_ev), y1)], ADAPT, 1, dash=(2, 3))
                self.text(self.cx_(t_ev) + 3, y0 - 4, lab, 9, fill=ADAPT)
        for tt in range(0, int(T) + 1, 30):
            self.text(self.cx_(tt), y1 + 9, f"{tt}", 9, "middle", mono=True, fill=INK2)
        self.text(x1 + 4, y1 + 9, "s", 9, fill=INK2)
        self.runner = self.line([(x0, y0 - 8), (x0, y1 + 2)], INK, 1.6)

    # ------------------------------------------------------------ frame loop
    def _tick(self):
        if MENU["open"]:
            self._last = None
            self._job = self.cv.after(50, self._tick) if self.active else None
            return
        now = time.perf_counter()
        dt = 0.0 if self._last is None else min(0.1, now - self._last)
        self._last = now
        if self.view is not None and self.playing and self._rb is None:
            self.t += dt * self.speed
            if self.t >= self.T:
                self.t = 0.0
        if self.view is not None and self._rb is None:
            try:
                self.update(self.t, dt if self.playing else 0.0)
            except tk.TclError:
                pass
        spent = (time.perf_counter() - now) * 1000
        self._job = self.cv.after(max(10, int(FRAME_MS - spent)), self._tick) if self.active else None

    def update(self, t, dt):
        V = self.view
        if V is None:
            return
        s = V.sample(t)
        self._scrubbing = True
        self.scale.set(t)
        self._scrubbing = False
        self.t_lab.configure(text=tr(f"t = {t:6.1f} s  {self.speed:g}×"))
        self._upd_header(s)
        self._upd_orbit(s, t, dt)
        self._upd_wing(s, dt)
        if self.pv_ok:
            self._upd_pv(s)
        self._upd_mfac(s)
        self._gset(self.g_spd, s["V"], f"{s['V']:.1f}", f"stall {V.v_stall:.1f}")
        self._gset(self.g_bank, math.degrees(s["phi"]), f"{math.degrees(s['phi']):+.0f}°",
                   f"cmd {math.degrees(s['phi_c']):+.0f}°", cmd=math.degrees(s["phi_c"]))
        self._gset(self.g_thr, 100 * s["thr"], f"{100 * s['thr']:.0f} %", f"{s['p_load']:.0f} W load")
        if V.n_panels:
            ps = s.get("P_sel", 0.0)
            self._gset(self.g_sun, ps, f"{ps:.2f} W", f"avail {s['p_avail']:.2f} W")
        else:
            self._gset(self.g_sun, 0, "—", "no panels")
        self._gset(self.g_soc, 100 * s["soc"], f"{100 * s['soc']:.1f} %", f"{s['v_bat']:.2f} V")
        self.xy(self.runner, [(self.cx_(t), CH[1] - 8), (self.cx_(t), CH[3] + 2)])

    def _upd_header(self, s):
        V = self.view
        key, cap, fx, note = V.formula(s)
        self.cfg(self.fx_cap, text=cap)
        self.cfg(self.fx, exact, text=fx)
        self.cfg(self.fx_note, text=note)

    def _upd_orbit(self, s, t, dt):
        V = self.view
        cx, cy, m = self.ocx, self.ocy, self.mpx
        x0, y0, x1, y1 = ORB

        def P(n, e):
            return cx + e * m, cy - n * m
        # trails: last 40 s
        a, g = V.a, V.ghost
        i = V.index(t)
        j0 = max(0, i - 400)
        pts = [P(n, e) for n, e in zip(a["N"][j0:i + 1:4], a["E"][j0:i + 1:4])] + [P(s["N"], s["E"])]
        if len(pts) >= 2:
            self.xy(self.trail, pts)
        gp = [P(n, e) for n, e in zip(g["N"][j0:i + 1:4], g["E"][j0:i + 1:4])]
        if len(gp) >= 2:
            self.xy(self.ghost_trail, gp)
            gx, gy = gp[-1]
            self.xy(self.ghost_dot, [(gx - 3, gy - 3), (gx + 3, gy + 3)])
        # aircraft icon: planform, rotated by heading, squeezed by bank
        px, py = P(s["N"], s["E"])
        psi, phi = s["psi"], s["phi"]
        sp = 30 * max(abs(math.cos(phi)), 0.2)
        shape = [(0, -13), (sp / 2, 3), (sp / 2, 9), (3, 4), (0, 7), (-3, 4), (-sp / 2, 9), (-sp / 2, 3)]
        pts = rot([(px + x, py + y) for x, y in shape], psi, px, py)
        self.xy(self.icon, pts)
        self.xy(self.icon_mfac, [(px - 19, py - 19), (px + 19, py + 19)])
        self.cfg(self.icon_mfac, state="normal" if (V.adaptive and s["mf_active"]) else "hidden")
        # wind
        wn, we = s["wn"], s["we"]
        w = math.hypot(wn, we)
        ax, ay = x0 + 40, y0 + 52
        k = 5.0
        self.xy(self.wind_arrow, [(ax - we * k / 2, ay + wn * k / 2), (ax + we * k / 2, ay - wn * k / 2)])
        frm = (math.degrees(math.atan2(-we, -wn)) + 360) % 360
        self.cfg(self.wind_txt, text=f"{w:.1f} m/s from {frm:03.0f}°")
        for st in self.streaks:
            st[0] += we * m * dt * self.speed * 0.6
            st[1] -= wn * m * dt * self.speed * 0.6
            if not (x0 < st[0] < x1 and y0 + 10 < st[1] < y1):
                st[0] = x0 + 5 + (st[0] - x0) % (x1 - x0 - 10)
                st[1] = y0 + 15 + (st[1] - y0 - 10) % (y1 - y0 - 25)
            L = 2.2
            self.xy(st[2], [(st[0], st[1]), (st[0] + we * L, st[1] - wn * L)])
        # sun
        if V.n_panels or True:
            az, el = s["sun_az"], s["sun_el"]
            rr = (min(x1 - x0, y1 - y0) / 2) - 22
            sx, sy = cx + rr * math.sin(az), cy - rr * math.cos(az)
            self.xy(self.sun_c, [(sx - 8, sy - 8), (sx + 8, sy + 8)])
            self.xy(self.sun_rays, [(sx - 13 * math.sin(az) * 0, sy), (sx, sy)])
            self.xy(self.sun_txt, [(sx, sy + 18)])
            self.cfg(self.sun_txt, text=f"sun {math.degrees(el):.0f}°")
        # events and legends
        self.cfg(self.event_txt, text=tr(V.event_now(t)).upper())
        self.cfg(self.legend_ap, text=f"— {V.ap_short}" + ("  (ring: MFAC working)" if V.adaptive else ""))
        self.cfg(self.legend_gh, text=f"- - {V.ghost_short} (same wind)")
        self.cfg(self.xt_txt, text=f"radial error {s['xtrack']:+.1f} m")

    def _upd_wing(self, s, dt):
        V = self.view
        # panels: light and shadow
        if V.n_panels:
            lt = s["light"] / 1000.0
            shade = s.get("shade_p", [])
            for i, pnl in enumerate(self.panels):
                if "strips" in pnl:
                    f = min(shade[i] if i < len(shade) else 0.0, 1.0)
                    col = mix(mix(PAPER, SUN, 0.1 + 0.55 * min(max(lt, 0), 1.1)), mix(INK, PAPER, 0.55), f)
                    for item in pnl["strips"]:
                        self.cfg(item, fill=col)
                    continue
                self.cfg(pnl["cell"], fill=mix(PAPER, SUN, 0.1 + 0.55 * min(max(lt, 0), 1.1)))
                f = shade[i] if i < len(shade) else 0.0
                a, b = pnl["a"], pnl["b"]
                if f > 0.01:
                    w = (b[0] - a[0]) * min(f, 1.0)
                    xa = a[0] if pnl["y"] > 0 else b[0] - w
                    self.xy(pnl["shade"], [(xa, a[1]), (xa + w, b[1])])
                    self.cfg(pnl["shade"], state="normal")
                else:
                    self.cfg(pnl["shade"], state="hidden")
        # battery fill
        (ax, ay), (bx, by) = self.bat_box
        top = by - (by - ay) * min(max(s["soc"], 0), 1)
        self.xy(self.bat_fill, [(ax + 1, top), (bx - 1, by - 1)])
        # elevons: fill by deflection
        for i, surf in enumerate(self.elevons):
            d = math.degrees(s["de"] + (s["da"] if i == 1 else -s["da"]))
            self.cfg(surf, fill=mix(PAPER, ADAPT if d > 0 else INK, min(abs(d) / 20, 1) * 0.6))
        # prop
        mx, my = self.p_mot[0], self.prop_y
        self.prop_a = getattr(self, "prop_a", 0.0) + dt * self.speed * min(s["rpm"], 2000) / 60 * 2 * math.pi * 0.5
        L = 40 * abs(math.cos(self.prop_a))
        self.xy(self.prop, [(mx - L, my), (mx + L, my)])
        # flows
        self.flow_ph = (self.flow_ph + dt * 60) % 12
        if self.w_sun is not None:
            ps = s.get("P_sel", 0.0)
            self.cfg(self.w_sun, dashoffset=int(-self.flow_ph * min(ps / max(V.p_stc, 0.1) * 2, 2) * self.s * 4),
                     width=max(1, (1 + 3 * min(ps / max(V.p_stc, 0.1), 1)) * self.s))
        self.cfg(self.w_mot, dashoffset=int(self.flow_ph * min(s["p_load"] / 30, 3) * self.s * 4))
        # callout values
        if self.co_pan:
            self.cfg(self.co_pan[1], text=f"{V.n_panels} x {V.panel_name}")
            self.cfg(self.co_pan[2], text=f"{s['light']:.0f} W/m²  shade {100 * s['shade']:.0f} %")
        if self.co_mppt:
            vop = s.get("V_sel", 0.0)
            d = s["v_bat"] / vop if vop > 1 else 0
            if V.boost:
                d = max(0.0, 1 - vop / s["v_bat"])
            self.cfg(self.co_mppt[1], text=f"V_pv {vop:5.2f} V  d = {d:.2f}")
            self.cfg(self.co_mppt[2], text=f"I_chg {s.get('P_sel', 0) * V.v['mppt_eff'] / s['v_bat']:.3f} A")
        self.cfg(self.co_bat[1], text=f"{s['v_bat']:.2f} V  SoC {100 * s['soc']:.1f} %")
        self.cfg(self.co_bat[2], text=f"I {s['p_load'] / s['v_bat']:+.2f} A out")
        self.cfg(self.co_fc[1], text=f"LOITER · L1 {s['l1_mode']}")
        self.cfg(self.co_fc[2], text=V.ap_short)
        self.cfg(self.co_mot[1], text=f"{s['rpm']:5.0f} rpm  {s['i_motor']:.1f} A")
        self.cfg(self.co_mot[2], text=f"thr {100 * s['thr']:.0f} %  {s['p_motor']:.1f} W")
        self.cfg(self.co_elv[1], text=f"L {math.degrees(s['de'] - s['da']):+5.1f}°  R {math.degrees(s['de'] + s['da']):+5.1f}°")

    def _upd_pv(self, s):
        V = self.view
        x0, y0, x1, y1 = PVB
        Vc, Pc, lo, hi = s["curve"]
        pts = [(self.pvx(v_), self.pvy(p_)) for v_, p_ in zip(Vc, Pc) if v_ >= 0]
        if len(pts) >= 2:
            self.xy(self.pv_curve, pts)
        xl = self.pvx(lo)
        self.xy(self.pv_block, [(x0 + 30, y0 + 16), (xl, y1 - 24)])
        self.xy(self.pv_block_t, [(x0 + 36, y1 - 36)])
        self.cfg(self.pv_block_t, text="" if V.boost else f"< {lo:.1f} V: buck\ncannot charge 3S")

        def p_at(v_):
            if v_ >= Vc[0]:
                return 0.0
            for k in range(1, len(Vc)):
                if Vc[k] <= v_:
                    f = (v_ - Vc[k]) / max(Vc[k - 1] - Vc[k], 1e-9)
                    return Pc[k] + (Pc[k - 1] - Pc[k]) * f
            return 0.0
        pop, phase, best = s["pop"]
        for (body, tail), vv in zip(self.belugas, pop):
            bx, by = self.pvx(vv), self.pvy(p_at(vv)) - 6
            self.xy(body, [(bx - 7, by - 4), (bx + 7, by + 4)])
            self.xy(tail, [(bx - 6, by), (bx - 12, by - 4), (bx - 12, by + 4)])
            st = "normal" if phase == "search" else "hidden"
            self.cfg(body, state=st)
            self.cfg(tail, state=st)
        vs = s.get("V_sel", best)
        bx, by = self.pvx(vs), self.pvy(p_at(vs))
        self.xy(self.pv_best, [(bx - 4, by - 4), (bx + 4, by + 4)])
        vpo = s.get("V_P&O", 0.0)
        qx, qy = self.pvx(vpo), self.pvy(p_at(vpo))
        self.xy(self.pv_po, [(qx - 4, qy - 4), (qx + 4, qy + 4)])
        # global maximum in the buck window
        k = max((k for k in range(len(Vc)) if Vc[k] >= lo), key=lambda k: Pc[k], default=None)
        if k is not None:
            gx = self.pvx(Vc[k])
            self.xy(self.pv_gmp, [(gx, self.pvy(Pc[k])), (gx, y1 - 24)])
        npk = s["n_peaks"]
        self.cfg(self.pv_txt, text=f"P = {s.get('P_sel', 0):.2f} of {s['p_avail']:.2f} W\n"
                                   f"{npk} peak{'s' if npk != 1 else ''} on the curve")
        self.cfg(self.pv_phase, text=("HBWO: searching" if phase == "search" else "HBWO: holding") if
                 V.tracker.startswith(("HBWO", "BWO", "PSO")) else V.tracker_short,
                 fill=SUN if phase == "search" else INK)

    def _upd_mfac(self, s):
        V = self.view
        for k, (bar, y, lim, mid, hw) in self.mf_bars.items():
            u = s.get("u_" + k, 0.0)
            w = hw * max(-1, min(1, u / lim))
            self.xy(bar, [(mid + min(0, w), y - 6), (mid + max(0, w), y + 6)])
        if V.adaptive:
            self.cfg(self.mf_txt, text=f"φ̂₃ roll {s['phi3_roll']:.2f}   φ̂₃ TECS1 {s['phi3_t1']:.2f}   "
                                       f"mass {1000 * s['mass']:.0f} g")
        else:
            self.cfg(self.mf_txt, text=f"mass {1000 * s['mass']:.0f} g")
