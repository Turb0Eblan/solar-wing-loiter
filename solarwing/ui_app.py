"""Main window: pages on top, case selection, Calculate at the bottom."""
import csv
import json
import math
import os
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk  # noqa: E402

from . import style  # noqa: E402,F401
from .style import INK, INK2, SUN, ADAPT, GHOST, GOOD, BAD, MONO, PAPER  # noqa: E402
from .params import (Params, PARTS, CHARGER, PANEL_PRESETS, TRACKERS, AUTOPILOTS, SOLAR_MODES,  # noqa: E402
                     NOTE_NO_RUDDER, mass_budget)
from . import sim  # noqa: E402
from .view import make_view, SHORT  # noqa: E402
from .ui_anim import AnimPage  # noqa: E402
from .ui_stab import StabPage  # noqa: E402

STATE_FILE = os.path.join(os.path.expanduser("~"), ".solar_wing_state.json")
PAGES = ("Animation", "Stabilisation", "Results", "Parameters", "Compare", "Report")
C60 = sim.C60


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    a = abs(v)
    if isinstance(v, int) or (a >= 100 and float(v).is_integer()):
        return f"{v:.0f}"
    if a >= 100:
        return f"{v:.0f}"
    if a >= 10:
        return f"{v:.1f}"
    if a >= 1:
        return f"{v:.2f}"
    return f"{v:.3g}"


