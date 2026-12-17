"""Stabilisation page: the fuzzy pilot of the bachelor coursework flying the wing in the vertical plane.

Side view with the horizon, the flight path and the body axis; the Mamdani chain live (fuzzification of the
four inputs, the rules that fire, aggregation and the centroid); instruments; comparison; chart.
Same drawing frame (1600 x 900 virtual px) and primitives as the loiter animation.
"""
import json
import math
import threading
import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from .ui_anim import AnimPage, SPEEDS, FRAME_MS, rot, option_menu
from .i18n import tr, exact
from .tiles import TiledCanvas
from .style import PAPER, INK, INK2, RULE, FAINT, SUN, ADAPT, GHOST, GOOD, BAD, SANS, MONO, mix
from . import stab

SIDE = (24, 132, 700, 560)
FUZ = (730, 132, 1180, 560)
RUL = (1205, 132, 1580, 330)
OUTB = (1205, 360, 1580, 560)
CMP = (1010, 586, 1580, 752)
CH = (70, 786, 1560, 866)
COLS = {stab.CONTROLLERS[0]: GHOST, stab.CONTROLLERS[1]: ADAPT, stab.CONTROLLERS[2]: SUN}
FX = [
    ("MAMDANI · 1  FUZZIFICATION", "μ(x) = exp( −(x − c)² / 2σ² )", "Gauss terms of the coursework (gaussmf / gauss2mf)"),
    ("MAMDANI · 2  RULE STRENGTH (AND = min)", "w_k = min( μ_α , μ_γ , μ_vz , μ_d )", ""),
    ("MAMDANI · 3  IMPLICATION AND AGGREGATION", "μ_out(y) = max_k  min( w_k , μ_k(y) )", ""),
    ("MAMDANI · 4  CENTROID", "y* = Σ y · μ_out(y)  /  Σ μ_out(y)", ""),
]
IN_NAMES = ["angle of attack α, deg", "path to the horizon γ, deg", "vertical speed, m/s", "disturbance, points"]
OUT_NAMES = ["pitch correction Δθ, deg", "rate of change, deg/s"]

# Side profile, mm: d back from the nose, y up from the pod centre line. Traced from the CAD side view of the
# Rainbow with the 3D-printed pod (pod 291 mm with the motor, 97 mm tall; winglet 367 mm from the nose).
POD_OUT = [(158.5, 47.5), (101.9, 48.3), (67.9, 45.3), (41.5, 35.1), (20.8, 18.1), (5.7, -4.5), (0.8, -23.4),
           (3.0, -40.4), (11.3, -47.2), (41.5, -48.3), (158.5, -47.5)]
NOSE_EDGE = [(117, 47.9), (79.2, 41.5), (56.6, 29.4), (41.5, 10.6), (32.1, -12.1), (30.9, -25.3), (34.0, -40.4),
             (45.3, -47.9)]
POD_SIDE = NOSE_EDGE + [(158.5, -47.5), (158.5, 47.5)]
CONE = [(158.5, 47.5), (272, 30.2), (272, -19.8), (158.5, -47.5)]
MOTOR = [(272, 17), (291, 17), (291, -7), (272, -7)]
AIRFOIL = [(33.2, -17.7), (41.5, -10.2), (60.4, -3.4), (86.8, 2.3), (117, 4.2), (154.7, 1.9), (192.5, -3.0),
           (222.6, -10.0), (245, -18.5), (245, -20.0), (192.5, -22.5), (117, -22.6), (60.4, -22.6),
           (41.5, -21.5)]
SERVO = [(139, 15), (163, 15), (163, 1), (139, 1)]
FIN = [(198, -19.6), (247, 15.5), (361.5, 44.5), (348, 0), (366.8, -24.5), (202, -24.5)]
PROP_D, PROP_Y = 293, 5
CG = (110, -8)
PROFILE = [(CONE, mix(INK, PAPER, 0.42), 1.1), (POD_OUT, mix(INK, PAPER, 0.18), 1.3),
           (POD_SIDE, mix(INK, PAPER, 0.5), None), (MOTOR, INK, 1), (SERVO, mix(INK, PAPER, 0.85), 1),
           (AIRFOIL, mix(INK, PAPER, 0.85), 1.2), (FIN, mix(INK, PAPER, 0.8), 1.3)]
PX_M = 5.0          # side view, px per metre