class App:
    def __init__(self, root):
        self.root = root
        root.title("solar-wing-loiter · HBWO MPPT + adaptive ArduPilot on a solar flying wing")
        root.geometry("1440x900")
        root.minsize(1100, 680)
        self.params = Params()
        self.sel = dict(panel=self.params.get("panel_set"), mode=SOLAR_MODES[0], tracker=TRACKERS[0], ap=1)
        self.res = None
        self.stab_res = None
        self.busy = False
        self._load_state()

        ttk.Style().configure("Treeview", rowheight=21)
        top = ttk.Frame(root, padding=(6, 6, 6, 2))
        top.pack(side="top", fill="x")
        for name in PAGES:
            ttk.Button(top, text=name, command=lambda n=name: self.show(n)).pack(side="left", padx=(0, 2))
        row2 = ttk.Frame(root, padding=(6, 0, 6, 4))
        row2.pack(side="top", fill="x")
        top = row2
        self.vars = {}

        def menu(label, key, options, width=None):
            ttk.Label(top, text=label).pack(side="left")
            var = tk.StringVar(value=self._sel_label(key))
            om = ttk.OptionMenu(top, var, var.get(), *options, command=lambda val, k=key: self.change_sel(k, val))
            if width:
                om.configure(width=width)
            om.pack(side="left", padx=(3, 10))
            self.vars[key] = var
        menu("Solar:", "mode", SOLAR_MODES, 20)
        menu("Panels:", "panel", ["purchased 4 x 0.55 W", "C60 wing (what-if)"], 17)
        menu("MPPT:", "tracker", TRACKERS, 17)
        menu("Autopilot:", "ap", AUTOPILOTS, 17)

        bot = ttk.Frame(root, padding=(6, 2, 6, 6))
        bot.pack(side="bottom", fill="x")
        self.calc_btn = ttk.Button(bot, text="Calculate", command=self.calculate)
        self.calc_btn.pack(side="right")
        self.prog = ttk.Progressbar(bot, length=160, mode="determinate", maximum=1.0)
        self.prog.pack(side="right", padx=8)
        self.status = ttk.Label(bot, text="", foreground=INK2)
        self.status.pack(side="right", padx=10)
        self.note = ttk.Label(bot, text="", foreground=INK2)
        self.note.pack(side="left")

        ttk.Separator(root).pack(side="top", fill="x")
        ttk.Separator(root).pack(side="bottom", fill="x")
        self.body = ttk.Frame(root)
        self.body.pack(fill="both", expand=True)
        self.pages = {
            "Animation": AnimPage(self.body, self),
            "Stabilisation": StabPage(self.body, self),
            "Results": ResultsPage(self.body, self),
            "Parameters": ParamPage(self.body, self),
            "Compare": ComparePage(self.body, self),
            "Report": ReportPage(self.body, self),
        }
        self.page = None
        root.bind("<space>", self._space)
        root.bind("<bracketleft>", lambda e: self._speed(e, -1))
        root.bind("<bracketright>", lambda e: self._speed(e, 1))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.show("Animation")
        self.calculate()

    # ------------------------------------------------------------ selection
    def _sel_label(self, key):
        if key == "ap":
            return AUTOPILOTS[self.sel["ap"]]
        if key == "panel":
            return "C60 wing (what-if)" if self.sel["panel"] == C60 else "purchased 4 x 0.55 W"
        return self.sel[key]

    def change_sel(self, key, val):
        if key == "ap":
            self.sel["ap"] = AUTOPILOTS.index(val)
        elif key == "panel":
            self.sel["panel"] = C60 if val.startswith("C60") else list(PANEL_PRESETS)[0]
            if self.sel["panel"] != C60:
                self.params.set("panel_set", self.sel["panel"])
        else:
            self.sel[key] = val
        self.update_note()
        self.refresh_page()

    def view(self):
        if self.res is None:
            return None
        return make_view(self.res, self.sel)

    def update_note(self):
        v = self.params.values()
        self.note.configure(text=f"{v['loiter_rad']:.0f} m loiter at {v['alt_rel']:.0f} m · wind {v['wind_speed']:.0f} m/s · "
                                 f"take-off {v['t_start']:.1f} h · day {v['day_of_year']} · "
                                 f"space = play/pause, [ ] = speed")

    # ------------------------------------------------------------ pages
    def show(self, name):
        for n, p in self.pages.items():
            if n != name and hasattr(p, "hide"):
                p.hide()
            p.frame.pack_forget()
        self.pages[name].frame.pack(fill="both", expand=True)
        self.page = name
        self.root.update_idletasks()
        self.pages[name].refresh()

    def refresh_page(self):
        if self.page:
            self.pages[self.page].refresh()

    def _space(self, e):
        if self.page == "Animation" and not isinstance(e.widget, (tk.Entry, ttk.Entry)):
            self.pages["Animation"].toggle()

    def _speed(self, e, k):
        if self.page == "Animation" and not isinstance(e.widget, (tk.Entry, ttk.Entry)):
            self.pages["Animation"].speed_step(k)

    # ------------------------------------------------------------ calculation
    def calculate(self):
        if self.busy:
            return
        self.busy = True
        self.calc_btn.configure(state="disabled")
        self.status.configure(text="calculating…")
        params = self.params.copy()
        box = {}

        def prog(f, msg=""):
            box["p"] = (f, msg)

        def work():
            try:
                box["res"] = sim.run_all(params, progress=prog)
            except Exception:  # noqa: BLE001
                box["err"] = traceback.format_exc()
        th = threading.Thread(target=work, daemon=True)
        th.start()

        def poll():
            if "p" in box:
                self.prog["value"] = box["p"][0]
                self.status.configure(text=box["p"][1])
            if th.is_alive():
                self.root.after(80, poll)
                return
            self.busy = False
            self.calc_btn.configure(state="normal")
            self.prog["value"] = 0
            if "err" in box:
                self.status.configure(text="error, see the Report page")
                self.pages["Report"].error = box["err"]
                messagebox.showerror("Calculation failed", box["err"][-800:])
                return
            self.res = box["res"]
            best = max(self.res["cases"], key=lambda c: c["t_end"])
            self.status.configure(text=f"done · longest flight {best['t_end'] / 60:.0f} min ({best['label']})")
            self.update_note()
            self.refresh_page()
        poll()

    # ------------------------------------------------------------ state
    def _load_state(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                d = json.load(f)
            self.params.load_values(d.get("params", {}))
            s = d.get("sel", {})
            for k in self.sel:
                if k in s:
                    self.sel[k] = s[k]
        except (OSError, ValueError):
            pass

    def on_close(self):
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"params": self.params.values(), "sel": self.sel}, f, indent=1)
        except OSError:
            pass
        self.root.destroy()


# ====================================================================== Results
class ResultsPage:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        ttk.Button(bar, text="Flight time vs take-off hour", command=self.sweep).pack(side="left")
        self.info = ttk.Label(bar, text="", foreground=INK2)
        self.info.pack(side="left", padx=12)
        self.fig = Figure(figsize=(12, 7.4))
        self.canvas = FigureCanvasTkAgg(self.fig, self.frame)
        tb = NavigationToolbar2Tk(self.canvas, self.frame, pack_toolbar=False)
        tb.update()
        tb.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.sweep_data = None

    def refresh(self):
        res = self.app.res
        self.fig.clear()
        if res is None:
            self.canvas.draw_idle()
            return
        v = res["values"]
        sel = self.app.sel
        ax = self.fig.subplots(2, 3)
        self.fig.subplots_adjust(left=0.06, right=0.98, top=0.93, bottom=0.08, wspace=0.28, hspace=0.42)
        # (a) battery over the whole flight
        a = ax[0, 0]
        pick = [("No solar parts", 1, INK2, "-"), ("Panels fitted, MPPT off", 1, GHOST, "--"),
                ("Panels + P&O", 1, INK, ":"), ("Panels + HBWO", 1, SUN, "-"),
                ("C60 wing (what-if) + HBWO", 1, ADAPT, "-")]
        for lab, ai, col, ls in pick:
            c = next((c for c in res["cases"] if c["label"] == lab and c["autopilot"] == AUTOPILOTS[ai]), None)
            if c:
                e = c["end"]
                a.plot(e["t"] / 60, 100 * e["soc"], color=col, ls=ls, lw=1.6,
                       label=f"{lab}  {c['t_end'] / 60:.1f} min")
        a.axhline(v["reserve"], color=ADAPT, lw=0.8, ls="--")
        a.set_title("Battery during the whole loiter (PID + MFAC)", fontsize=9.5, loc="left")
        a.set_xlabel("time, min")
        a.set_ylabel("state of charge, %")
        a.legend(fontsize=7.5, loc="upper right")
        # (b) flight time of every case
        a = ax[0, 1]
        cs = res["cases"]
        labels = [f"{c['label']} · {'MFAC' if 'MFAC' in c['autopilot'] else 'PID'}" for c in cs]
        times = [c["t_end"] / 60 for c in cs]
        base = next(c["t_end"] for c in cs if c["label"] == "No solar parts" and "MFAC" in c["autopilot"]) / 60
        cols = [SUN if "Panels +" in c["label"] else ADAPT if "C60" in c["label"] else GHOST for c in cs]
        y = range(len(cs))
        a.barh(list(y), times, color=cols)
        for i, t in enumerate(times):
            a.text(t + 0.5, i, f"{t:.1f} ({t - base:+.1f})", va="center", fontsize=7)
        a.set_yticks(list(y))
        a.set_yticklabels(labels, fontsize=7)
        a.invert_yaxis()
        a.axvline(base, color=INK2, lw=0.8, ls="--")
        a.set_xlabel("flight time to the reserve, min")
        a.set_title("Flight time (difference to no solar parts)", fontsize=9.5, loc="left")
        a.set_xlim(0, max(times) * 1.25)
        # (c) track PID vs MFAC
        panel = v["panel_set"]
        mode = SOLAR_MODES[2] if sel["mode"] == SOLAR_MODES[2] else SOLAR_MODES[0]
        p_key = v["panel_set"] if mode == SOLAR_MODES[2] else sel["panel"]
        f0 = res["flights"][(p_key, mode, 0)][0]
        f1 = res["flights"][(p_key, mode, 1)][0]
        a = ax[0, 2]
        th = [i * math.pi / 90 for i in range(181)]
        R = v["loiter_rad"]
        a.plot([R * math.sin(x) for x in th], [R * math.cos(x) for x in th], color=INK2, lw=0.8, ls="--")
        a.plot(f0["E"], f0["N"], color=GHOST, lw=0.9, label="ArduPilot PID")
        a.plot(f1["E"], f1["N"], color=ADAPT, lw=1.0, label="PID + MFAC")
        a.set_aspect("equal")
        a.set_title("Loiter track, detailed window", fontsize=9.5, loc="left")
        a.set_xlabel("east, m")
        a.set_ylabel("north, m")
        a.legend(fontsize=7.5)
        # (d) altitude, (e) airspeed
        for a, key, lab, ref in ((ax[1, 0], "h", "altitude, m", v["alt_rel"]),
                                 (ax[1, 1], "V", "airspeed, m/s", v["v_cruise"])):
            a.plot(f0["t"], f0[key], color=GHOST, lw=0.9, label="ArduPilot PID")
            a.plot(f1["t"], f1[key], color=ADAPT, lw=1.0, label="PID + MFAC")
            a.axhline(ref, color=INK2, lw=0.7, ls="--")
            for t0, txt in ((v["gust_t"], "gust"), (v["mass_t"], f"{v['mass_dm']:+.0f} g"), (v["cloud_t"], "cloud")):
                if 0 < t0 < f0["t"][-1]:
                    a.axvline(t0, color=ADAPT, lw=0.6, ls=":")
                    a.text(t0, a.get_ylim()[1], txt, fontsize=7, color=ADAPT, va="top")
            a.set_xlabel("time, s")
            a.set_title(lab, fontsize=9.5, loc="left")
            a.legend(fontsize=7.5)
        # (f) trackers
        a = ax[1, 2]
        if mode != SOLAR_MODES[2]:
            a.plot(f1["t"], f1["p_avail"], color=INK2, lw=0.8, ls=":", label="available (global MPP)")
            for name, col in zip(TRACKERS, (SUN, "#3b5b7a", GOOD, GHOST)):
                s = res["flights"][(p_key, mode, 1)][1]
                a.plot(f1["t"], f1["P_" + name], color=col, lw=0.9,
                       label=f"{SHORT[name]}  η {100 * s['eta_track'][name]:.1f} %")
            a.legend(fontsize=7.5)
        a.set_title("MPPT: harvested power", fontsize=9.5, loc="left")
        a.set_xlabel("time, s")
        a.set_ylabel("W")
        if self.sweep_data:
            self._draw_sweep()
        thr = res["throttle"]
        st = thr[0.0]
        self.info.configure(text=f"ESC check: 100 % throttle on a full 3S pack draws {st['i_motor']:.1f} A static "
                                 f"(ESC {v['esc_imax']:.0f} A) → keep THR_MAX ≤ {100 * thr['thr_for_esc']:.0f} % "
                                 f"or use a smaller prop.   {NOTE_NO_RUDDER}")
        self.canvas.draw_idle()

    def sweep(self):
        res = self.app.res
        if res is None:
            return
        v = dict(res["values"])
        out = {}
        hours = [h / 2 for h in range(12, 37)]
        for lab, mode, trk, panel in (("No solar parts", SOLAR_MODES[2], None, v["panel_set"]),
                                      ("Purchased panels + HBWO", SOLAR_MODES[0], TRACKERS[0], v["panel_set"]),
                                      ("C60 wing + HBWO", SOLAR_MODES[0], TRACKERS[0], C60)):
            fmode = SOLAR_MODES[2] if mode == SOLAR_MODES[2] else SOLAR_MODES[0]
            s = res["flights"][(panel, fmode, 1)][1]
            eta = s["eta_track"].get(trk, 0) if trk else 0
            out[lab] = [sim.endurance(dict(v, t_start=h, panel_set=panel), mode, trk, s["p_load"], eta)["t_end"] / 60
                        for h in hours]
        self.sweep_data = (hours, out)
        self.refresh()

    def _draw_sweep(self):
        hours, out = self.sweep_data
        a = self.fig.axes[1]
        a.clear()
        for (lab, ys), col in zip(out.items(), (GHOST, SUN, ADAPT)):
            a.plot(hours, ys, color=col, lw=1.6, marker="o", ms=3, label=lab)
        a.set_xlabel("take-off hour (local)")
        a.set_ylabel("flight time, min")
        a.set_title("Flight time vs take-off hour", fontsize=9.5, loc="left")
        a.legend(fontsize=7.5)