class StabPage(AnimPage):
    def __init__(self, parent, app):          # noqa: D401  (own bar: scenario and controller menus)
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="bottom", fill="x")
        bar2 = ttk.Frame(self.frame, padding=(6, 4, 6, 0))
        bar2.pack(side="bottom", fill="x")
        self.play_btn = ttk.Button(bar, text=tr("Pause"), width=7, command=self.toggle)
        self.play_btn.pack(side="left")
        ttk.Button(bar, text=tr("Restart"), command=self.restart).pack(side="left", padx=4)
        ttk.Label(bar2, text=tr("Scenario")).pack(side="left", padx=(0, 4))
        self.scen_sel, self.ctrl_sel = stab.SCENARIOS[0][0], stab.CONTROLLERS[0]
        om, self.scen_var = option_menu(bar2, [x[0] for x in stab.SCENARIOS], self.scen_sel,
                                        lambda o: self._sel_changed(scen=o), 30)
        om.pack(side="left")
        ttk.Label(bar2, text=tr("Shown")).pack(side="left", padx=(10, 2))
        om, self.ctrl_var = option_menu(bar2, stab.CONTROLLERS, self.ctrl_sel, lambda o: self._sel_changed(ctrl=o), 24)
        om.pack(side="left")
        ttk.Label(bar, text=tr("Speed")).pack(side="left", padx=(10, 2))
        for sp in SPEEDS[:4]:
            ttk.Button(bar, text=f"{sp:g}×", width=4, command=lambda s=sp: self.set_speed(s)).pack(side="left")
        self.scale = ttk.Scale(bar, from_=0, to=30, orient="horizontal", command=self._scrub)
        self.t_lab = ttk.Label(bar, text="", width=16, font=(MONO, 11))
        self.t_lab.pack(side="right")
        self.scale.pack(side="left", fill="x", expand=True, padx=8)
        self.cv = TiledCanvas(self.frame, rows=3, cols=4, background=PAPER)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self._later_rebuild())
        self.fonts = {}
        self.t, self.speed, self.playing = 0.0, 1.0, True
        self.active = False
        self._job = self._rb = None
        self._last = None
        self.view = None
        self._scrubbing = False
        self.s, self.ox, self.oy = 1.0, 0.0, 0.0
        self.res = None
        self.res_key = None
        self.busy = False
        self._cache = {}

    # ------------------------------------------------------------ data
    def _sel_changed(self, scen=None, ctrl=None):
        self.scen_sel, self.ctrl_sel = scen or self.scen_sel, ctrl or self.ctrl_sel
        self.scen_var.set(tr(self.scen_sel))
        self.ctrl_var.set(tr(self.ctrl_sel))
        self._later_rebuild()

    def refresh(self):
        key = json.dumps(self.app.params.values(), sort_keys=True, default=str)
        if key != self.res_key and not self.busy:
            self.res_key = key
            self.busy = True
            v = self.app.params.values()
            box = {}

            def work():
                try:
                    box["res"] = stab.run_all(v)
                except Exception as e:  # noqa: BLE001
                    import traceback
                    box["err"] = traceback.format_exc()
                    print(box["err"])
            th = threading.Thread(target=work, daemon=True)
            th.start()

            def poll():
                if not self.frame.winfo_exists():      # the window was rebuilt in the other language
                    return
                if th.is_alive():
                    self.cv.after(80, poll)
                    return
                self.busy = False
                if "res" in box:
                    self.res = box["res"]
                    self.app.stab_res = self.res
                self._later_rebuild()
            poll()
        super().refresh()

    def _pick(self):
        if self.res is None:
            return None
        si = [s[0] for s in stab.SCENARIOS].index(self.scen_sel)
        c = self.ctrl_sel
        return si, c

    def sample(self, a, t):
        x = min(max(t * 20.0, 0.0), len(a["t"]) - 1.001)
        i = int(x)
        f = x - i
        s = {k: float(a[k][i] + (a[k][i + 1] - a[k][i]) * f) for k in ("x", "h", "V", "gam", "theta", "alpha", "q",
                                                                      "de", "vz", "w_up", "u1", "u2", "q_dem",
                                                                      "in_a", "in_g", "in_vz")}
        j = int(round(x))
        s["j"] = j
        s["mu"], s["fire"], s["agg"] = a["mu"][j], a["fire"][j], a["agg"][j]
        return s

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
        pick = self._pick()
        if pick is None:
            self.view = None
            cv.create_text(w / 2, h / 2, text=tr("Calculating the stabilisation runs…"), fill=INK2, font=(SANS, 16))
            return
        self.si, self.ctrl = pick
        self.scen = stab.SCENARIOS[self.si]
        self.runs = {c: self.res["runs"][(self.si, c)] for c in stab.CONTROLLERS}
        self.a, self.summ = self.runs[self.ctrl]
        self.fis = self.res["systems"][self.ctrl]
        self.view = True
        self.T = float(self.a["t"][-1])
        self.scale.configure(to=self.T)
        self._header()
        self._side()
        self._fuzz()
        self._rules()
        self._outs()
        self._instr()
        self._compare()
        self._chart()
        self.text(800, 893, "Fuzzy pilot: bachelor coursework СРС1 ИСУТП (Mamdani, 4 inputs, 2 outputs, terms from An-2 "
                  "pilots) flying the Rainbow wing, motor at cruise throttle · ArduPilot FBWA: trim pitch held by the "
                  "same rate loop · rate scale and turbulence σ are assumptions (Parameters)", 9.5, "middle", fill=INK2)
        self.update(self.t, 0.0)

    def _header(self):
        self.text(24, 26, "PITCH STABILISATION  ·  FUZZY PILOT (BACHELOR СРС1)", 15, bold=True)
        self.text(24, 50, f"{self.scen[0]} — {self.scen[5]}", 11.5, fill=INK2)
        self.fx_cap = self.text(1000, 26, "", 11, "middle", bold=True, fill=INK2)
        self.fx = self.text(1000, 62, "", 23, "middle", serif=True, italic=True)
        self.fx_note = self.text(1000, 96, "", 11, "middle", mono=True, fill=INK2)
        self.line([(24, 112), (1580, 112)], RULE, 1)

    # ---------------------------------------------------------------- side view
    def _side(self):
        x0, y0, x1, y1 = SIDE
        self.frame_box(SIDE, "SIDE VIEW, VERTICAL PLANE", f"{PX_M:g} px = 1 m · plane fixed, world moves")
        self.pcx, self.pcy = x0 + 430, (y0 + y1) / 2 + 10
        self.grid_h = [self.line([(x0, 0), (x1, 0)], FAINT, 1) for _ in range(20)]
        self.grid_hl = [self.text(x0 + 4, 0, "", 9, mono=True, fill=INK2) for _ in range(20)]
        self.grid_v = [self.line([(0, y0 + 6), (0, y1)], FAINT, 1) for _ in range(16)]
        self.h0_line = self.line([(x0, 0), (x1, 0)], INK2, 1.2, dash=(6, 4))
        self.h0_lab = self.text(x0 + 6, 0, "start altitude", 9.5, fill=INK2)
        self.gusts = [self.line([(0, 0), (0, 0)], mix(ADAPT, PAPER, 0.45), 1.2, arrow="last") for _ in range(10)]
        self.trails = {}
        for c in stab.CONTROLLERS:
            if c != self.ctrl:
                self.trails[c] = self.line([(0, 0), (0, 0)], COLS[c], 1.2, dash=(3, 3))
        self.trail = self.line([(0, 0), (0, 0)], INK, 2.0)
        self.ghost_pts = {c: self.oval(0, 0, 3, fill=COLS[c], outline="") for c in self.trails}
        # aircraft: side profile of the Rainbow with the 3D-printed pod (traced from the CAD side view)
        self.plane_items = [(self.poly([(0, 0), (1, 0), (1, 1)], fill=f, outline=INK if w else "", width=w or 1), pts)
                            for pts, f, w in PROFILE]
        self.nose_edge = self.line([(0, 0), (1, 1)], INK, 0.9)
        self.propl = self.line([(0, 0), (0, 0)], INK, 2.5)
        self.body_ax = self.line([(0, 0), (0, 0)], INK2, 1, dash=(5, 3))
        self.vel = self.line([(0, 0), (0, 0)], INK, 2, arrow="last")
        self.hor = self.line([(0, 0), (0, 0)], INK2, 1)
        self.arc_g = self.cv.create_arc(0, 0, 1, 1, style="arc", outline=SUN, width=max(1, 2 * self.s))
        self.arc_a = self.cv.create_arc(0, 0, 1, 1, style="arc", outline=ADAPT, width=max(1, 2 * self.s))
        self.lab_g = self.text(0, 0, "", 11, mono=True, fill=SUN, bold=True)
        self.lab_a = self.text(0, 0, "", 11, mono=True, fill=ADAPT, bold=True)
        self.lab_t = self.text(0, 0, "", 11, mono=True, bold=True)
        self.rect(x0 + 60, y1 - 64, x0 + 330, y1 - 12, fill=PAPER, outline=RULE, width=1)
        self.text(x0 + 68, y1 - 54, "- - body axis (θ)    → flight path (γ)", 10, fill=INK2)
        self.text(x0 + 68, y1 - 38, "γ: path to the horizon   α: path to body", 10, fill=INK2)
        others = [c for c in stab.CONTROLLERS if c != self.ctrl]
        self.text(x0 + 68, y1 - 22, "ghosts: " + "; ".join(stab.SHORT_C[c] for c in others), 10, fill=INK2)
        self.ev_lab = self.text((x0 + x1) / 2, y0 + 20, "", 12, "middle", bold=True, fill=ADAPT)

    def _upd_side(self, s, t):
        x0, y0, x1, y1 = SIDE
        a = self.a
        cx, cy = self.pcx, self.pcy
        X = lambda xx: cx + (xx - s["x"]) * PX_M          # noqa: E731
        Y = lambda hh: cy - (hh - s["h"]) * PX_M          # noqa: E731
        h0 = float(a["h"][0])
        # altitude grid every 5 m
        base = math.floor((s["h"] - 40) / 5) * 5
        for k, (ln, lb) in enumerate(zip(self.grid_h, self.grid_hl)):
            hh = base + 5 * k
            y = Y(hh)
            if y0 + 4 < y < y1 - 4:
                self.xy(ln, [(x0, y), (x1, y)])
                self.xy(lb, [(x0 + 4, y - 7)])
                self.cfg(lb, text=f"{hh - h0:+.0f} m", state="normal")
                self.cfg(ln, state="normal")
            else:
                self.cfg(ln, state="hidden")
                self.cfg(lb, state="hidden")
        base = math.floor((s["x"] - 100) / 10) * 10
        for k, ln in enumerate(self.grid_v):
            xx = X(base + 10 * k)
            if x0 < xx < x1:
                self.xy(ln, [(xx, y0 + 6), (xx, y1)])
                self.cfg(ln, state="normal")
            else:
                self.cfg(ln, state="hidden")
        y = Y(h0)
        if y0 < y < y1:
            self.xy(self.h0_line, [(x0, y), (x1, y)])
            self.xy(self.h0_lab, [(x0 + 60, y - 8)])
            self.cfg(self.h0_line, state="normal")
            self.cfg(self.h0_lab, state="normal")
        else:
            self.cfg(self.h0_line, state="hidden")
            self.cfg(self.h0_lab, state="hidden")
        # trails (last 6 s)
        j = s["j"]
        j0 = max(0, j - 120)
        pts = [(X(a["x"][k]), Y(a["h"][k])) for k in range(j0, j + 1, 2)] + [(cx, cy)]
        self.xy(self.trail, [(min(max(px, x0), x1), min(max(py, y0 + 4), y1)) for px, py in pts])
        for c, ln in self.trails.items():
            b = self.runs[c][0]
            gp = [(X(b["x"][k]), Y(b["h"][k])) for k in range(j0, j + 1, 2)]
            gp = [(min(max(px, x0), x1), min(max(py, y0 + 4), y1)) for px, py in gp]
            if len(gp) > 1:
                self.xy(ln, gp)
                self.xy(self.ghost_pts[c], [(gp[-1][0] - 3, gp[-1][1] - 3), (gp[-1][0] + 3, gp[-1][1] + 3)])
        # gust arrows
        w = s["w_up"]
        for k, ln in enumerate(self.gusts):
            gx = x0 + 40 + k * 64 + (t * 25) % 64
            gy = y0 + 70 + (k % 3) * 120
            L = max(-60, min(60, w * 14))
            if abs(L) > 3 and gx < x1 - 10:
                self.xy(ln, [(gx, gy + L / 2), (gx, gy - L / 2)])
                self.cfg(ln, state="normal")
            else:
                self.cfg(ln, state="hidden")
        # aircraft
        th = math.radians(s["theta"])
        k = 0.62                                    # px per mm

        def tr(pp):
            c_, s_ = math.cos(-th), math.sin(-th)
            pp = [((CG[0] - d) * k, -(y - CG[1]) * k) for d, y in pp]      # nose to the right
            return [(cx + px * c_ - py * s_, cy + px * s_ + py * c_) for px, py in pp]
        for item, pts in self.plane_items:
            self.xy(item, tr(pts))
        self.xy(self.nose_edge, tr(NOSE_EDGE))
        r = 64.5 if int(t * 30) % 2 else 30
        self.xy(self.propl, tr([(PROP_D, PROP_Y - r), (PROP_D, PROP_Y + r)]))
        L = 150
        self.xy(self.body_ax, [(cx - L * math.cos(th), cy + L * math.sin(th)), (cx + L * math.cos(th), cy - L * math.sin(th))])
        g = math.radians(s["gam"])
        Lv = 110
        self.xy(self.vel, [(cx, cy), (cx + Lv * math.cos(g), cy - Lv * math.sin(g))])
        self.xy(self.hor, [(cx, cy), (cx + 150, cy)])
        r1, r2 = 92, 128
        self.cv.coords(self.arc_g, self.X(cx - r1), self.Y(cy - r1), self.X(cx + r1), self.Y(cy + r1))
        self.cfg(self.arc_g, start=0, extent=round(s["gam"], 1))
        self.cv.coords(self.arc_a, self.X(cx - r2), self.Y(cy - r2), self.X(cx + r2), self.Y(cy + r2))
        self.cfg(self.arc_a, start=round(s["gam"], 1), extent=round(s["theta"] - s["gam"], 1))
        self.xy(self.lab_g, [(cx + r1 + 8, cy - 12 - max(s["gam"], 0) * 1.5)])
        self.cfg(self.lab_g, text=f"γ {s['gam']:+.1f}°")
        self.xy(self.lab_a, [(cx + r2 + 8, cy - 30 - max(s["theta"], 0) * 2)])
        self.cfg(self.lab_a, text=f"α {s['alpha']:+.1f}°")
        self.xy(self.lab_t, [(cx - 200, cy + 76)])
        self.cfg(self.lab_t, text=f"θ {s['theta']:+.1f}°   V {s['V']:.1f} m/s   vz {s['vz']:+.1f} m/s")
        ev = ""
        if self.scen[4] and 5.0 <= t <= 7.5:
            ev = f"{'UP' if self.scen[4] > 0 else 'DOWN'}-GUST {abs(self.scen[4]):.0f} m/s"
        elif s["alpha"] > self.summ["alpha_stall"]:
            ev = "STALL: α ABOVE THE STALL ANGLE"
        elif t < 1.5 and self.scen[2] is not None:
            ev = "START: THE REPORT'S INPUTS"
        self.cfg(self.ev_lab, text=ev)

    # ---------------------------------------------------------------- fuzzification
    def _fuzz(self):
        x0, y0, x1, y1 = FUZ
        self.frame_box(FUZ, "1 · FUZZIFICATION", "terms of the .fis shown")
        self.fz = []
        if self.fis is None:
            self.text((x0 + x1) / 2, (y0 + y1) / 2, "ArduPilot FBWA: no fuzzy system,\nthe trim pitch is held",
                      13, "middle", fill=INK2)
            return
        hgt = (y1 - y0 - 20) / 4
        for i, var in enumerate(self.fis.inputs):
            ty = y0 + 14 + i * hgt
            by = ty + hgt - 26
            lo, hi = var.range
            px = lambda xx, lo=lo, hi=hi: x0 + 34 + (x1 - x0 - 44) * (xx - lo) / (hi - lo)   # noqa: E731
            py = lambda m, ty=ty, by=by: by - (by - ty - 16) * m                              # noqa: E731
            self.text(x0, ty + 4, IN_NAMES[i], 10.5, bold=True)
            val = self.text(x1, ty + 4, "", 10.5, "end", mono=True)
            self.line([(px(lo), by), (px(hi), by)], INK, 1)
            for tv in np.linspace(lo, hi, 5):
                self.text(px(tv), by + 9, f"{tv:g}", 8.5, "middle", mono=True, fill=INK2)
            grid = np.linspace(lo, hi, 121)
            curves, labs = [], []
            for lab, kind, p in var.mfs:
                from .fuzzy import mf_value
                m = mf_value(kind, p, grid)
                curves.append(self.line([(px(g), py(mm)) for g, mm in zip(grid, m)], INK2, 1.1))
                pk = grid[int(np.argmax(m))] if kind == "gaussmf" else (p[1] + p[3]) / 2
                pk = min(max(pk, lo + 0.06 * (hi - lo)), hi - 0.06 * (hi - lo))
                labs.append(self.text(px(pk), ty + 18, lab, 9, "middle", mono=True, fill=INK2))
            mark = self.line([(px(lo), ty + 12), (px(lo), by)], ADAPT, 1.6)
            self.fz.append(dict(px=px, py=py, ty=ty, by=by, val=val, curves=curves, labs=labs, mark=mark, var=var))

    def _upd_fuzz(self, s):
        if not self.fz or s["mu"] is None:
            return
        xs = [s["in_a"], s["in_g"], s["in_vz"], float(self.scen[3])]
        units = ["°", "°", " m/s", ""]
        for i, d in enumerate(self.fz):
            lo, hi = d["var"].range
            xv = min(max(xs[i], lo), hi)
            X = d["px"](xv)
            self.xy(d["mark"], [(X, d["ty"] + 12), (X, d["by"])])
            mu = s["mu"][i]
            best = int(np.argmax(mu))
            self.cfg(d["val"], text=f"{xs[i]:+.1f}{units[i]} → {d['var'].mfs[best][0]} {mu[best]:.2f}")
            for k, (c, lb) in enumerate(zip(d["curves"], d["labs"])):
                on = mu[k] > 0.05
                self.cfg(c, fill=ADAPT if k == best else (INK if on else mix(INK2, PAPER, 0.4)),
                         width=max(1, (2.2 if on else 1.0) * self.s))
                self.cfg(lb, text=f"{d['var'].mfs[k][0]} {mu[k]:.2f}" if on else d["var"].mfs[k][0],
                         fill=INK if on else INK2)

    # ---------------------------------------------------------------- rules
    def _rules(self):
        x0, y0, x1, y1 = RUL
        sub = ""
        if self.fis is not None:
            au = self.res["audit"][self.ctrl]
            sub = f"{au['n_rules']} rules, {au['total'] - len(au['missing'])}/{au['total']} cases covered"
        self.frame_box(RUL, "2 · RULES FIRING", sub)
        self.rl = []
        self._rl_off = False
        for k in range(6):
            y = y0 + 20 + k * 29
            t1 = self.text(x0, y, "", 9.5, mono=True)
            t2 = self.text(x0, y + 12, "", 9.5, mono=True, fill=INK2)
            bar = self.rect(x1 - 60, y - 5, x1 - 60, y + 5, fill=ADAPT, outline="")
            w = self.text(x1, y + 12, "", 9.5, "end", mono=True)
            self.rl.append((t1, t2, bar, w))

    def _upd_rules(self, s):
        x0, y0, x1, y1 = RUL
        if self.fis is None:
            if not self._rl_off:
                self.cfg(self.rl[0][0], text="no rules: ArduPilot FBWA holds")
                self.cfg(self.rl[0][1], text=f"θ = trim {self.summ['alpha_trim']:.1f}° (stick centred)")
                for _t1, _t2, bar, _w in self.rl:
                    self.cfg(bar, state="hidden")
                self._rl_off = True
            return
        fire = s["fire"] or []
        ins = [v.labels() for v in self.fis.inputs]
        outs = [o.labels() for o in self.fis.outputs]
        for k, (t1, t2, bar, w) in enumerate(self.rl):
            if k < len(fire):
                ri, wv = fire[k]
                a, c, _w, _k = self.fis.rules[ri]
                self.cfg(t1, text=f"#{ri + 1:<3} IF α {ins[0][a[0] - 1]:<2} γ {ins[1][a[1] - 1]:<2} "
                                  f"vz {ins[2][a[2] - 1]:<2} d {ins[3][a[3] - 1]}")
                self.cfg(t2, text=f"     THEN Δθ {outs[0][c[0] - 1]:<2}  rate {outs[1][c[1] - 1]}")
                y = y0 + 20 + k * 29
                self.cv.coords(bar, self.X(x1 - 60), self.Y(y - 5), self.X(x1 - 60 + 60 * wv), self.Y(y + 5))
                self.cfg(w, text=f"w {wv:.2f}")
            else:
                self.cfg(t1, text="" if k else "no rule fires: the toolbox returns 0")
                self.cfg(t2, text="")
                self.cv.coords(bar, 0, 0, 0, 0)
                self.cfg(w, text="")

    # ---------------------------------------------------------------- outputs
    def _outs(self):
        x0, y0, x1, y1 = OUTB
        self.frame_box(OUTB, "3 · 4  AGGREGATION AND CENTROID", "")
        self.ob = []
        if self.fis is None:
            return
        hgt = (y1 - y0 - 10) / 2
        from .fuzzy import mf_value
        for i, var in enumerate(self.fis.outputs):
            ty = y0 + 12 + i * hgt
            by = ty + hgt - 24
            lo, hi = var.range
            px = lambda xx, lo=lo, hi=hi: x0 + 6 + (x1 - x0 - 12) * (xx - lo) / (hi - lo)      # noqa: E731
            py = lambda m, ty=ty, by=by: by - (by - ty - 16) * m                                # noqa: E731
            self.text(x0, ty + 4, OUT_NAMES[i], 10.5, bold=True)
            val = self.text(x1, ty + 4, "", 11, "end", mono=True, bold=True)
            grid = np.linspace(lo, hi, 101)
            for lab, kind, p in var.mfs:
                m = mf_value(kind, p, grid)
                self.line([(px(g), py(mm)) for g, mm in zip(grid, m)], mix(INK2, PAPER, 0.45), 1)
            self.line([(px(lo), by), (px(hi), by)], INK, 1)
            for tv in np.linspace(lo, hi, 5):
                self.text(px(tv), by + 9, f"{tv:g}", 8.5, "middle", mono=True, fill=INK2)
            fillp = self.poly([(0, 0), (1, 0), (1, 1)], fill=mix(ADAPT, PAPER, 0.55), outline=ADAPT, width=1.2)
            cl = self.line([(0, ty), (0, by)], INK, 2)
            self.ob.append(dict(px=px, py=py, ty=ty, by=by, val=val, fill=fillp, cl=cl, grid=grid[::2], lo=lo, hi=hi))

    def _upd_outs(self, s):
        if not self.ob or s["agg"] is None:
            return
        for i, d in enumerate(self.ob):
            agg = s["agg"][i]
            pts = [(d["px"](d["lo"]), d["by"])] + [(d["px"](g), d["py"](m)) for g, m in zip(d["grid"], agg)] + \
                  [(d["px"](d["hi"]), d["by"])]
            self.xy(d["fill"], pts)
            u = s["u1"] if i == 0 else s["u2"]
            self.xy(d["cl"], [(d["px"](u), d["ty"] + 12), (d["px"](u), d["by"])])
            self.cfg(d["val"], text=f"y* = {u:+.2f}")

    # ---------------------------------------------------------------- instruments
    def _instr(self):
        self.line([(24, 578), (990, 578)], INK, 1.6)
        self.text(24, 567, "INSTRUMENTS", 11.5, bold=True)
        self.text(990, 567, "red dashed needle = command", 10, "end", fill=INK2)
        # attitude indicator (pitch only)
        self.ai = (40, 604, 200, 718)
        x0, y0, x1, y1 = self.ai
        self.ai_ground = self.poly([(x0, y1), (x1, y1), (x1, y0), (x0, y0)], fill=mix(SUN, PAPER, 0.55), outline="")
        self.ai_lines = [self.line([(0, 0), (0, 0)], INK2, 1) for _ in range(7)]
        self.ai_labs = [self.text(0, 0, "", 8.5, mono=True, fill=INK2) for _ in range(7)]
        self.rect(x0, y0, x1, y1, outline=INK, width=2)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.line([(cx - 44, cy), (cx - 14, cy), (cx - 8, cy + 8), (cx, cy), (cx + 8, cy + 8), (cx + 14, cy),
                   (cx + 44, cy)], INK, 3)
        self.text(cx, y0 - 12, "ATTITUDE (PITCH)", 10, "middle", bold=True, fill=INK2)
        self.ai_val = self.text(cx, y1 + 15, "", 13, "middle", mono=True, bold=True)
        r = 48
        self.g_gam = self._gauge(330, 662, r, -30, 30, 15, "PATH γ", "deg")
        self.g_alpha = self._gauge(500, 662, r, -10, 20, 5, "ANGLE OF ATTACK", "deg",
                                   marks=[(self.summ["alpha_stall"], "stall", ADAPT),
                                          (self.summ["alpha_trim"], "", INK2)])
        self.g_spd = self._gauge(670, 662, r, 0, 20, 4, "AIRSPEED", "m/s", marks=[(12.0, "", INK2)])
        self.g_de = self._gauge(840, 662, r, -15, 15, 5, "ELEVATOR", "deg", col=ADAPT)

    def _upd_instr(self, s):
        x0, y0, x1, y1 = self.ai
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        k = 3.0                                    # px per degree
        yh = cy + s["theta"] * k
        yh_c = min(max(yh, y0), y1)
        self.xy(self.ai_ground, [(x0, y1), (x1, y1), (x1, yh_c), (x0, yh_c)])
        for i, (ln, lb) in enumerate(zip(self.ai_lines, self.ai_labs)):
            d = (i - 3) * 10
            y = yh - d * k
            if y0 + 3 < y < y1 - 3:
                w = 30 if d else 80
                self.xy(ln, [(cx - w, y), (cx + w, y)])
                self.xy(lb, [(cx + w + 4, y)])
                self.cfg(lb, text=f"{d:+d}" if d else "")
                self.cfg(ln, state="normal")
                self.cfg(lb, state="normal")
            else:
                self.cfg(ln, state="hidden")
                self.cfg(lb, state="hidden")
        self.cfg(self.ai_val, text=f"θ {s['theta']:+.1f}°")
        self._gset(self.g_gam, s["gam"], f"{s['gam']:+.1f}°", f"vz {s['vz']:+.1f} m/s", cmd=0.0)
        self._gset(self.g_alpha, s["alpha"], f"{s['alpha']:.1f}°", f"stall {self.summ['alpha_stall']:.1f}° · trim {self.summ['alpha_trim']:.1f}°")
        self._gset(self.g_spd, s["V"], f"{s['V']:.1f}", "m/s")
        self._gset(self.g_de, -s["de"], f"{-s['de']:+.1f}°", f"q_dem {s['q_dem']:+.1f}°/s")

    # ---------------------------------------------------------------- comparison
    def _compare(self):
        x0, y0, x1, y1 = CMP
        self.frame_box(CMP, "SAME SCENARIO, THREE PILOTS", f"{self.T:.0f} s run")
        heads = ["", "RMS γ", "|γ|<3°", "max α", "min V", "Δh", "stall"]
        xs = [x0, x0 + 230, x0 + 290, x0 + 355, x0 + 415, x0 + 480, x1]
        for xx, hd in zip(xs, heads):
            self.text(xx, y0 + 18, hd, 9.5, "start" if xx == x0 else "end", bold=True, fill=INK2)
        for k, c in enumerate(stab.CONTROLLERS):
            sm = self.runs[c][1]
            y = y0 + 44 + k * 34
            hi = c == self.ctrl
            self.rect(x0, y - 6, x0 + 10, y + 6, fill=COLS[c], outline="")
            self.text(x0 + 16, y, stab.SHORT_C[c], 11.5 if hi else 10.5, bold=hi)
            vals = [f"{sm['rms_gam']:.1f}°", f"{100 * sm['band']:.0f} %", f"{sm['max_alpha']:.1f}°",
                    f"{sm['min_V']:.1f}", f"{sm['dh']:+.1f} m", f"{sm['stall']:.1f} s"]
            for xx, txt in zip(xs[1:], vals):
                bad = txt.endswith(" s") and sm["stall"] > 0.05
                self.text(xx, y, txt, 10.5, "end", mono=True, bold=hi, fill=BAD if bad else INK)
        self.text(x0, y1 - 4, "stall = time with α above the stall angle; Δh = height change over the run", 9,
                  fill=INK2)

    # ---------------------------------------------------------------- chart
    def _chart(self):
        x0, y0, x1, y1 = CH
        self.line([(x0, y0 - 14), (x1, y0 - 14)], INK, 1.6)
        self.text(x0 - 46, y0 - 26, "PATH ANGLE γ AND ANGLE OF ATTACK α OVER THE RUN", 11.5, bold=True)
        T = self.T
        self.cx_ = lambda t: x0 + (x1 - x0) * t / T                                          # noqa: E731
        l0, l1 = y0, y0 + 36
        m0, m1 = y0 + 46, y1
        gm = max(10.0, max(float(np.max(np.abs(r[0]["gam"]))) for r in self.runs.values()))
        am = max(15.0, max(float(np.max(r[0]["alpha"])) for r in self.runs.values()))
        yg = lambda g: (l0 + l1) / 2 - (l1 - l0) / 2 * g / gm                                # noqa: E731
        ya = lambda a: m1 - (m1 - m0) * (a + 5) / (am + 5)                                    # noqa: E731
        self.line([(x0, yg(0)), (x1, yg(0))], RULE, 1)
        self.line([(x0, ya(self.summ["alpha_stall"])), (x1, ya(self.summ["alpha_stall"]))], ADAPT, 0.8, dash=(4, 3))
        for c in stab.CONTROLLERS:
            b = self.runs[c][0]
            w = 1.6 if c == self.ctrl else 1.0
            self.line([(self.cx_(tt), yg(g)) for tt, g in zip(b["t"][::2], b["gam"][::2])], COLS[c], w)
            self.line([(self.cx_(tt), ya(a)) for tt, a in zip(b["t"][::2], b["alpha"][::2])], COLS[c], w)
        self.text(x0 - 6, l0 + 4, f"+{gm:.0f}", 9, "end", mono=True, fill=INK2)
        self.text(x0 - 6, l1 - 4, f"−{gm:.0f}", 9, "end", mono=True, fill=INK2)
        self.text(x0 + 4, l0 + 2, "γ, deg", 9.5, fill=INK2)
        self.text(x0 + 4, m0 + 2, "α, deg  (dashed: stall)", 9.5, fill=INK2)
        if self.scen[4]:
            self.line([(self.cx_(5.0), y0 - 6), (self.cx_(5.0), y1)], ADAPT, 1, dash=(2, 3))
            self.text(self.cx_(5.0) + 3, y0 - 4, f"gust {self.scen[4]:+.0f} m/s", 9, fill=ADAPT)
        for tt in range(0, int(T) + 1, 5):
            self.text(self.cx_(tt), y1 + 9, f"{tt}", 9, "middle", mono=True, fill=INK2)
        self.text(x1 + 4, y1 + 9, "s", 9, fill=INK2)
        self.runner = self.line([(x0, y0 - 8), (x0, y1 + 2)], INK, 1.6)

    # ---------------------------------------------------------------- frame
    def update(self, t, dt):
        if self.view is None:
            return
        s = self.sample(self.a, t)
        self._scrubbing = True
        self.scale.set(t)
        self._scrubbing = False
        self.t_lab.configure(text=tr(f"t = {t:5.1f} s  {self.speed:g}×"))
        k = int(t / 3) % 4
        cap, fx, note = FX[k]
        if self.fis is None:
            cap, fx, note = ("ARDUPILOT FBWA, STICK CENTRED", "q_dem = (θ_trim − θ) / τ", "no path feedback")
        elif k == 1 and s["fire"]:
            note = f"strongest rule #{s['fire'][0][0] + 1}: w = {s['fire'][0][1]:.2f}"
        elif k == 2:
            note = f"{sum(1 for _i, w in (s['fire'] or []) if w > 0.01)} rules above 0.01 shape the output sets"
        elif k == 3:
            note = f"Δθ* = {s['u1']:+.2f}°   rate* = {s['u2']:+.2f}°/s   →  q_dem = {s['q_dem']:+.1f}°/s"
        self.cfg(self.fx_cap, text=cap)
        self.cfg(self.fx, exact, text=fx)
        self.cfg(self.fx_note, text=note)
        self._upd_side(s, t)
        self._upd_fuzz(s)
        self._upd_rules(s)
        self._upd_outs(s)
        self._upd_instr(s)
        x = self.cx_(t)
        self.xy(self.runner, [(x, CH[1] - 8), (x, CH[3] + 2)])