# ====================================================================== Parameters
class ParamPage:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        ttk.Label(bar, text="Double-click a value to edit it, then press Calculate.").pack(side="left")
        ttk.Button(bar, text="Reset to defaults", command=self.reset).pack(side="right")
        ttk.Button(bar, text="Load…", command=self.load).pack(side="right", padx=4)
        ttk.Button(bar, text="Save…", command=self.save).pack(side="right")
        pw = ttk.PanedWindow(self.frame, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw)
        right = ttk.Frame(pw)
        pw.add(left, weight=3)
        pw.add(right, weight=2)
        cols = ("value", "unit", "source")
        self.tree = ttk.Treeview(left, columns=cols, show="tree headings")
        self.tree.heading("#0", text="parameter")
        self.tree.column("#0", width=330)
        for c, w in zip(cols, (150, 90, 330)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self.edit)
        ttk.Label(right, text="Mass budget (purchase list)", font=("Helvetica", 12, "bold")).pack(anchor="w", padx=6, pady=(6, 2))
        self.parts = ttk.Treeview(right, columns=("model", "g", "tenge", "src"), show="headings", height=16)
        for c, t, w in (("model", "part", 260), ("g", "g", 50), ("tenge", "₸", 70), ("src", "mass from", 160)):
            self.parts.heading(c, text=t)
            self.parts.column(c, width=w, anchor="w")
        self.parts.pack(fill="both", expand=True, padx=6)
        self.mass_lab = ttk.Label(right, text="", font=(MONO, 11), justify="left")
        self.mass_lab.pack(anchor="w", padx=6, pady=6)

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for g, items in self.app.params.groups.items():
            gid = self.tree.insert("", "end", text=g, open=True)
            for p in items:
                self.tree.insert(gid, "end", iid=p["key"], text=p["label"],
                                 values=(fmt(p["value"]), p["unit"], p["source"]))
        self.parts.delete(*self.parts.get_children())
        v = self.app.params.values()
        total_price = 0
        for name, model, g, price, src, solar in PARTS + [CHARGER]:
            if name == "Solar panels":
                ps = PANEL_PRESETS[v["panel_set"]]
                g = ps["n"] * ps["mass_each"]
            total_price += price
            self.parts.insert("", "end", values=(f"{name}: {model}", f"{g:.0f}", f"{price:,}".replace(",", " "),
                                                 ("solar · " if solar else "") + src))
        lines = []
        for mode in SOLAR_MODES:
            _r, m = mass_budget(v, mode)
            lines.append(f"{mode:<26} {m * 1000:5.0f} g")
        lines.append(f"{'purchase list total':<26} {total_price:,} ₸".replace(",", " "))
        self.mass_lab.configure(text="\n".join(lines))

    def edit(self, e):
        key = self.tree.focus()
        p = next((p for _g, p in self.app.params.all() if p["key"] == key), None)
        if p is None:
            return
        top = tk.Toplevel(self.frame)
        top.title(p["label"])
        top.transient(self.frame.winfo_toplevel())
        ttk.Label(top, text=f"{p['label']} [{p['unit']}]", padding=8).pack()
        if "choices" in p:
            var = tk.StringVar(value=p["value"])
            ttk.OptionMenu(top, var, p["value"], *p["choices"]).pack(padx=10, pady=4)
        else:
            var = tk.StringVar(value=str(p["value"]))
            ent = ttk.Entry(top, textvariable=var, width=24)
            ent.pack(padx=10, pady=4)
            ent.focus_set()
            ent.select_range(0, "end")

        def ok(_e=None):
            try:
                self.app.params.set(key, var.get())
            except ValueError:
                messagebox.showerror("Value", "Not a number", parent=top)
                return
            if key == "panel_set" and not var.get().startswith("Wing"):
                self.app.sel["panel"] = var.get()
            top.destroy()
            self.refresh()
            self.app.update_note()
            self.app.status.configure(text="value changed: press Calculate")
        ttk.Button(top, text="OK", command=ok).pack(pady=8)
        top.bind("<Return>", ok)

    def reset(self):
        self.app.params = Params()
        self.refresh()

    def save(self):
        f = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON", "*.json")])
        if f:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(self.app.params.to_json())

    def load(self):
        f = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if f:
            with open(f, encoding="utf-8") as fh:
                self.app.params.load_values(json.load(fh))
            self.refresh()


# ====================================================================== Compare
MR2_REF = [
    ("MR2 / Baldi et al. SITL, 1 kg: all 5 loops MFAC", "−80.6 %", "−15.9 %"),
    ("MR2 / Baldi et al. SITL, 1.5 kg", "−70.4 %", "−7.6 %"),
    ("MR2 / Baldi et al. SITL, mass 1.5 → 0.5 kg + wind", "−79.5 %", "−28.8 %"),
]


class ComparePage:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        ttk.Label(bar, text="★ best, red = worst.  Click a row to show that case in the animation.").pack(side="left")
        ttk.Button(bar, text="Export CSV…", command=self.export).pack(side="right")
        cols = ("solar", "mppt", "ap", "mass", "load", "eta", "esun", "time", "diff")
        heads = ("solar parts", "MPPT", "autopilot", "mass, g", "load, W", "MPPT η, %", "solar, Wh", "flight, min",
                 "vs no solar")
        self.tree = ttk.Treeview(self.frame, columns=cols, show="tree headings", height=11)
        self.tree.heading("#0", text="case")
        self.tree.column("#0", width=230)
        for c, h, w in zip(cols, heads, (190, 70, 150, 70, 70, 80, 80, 90, 90)):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="e" if c not in ("solar", "mppt", "ap") else "w")
        self.tree.tag_configure("best", foreground=GOOD)
        self.tree.tag_configure("worst", foreground=BAD)
        self.tree.pack(fill="x", padx=6)
        self.tree.bind("<<TreeviewSelect>>", self.pick)
        ttk.Label(self.frame, text="Autopilot on the detailed window (cost terms as MR2 eq. 30-31; lower is better)",
                  font=("Helvetica", 12, "bold")).pack(anchor="w", padx=6, pady=(10, 2))
        cols2 = ("track", "effort", "alt", "xt", "spd", "load", "dt", "de")
        heads2 = ("tracking", "effort", "RMS alt, m", "RMS radial, m", "RMS speed, m/s", "load, W", "tracking vs PID",
                  "effort vs PID")
        self.tree2 = ttk.Treeview(self.frame, columns=cols2, show="tree headings", height=8)
        self.tree2.heading("#0", text="flight")
        self.tree2.column("#0", width=380)
        for c, h in zip(cols2, heads2):
            self.tree2.heading(c, text=h)
            self.tree2.column(c, width=100, anchor="e")
        self.tree2.tag_configure("ref", foreground=INK2)
        self.tree2.pack(fill="x", padx=6)
        ttk.Label(self.frame, text="MPPT trackers on the same light (detailed window, PID + MFAC flight)",
                  font=("Helvetica", 12, "bold")).pack(anchor="w", padx=6, pady=(10, 2))
        cols3 = ("panels", "avail", "harv", "eta", "n")
        self.tree3 = ttk.Treeview(self.frame, columns=cols3, show="tree headings", height=8)
        self.tree3.heading("#0", text="tracker")
        self.tree3.column("#0", width=220)
        for c, h, w in zip(cols3, ("panels", "available, W", "harvested, W", "tracking η, %", "searches"),
                           (300, 100, 100, 100, 80)):
            self.tree3.heading(c, text=h)
            self.tree3.column(c, width=w, anchor="e" if c != "panels" else "w")
        self.tree3.tag_configure("best", foreground=GOOD)
        self.tree3.pack(fill="x", padx=6)

    def refresh(self):
        for t in (self.tree, self.tree2, self.tree3):
            t.delete(*t.get_children())
        res = self.app.res
        if res is None:
            return
        cs = res["cases"]
        base = next(c["t_end"] for c in cs if c["label"] == "No solar parts" and "MFAC" in c["autopilot"])
        tmax, tmin = max(c["t_end"] for c in cs), min(c["t_end"] for c in cs)
        for i, c in enumerate(cs):
            tag = ("best",) if c["t_end"] == tmax else ("worst",) if c["t_end"] == tmin else ()
            star = " ★" if c["t_end"] == tmax else ""
            self.tree.insert("", "end", iid=str(i), text=c["label"] + star, tags=tag, values=(
                c["mode"], SHORT.get(c["tracker"], c["tracker"]), c["autopilot"], f"{c['mass'] * 1000:.0f}",
                f"{c['p_load']:.1f}", f"{100 * c['eta']:.1f}" if c["eta"] else "–", f"{c['e_sun']:.2f}",
                f"{c['t_end'] / 60:.1f}", f"{(c['t_end'] - base) / 60:+.1f}"))
        v = res["values"]
        for (panel, mode, ai), (_a, s) in res["flights"].items():
            if ai == 1:
                continue
            s1 = res["flights"][(panel, mode, 1)][1]
            name = f"{'no solar parts' if mode == SOLAR_MODES[2] else ('C60 wing' if panel == C60 else 'purchased panels')}"
            for lab, ss in (("ArduPilot PID", s), ("PID + MFAC", s1)):
                dt = "" if ss is s else f"{100 * (ss['tracking'] / s['tracking'] - 1):+.1f} %"
                de = "" if ss is s else f"{100 * (ss['effort'] / s['effort'] - 1):+.1f} %"
                self.tree2.insert("", "end", text=f"{name} · {lab} · {ss['mass'] * 1000:.0f} g", values=(
                    f"{ss['tracking']:.2f}", f"{ss['effort']:.1f}", f"{ss['rms_alt']:.2f}", f"{ss['rms_xtrack']:.2f}",
                    f"{ss['rms_spd']:.2f}", f"{ss['p_load']:.1f}", dt, de))
        for lab, a, b in MR2_REF:
            self.tree2.insert("", "end", text=lab, tags=("ref",), values=("", "", "", "", "", "", a, b))
        for panel in (v["panel_set"], C60):
            key = (panel, SOLAR_MODES[0], 1)
            if key not in res["flights"]:
                continue
            s = res["flights"][key][1]
            best = max(s["eta_track"].values())
            for name in TRACKERS:
                e = s["eta_track"][name]
                self.tree3.insert("", "end", text=SHORT[name], tags=("best",) if e == best else (), values=(
                    "C60 wing (what-if)" if panel == C60 else "purchased 4 x 0.55 W", f"{s['p_avail']:.2f}",
                    f"{s['harvest'][name]:.2f}", f"{100 * e:.1f}", s["searches"].get(name, 0)))

    def pick(self, _e):
        sel = self.tree.selection()
        if not sel or self.app.res is None:
            return
        c = self.app.res["cases"][int(sel[0])]
        self.app.sel.update(mode=c["mode"], ap=AUTOPILOTS.index(c["autopilot"]), panel=c["panel"])
        if c["tracker"] in TRACKERS:
            self.app.sel["tracker"] = c["tracker"]
        for k in ("mode", "panel", "tracker", "ap"):
            self.app.vars[k].set(self.app._sel_label(k))
        self.app.show("Animation")

    def export(self):
        res = self.app.res
        if res is None:
            return
        f = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not f:
            return
        with open(f, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["case", "solar", "tracker", "autopilot", "mass_g", "load_W", "eta", "solar_Wh", "flight_min"])
            for c in res["cases"]:
                w.writerow([c["label"], c["mode"], c["tracker"], c["autopilot"], round(c["mass"] * 1000),
                            round(c["p_load"], 2), round(c["eta"], 4), round(c["e_sun"], 3), round(c["t_end"] / 60, 2)])


# ====================================================================== Report
class ReportPage:
    def __init__(self, parent, app):
        self.app = app
        self.error = None
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        ttk.Button(bar, text="Export TXT…", command=self.export).pack(side="right")
        ttk.Button(bar, text="Export window CSV…", command=self.export_csv).pack(side="right", padx=4)
        self.txt = tk.Text(self.frame, wrap="none", font=(MONO, 11), background=PAPER, foreground=INK,
                           borderwidth=0, padx=12, pady=8)
        sb = ttk.Scrollbar(self.frame, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)

    def report(self):
        res = self.app.res
        if res is None:
            return self.error or "No result yet."
        v = res["values"]
        L = []
        L.append("SOLAR FLYING WING · LOITER AROUND HOME · CALCULATION REPORT")
        L.append("=" * 72)
        L.append("\n1. Aircraft and mass budget")
        for mode in SOLAR_MODES:
            rows, m = mass_budget(v, mode)
            L.append(f"  {mode}: {m * 1000:.0f} g")
        rows, m = mass_budget(v, SOLAR_MODES[0])
        for name, model, g, src in rows:
            L.append(f"    {name:<24} {g:6.0f} g   {model}  [{src}]")
        AR = v["span"] ** 2 / v["area"]
        L.append(f"  wing: span {v['span']} m, area {v['area']} m², AR = b²/S = {AR:.2f}, "
                 f"CLα = 2πAR/(2+√(AR²+4)) = {2 * math.pi * AR / (2 + math.sqrt(AR * AR + 4)):.2f} /rad")
        L.append(f"  {NOTE_NO_RUDDER}")
        L.append("\n2. Trim and power at the loiter (detailed window means)")
        for (panel, mode, ai), (_a, s) in res["flights"].items():
            name = "no solar parts" if mode == SOLAR_MODES[2] else ("C60 wing" if panel == C60 else "purchased panels")
            L.append(f"  {name:<18} {AUTOPILOTS[ai]:<22} m = {s['mass'] * 1000:4.0f} g  ρ = {s['rho']:.3f} kg/m³  "
                     f"α_trim = {s['alpha_trim']:.1f}°  D_trim = {s['drag_trim']:.2f} N  P_load = {s['p_load']:.1f} W")
        thr = res["throttle"]
        L.append("\n3. ESC check (full 3S pack, 100 % throttle)")
        for V, d in ((0.0, thr[0.0]), (v["v_cruise"], thr[v["v_cruise"]])):
            L.append(f"  V = {V:4.1f} m/s: thrust {d['thrust']:.2f} N, motor {d['i_motor']:.1f} A, battery {d['i_bat']:.1f} A, "
                     f"{d['rpm']:.0f} rpm, {d['p_in']:.0f} W")
        L.append(f"  ESC rating {v['esc_imax']:.0f} A -> THR_MAX ≤ {100 * thr['thr_for_esc']:.0f} % on this prop")
        L.append("\n4. Autopilot (ArduPlane LOITER, L1 + TECS + rate loops, MFAC per MR2)")
        L.append("  L1: a = ω² e_r + 2ζω ė_r + V_t²/R,  ω = 2π/NAVL1_PERIOD;  φ_c = atan(a/g)")
        L.append("  TECS: δ_t = T_ff + K(E_T,c − E_T + THR_DAMP·Ė_err) + I;  θ_c = (Ė_B,dem + I + PTCH_DAMP·ΔĖ_B)/(V g)")
        L.append("  MFAC: Δu = φ̂₃/(λ+φ̂₃²)[ρ(y_d − y) − ρφ̂₁Δy(k) − ρφ̂₂Δy(k−1)], u = u_PID + σ u_MFAC")
        for (panel, mode, ai), (_a, s) in res["flights"].items():
            if ai == 1:
                s0 = res["flights"][(panel, mode, 0)][1]
                L.append(f"  {('no solar' if mode == SOLAR_MODES[2] else 'C60' if panel == C60 else 'panels'):<9} "
                         f"tracking {s0['tracking']:.2f} -> {s['tracking']:.2f} ({100 * (s['tracking'] / s0['tracking'] - 1):+.0f} %), "
                         f"effort {s0['effort']:.1f} -> {s['effort']:.1f} ({100 * (s['effort'] / s0['effort'] - 1):+.0f} %), "
                         f"RMS alt {s0['rms_alt']:.2f} -> {s['rms_alt']:.2f} m, load {s0['p_load']:.1f} -> {s['p_load']:.1f} W")
        L.append("\n5. MPPT (4 A buck, window V_bat + headroom ... V_oc)")
        L.append("  HBWO start: X_op = ub + lb − X; X_ad = X_op if r < α; z ← μz(1−z); X = X_ad if r9 < β else lb+(ub−lb)z")
        for panel in (v["panel_set"], C60):
            s = res["flights"][(panel, SOLAR_MODES[0], 1)][1]
            L.append(f"  {'C60 wing' if panel == C60 else 'purchased'}: available {s['p_avail']:.2f} W")
            for k, e in s["eta_track"].items():
                L.append(f"     {k:<24} η = {100 * e:5.1f} %  searches {s['searches'].get(k, 0)}")
        L.append("\n6. Endurance (until the battery reserve)")
        for c in res["cases"]:
            L.append(f"  {c['label']:<28} {SHORT.get(c['tracker'], c['tracker']):<5} {c['autopilot']:<22} "
                     f"{c['t_end'] / 60:6.1f} min   solar {c['e_sun']:.2f} Wh   load {c['p_load']:.1f} W")
        sr = self.app.stab_res
        L.append("\n7. Pitch stabilisation: fuzzy pilot of the bachelor coursework (СРС1 ИСУТП)")
        if sr is None:
            L.append("  open the Stabilisation page to run it")
        else:
            from . import stab
            for c, au in sr["audit"].items():
                L.append(f"  {c:<32} {au['n_rules']} rules, {au['unique']} unique, "
                         f"{au['total'] - len(au['missing'])} of {au['total']} input combinations covered")
            L.append("  spot checks: inputs [α, γ, vz, disturbance] -> [Δθ, rate]")
            for name, d in sr["tests"].items():
                rep = f"report {d['report'][0]:+.2f} {d['report'][1]:+.2f}  " if d["report"] else ""
                L.append(f"    {name:<46} {str(d['x']):<18} {rep}as submitted {d['original'][0]:+.2f} "
                         f"{d['original'][1]:+.2f}  corrected {d['corrected'][0]:+.2f} {d['corrected'][1]:+.2f}")
            L.append("  flights (RMS γ, share of time |γ| < 3°, max α, min V, Δh, time above the stall angle)")
            for (si, c), (_a, sm) in sr["runs"].items():
                L.append(f"    {stab.SCENARIOS[si][0][:38]:<38} {stab.SHORT_C[c]:<20} {sm['rms_gam']:5.1f}° "
                         f"{100 * sm['band']:4.0f} %  {sm['max_alpha']:5.1f}°  {sm['min_V']:5.1f} m/s  "
                         f"{sm['dh']:+6.1f} m  {sm['stall']:4.1f} s")
        L.append("\n8. Inputs")
        for g, items in self.app.params.groups.items():
            L.append(f"  [{g}]")
            for p in items:
                L.append(f"    {p['label']:<48} {fmt(p['value']):>12} {p['unit']:<10} {p['source']}")
        return "\n".join(L)

    def refresh(self):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", self.report())
        self.txt.configure(state="disabled")

    def export(self):
        f = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text", "*.txt")])
        if f:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(self.report())

    def export_csv(self):
        vw = self.app.view()
        if vw is None:
            return
        f = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not f:
            return
        a = vw.a
        keys = [k for k in a if hasattr(a[k], "shape") and len(a[k].shape) == 1]
        with open(f, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(keys)
            for i in range(len(a["t"])):
                w.writerow([round(float(a[k][i]), 5) for k in keys])


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()
