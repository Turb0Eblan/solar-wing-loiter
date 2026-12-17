"""Main window: pages on top, case selection, Calculate at the bottom."""
import csv
import gc
import json
import math
import os
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk  # noqa: E402

from . import style, i18n  # noqa: E402,F401
from .i18n import tr, tf  # noqa: E402
from .style import INK, INK2, SUN, ADAPT, GHOST, GOOD, BAD, MONO, PAPER  # noqa: E402
from .params import (Params, PARTS, CHARGER, PANEL_PRESETS, TRACKERS, AUTOPILOTS, SOLAR_MODES,  # noqa: E402
                     NOTE_NO_RUDDER, mass_budget)
from . import sim  # noqa: E402
from .view import make_view, SHORT  # noqa: E402
from .ui_anim import AnimPage, MENU, option_menu, pause_for_menu  # noqa: E402
from .ui_stab import StabPage  # noqa: E402
from .ui_panels import PanelsPage  # noqa: E402

STATE_FILE = os.path.join(os.path.expanduser("~"), ".solar_wing_state.json")
PAGES = ("Animation", "Stabilisation", "Results", "Panels", "Parameters", "Compare", "Report")
C60 = sim.C60
PANEL_NAMES = ("purchased 4 x 0.55 W", "C60 strips (to buy)")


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
        root.geometry("1440x900")
        root.minsize(1100, 680)
        self.params = Params()
        self.sel = dict(panel=self.params.get("panel_set"), mode=SOLAR_MODES[0], tracker=TRACKERS[0], ap=1)
        self.res = None
        self.stab_res = None
        self.busy = False
        self._load_state()
        ttk.Style().configure("Treeview", rowheight=21)
        root.bind("<space>", self._space)
        root.bind("<bracketleft>", lambda e: self._speed(e, -1))
        root.bind("<bracketright>", lambda e: self._speed(e, 1))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self.show("Animation")
        self.calculate()

    def _build(self):
        """Everything in the window, in the current language."""
        root = self.root
        root.title(tr("solar-wing-loiter · HBWO MPPT + adaptive ArduPilot on a solar flying wing"))
        top = ttk.Frame(root, padding=(6, 6, 6, 2))
        top.pack(side="top", fill="x")
        for name in PAGES:
            ttk.Button(top, text=tr(name), command=lambda n=name: self.show(n)).pack(side="left", padx=(0, 2))
        self.lang_var = tk.StringVar(value=i18n.LANGS[i18n.lang])
        om = ttk.OptionMenu(top, self.lang_var, self.lang_var.get(), *i18n.LANGS.values(),
                            command=lambda n: root.after(50, self._pick_lang, n))
        om.pack(side="right")
        pause_for_menu(om)
        MENU["open"] = False       # the old language menu is gone together with its closing event
        ttk.Label(top, text=tr("Language:")).pack(side="right", padx=(0, 3))
        row2 = ttk.Frame(root, padding=(6, 0, 6, 4))
        row2.pack(side="top", fill="x")
        top = row2
        self.vars = {}

        def menu(label, key, options, width=None):
            ttk.Label(top, text=tr(label)).pack(side="left")
            om, var = option_menu(top, options, self._sel_label(key), lambda val, k=key: self.change_sel(k, val), width)
            om.pack(side="left", padx=(3, 10))
            self.vars[key] = var
        menu("Solar:", "mode", SOLAR_MODES, 20)
        menu("Panels:", "panel", PANEL_NAMES, 17)
        menu("MPPT:", "tracker", TRACKERS, 17)
        menu("Autopilot:", "ap", AUTOPILOTS, 17)

        bot = ttk.Frame(root, padding=(6, 2, 6, 6))
        bot.pack(side="bottom", fill="x")
        self.calc_btn = ttk.Button(bot, text=tr("Calculate"), command=self.calculate)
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
            "Panels": PanelsPage(self.body, self),
            "Parameters": ParamPage(self.body, self),
            "Compare": ComparePage(self.body, self),
            "Report": ReportPage(self.body, self),
        }
        self.page = None

    # ------------------------------------------------------------ language
    def _pick_lang(self, name):
        self.set_lang(next(k for k, n in i18n.LANGS.items() if n == name))

    def set_lang(self, code):
        """Rebuild the window in the other language; results, choices and the animation time stay."""
        if code == i18n.lang:
            return
        i18n.set_lang(code)
        old, page = self.pages, self.page
        for p in old.values():
            if hasattr(p, "hide"):
                p.hide()
        for w in self.root.winfo_children():
            w.destroy()
        self._build()
        new = self.pages
        for n in ("Animation", "Stabilisation"):
            for k in ("t", "speed", "playing"):
                setattr(new[n], k, getattr(old[n], k))
            new[n].play_btn.configure(text=tr("Pause" if new[n].playing else "Play"))
        a, b = old["Stabilisation"], new["Stabilisation"]
        if not a.busy:
            b.res, b.res_key = a.res, a.res_key
        b._sel_changed(a.scen_sel, a.ctrl_sel)
        new["Results"].sweep_data = old["Results"].sweep_data
        new["Report"].error = old["Report"].error
        new["Panels"].take(old["Panels"])
        if self.busy:
            self.calc_btn.configure(state="disabled")
        elif self.res is not None:
            self._done_status()
        self.update_note()
        self._save_state()
        self.show(page or "Animation")
        del old, a, p
        gc.collect()               # old Tk variables must be freed here, not in the calculation thread

    # ------------------------------------------------------------ selection
    def _sel_label(self, key):
        if key == "ap":
            return AUTOPILOTS[self.sel["ap"]]
        if key == "panel":
            return PANEL_NAMES[self.sel["panel"] == C60]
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
        self.note.configure(text=tr(f"{v['loiter_rad']:.0f} m loiter at {v['alt_rel']:.0f} m · wind {v['wind_speed']:.0f} m/s · "
                                 f"take-off {v['t_start']:.1f} h · day {v['day_of_year']} · "
                                 f"space = play/pause, [ ] = speed"))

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
        self.status.configure(text=tr("calculating…"))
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
            if MENU["open"]:
                self.root.after(80, poll)
                return
            if "p" in box:
                self.prog["value"] = box["p"][0]
                self.status.configure(text=tr(box["p"][1]))
            if th.is_alive():
                self.root.after(80, poll)
                return
            self.busy = False
            self.calc_btn.configure(state="normal")
            self.prog["value"] = 0
            if "err" in box:
                self.status.configure(text=tr("error, see the Report page"))
                self.pages["Report"].error = box["err"]
                messagebox.showerror(tr("Calculation failed"), box["err"][-800:])
                return
            self.res = box["res"]
            self._done_status()
            self.update_note()
            self.refresh_page()
        poll()

    def _done_status(self):
        best = max(self.res["cases"], key=lambda c: c["t_end"])
        self.status.configure(text=tr(f"done · longest flight {best['t_end'] / 60:.0f} min ({best['label']})"))

    # ------------------------------------------------------------ state
    def _load_state(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                d = json.load(f)
            self.params.load_values(d.get("params", {}))
            i18n.set_lang(d.get("lang", "en"))
            s = d.get("sel", {})
            for k in self.sel:
                if k in s:
                    self.sel[k] = s[k]
        except (OSError, ValueError):
            pass

    def _save_state(self):
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"params": self.params.values(), "sel": self.sel, "lang": i18n.lang}, f, indent=1)
        except OSError:
            pass

    def on_close(self):
        self._save_state()
        self.root.destroy()


# ====================================================================== Results
class ResultsPage:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        ttk.Button(bar, text=tr("Flight time vs take-off hour"), command=self.sweep).pack(side="left")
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
        self.fig.subplots_adjust(left=0.06, right=0.98, top=0.93, bottom=0.08, wspace=0.5 if i18n.lang == "ru" else 0.28, hspace=0.42)
        # (a) battery over the whole flight
        a = ax[0, 0]
        pick = [("No solar parts", 1, INK2, "-"), ("Panels fitted, MPPT off", 1, GHOST, "--"),
                ("Panels + P&O", 1, INK, ":"), ("Panels + HBWO", 1, SUN, "-"),
                ("C60 strips (to buy) + HBWO", 1, ADAPT, "-")]
        for lab, ai, col, ls in pick:
            c = next((c for c in res["cases"] if c["label"] == lab and c["autopilot"] == AUTOPILOTS[ai]), None)
            if c:
                e = c["end"]
                a.plot(e["t"] / 60, 100 * e["soc"], color=col, ls=ls, lw=1.6,
                       label=tr(f"{lab}  {c['t_end'] / 60:.1f} min"))
        a.axhline(v["reserve"], color=ADAPT, lw=0.8, ls="--")
        a.set_title(tr("Battery during the whole loiter (PID + MFAC)"), fontsize=9.5, loc="left")
        a.set_xlabel(tr("time, min"))
        a.set_ylabel(tr("state of charge, %"))
        a.legend(fontsize=7.5, loc="upper right")
        # (b) flight time of every case
        a = ax[0, 1]
        cs = res["cases"]
        labels = [tr(f"{c['label'].replace(' (what-if)', '')} · {'MFAC' if 'MFAC' in c['autopilot'] else 'PID'}") for c in cs]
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
        a.set_xlabel(tr("flight time to the reserve, min"))
        a.set_title(tr("Flight time (difference to no solar parts)"), fontsize=9.5, loc="left")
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
        a.set_title(tr("Loiter track, detailed window"), fontsize=9.5, loc="left")
        a.set_xlabel(tr("east, m"))
        a.set_ylabel(tr("north, m"))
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
                    a.text(t0, a.get_ylim()[1], tr(txt), fontsize=7, color=ADAPT, va="top")
            a.set_xlabel(tr("time, s"))
            a.set_title(tr(lab), fontsize=9.5, loc="left")
            a.legend(fontsize=7.5)
        # (f) trackers
        a = ax[1, 2]
        if mode != SOLAR_MODES[2]:
            a.plot(f1["t"], f1["p_avail"], color=INK2, lw=0.8, ls=":", label=tr("available (global MPP)"))
            for name, col in zip(TRACKERS, (SUN, "#3b5b7a", GOOD, GHOST)):
                s = res["flights"][(p_key, mode, 1)][1]
                a.plot(f1["t"], f1["P_" + name], color=col, lw=0.9,
                       label=tr(f"{SHORT[name]}  η {100 * s['eta_track'][name]:.1f} %"))
            a.legend(fontsize=7.5)
        a.set_title(tr("MPPT: harvested power"), fontsize=9.5, loc="left")
        a.set_xlabel(tr("time, s"))
        a.set_ylabel(tr("W"))
        if self.sweep_data:
            self._draw_sweep()
        thr = res["throttle"]
        st = thr[0.0]
        self.info.configure(text=tr(f"ESC check: 100 % throttle on a full 3S pack draws {st['i_motor']:.1f} A static "
                                 f"(ESC {v['esc_imax']:.0f} A) → keep THR_MAX ≤ {100 * thr['thr_for_esc']:.0f} % "
                                 f"or use a smaller prop.") + "   " + tr(NOTE_NO_RUDDER))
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
                                      ("C60 strips + HBWO", SOLAR_MODES[0], TRACKERS[0], C60)):
            fmode = SOLAR_MODES[2] if mode == SOLAR_MODES[2] else SOLAR_MODES[0]
            s = res["flights"][(panel, fmode, 1)][1]
            eta = s["eta_track"].get(trk, 0) if trk else 0
            out[lab] = [sim.endurance(dict(v, t_start=h, panel_set=panel), mode, trk, s["p_cruise"], eta)["t_end"] / 60
                        for h in hours]
        self.sweep_data = (hours, out)
        self.refresh()

    def _draw_sweep(self):
        hours, out = self.sweep_data
        a = self.fig.axes[1]
        a.clear()
        for (lab, ys), col in zip(out.items(), (GHOST, SUN, ADAPT)):
            a.plot(hours, ys, color=col, lw=1.6, marker="o", ms=3, label=tr(lab))
        a.set_xlabel(tr("take-off hour (local)"))
        a.set_ylabel(tr("flight time, min"))
        a.set_title(tr("Flight time vs take-off hour"), fontsize=9.5, loc="left")
        a.legend(fontsize=7.5)


# ====================================================================== Parameters
class ParamPage:
    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        ttk.Label(bar, text=tr("Double-click a value to edit it, then press Calculate.")).pack(side="left")
        ttk.Button(bar, text=tr("Reset to defaults"), command=self.reset).pack(side="right")
        ttk.Button(bar, text=tr("Load…"), command=self.load).pack(side="right", padx=4)
        ttk.Button(bar, text=tr("Save…"), command=self.save).pack(side="right")
        pw = ttk.PanedWindow(self.frame, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw)
        right = ttk.Frame(pw)
        pw.add(left, weight=3)
        pw.add(right, weight=2)
        cols = ("value", "unit", "source")
        self.tree = ttk.Treeview(left, columns=cols, show="tree headings")
        self.tree.heading("#0", text=tr("parameter"))
        self.tree.column("#0", width=390)
        for c, w in zip(cols, (150, 90, 330)):
            self.tree.heading(c, text=tr(c))
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self.edit)
        ttk.Label(right, text=tr("Mass budget (purchase list)"), font=("Helvetica", 12, "bold")).pack(anchor="w", padx=6, pady=(6, 2))
        self.parts = ttk.Treeview(right, columns=("model", "g", "tenge", "src"), show="headings", height=16)
        for c, t, w in (("model", "part", 260), ("g", "g", 50), ("tenge", "₸", 70), ("src", "mass from", 160)):
            self.parts.heading(c, text=tr(t))
            self.parts.column(c, width=w, anchor="w")
        self.parts.pack(fill="both", expand=True, padx=6)
        self.mass_lab = ttk.Label(right, text="", font=(MONO, 11), justify="left")
        self.mass_lab.pack(anchor="w", padx=6, pady=6)

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for g, items in self.app.params.groups.items():
            gid = self.tree.insert("", "end", text=tr(g), open=True)
            for p in items:
                self.tree.insert(gid, "end", iid=p["key"], text=tr(p["label"]),
                                 values=(tr(fmt(p["value"])), tr(p["unit"]), tr(p["source"])))
        self.parts.delete(*self.parts.get_children())
        v = self.app.params.values()
        total_price = 0
        for name, model, g, price, src, solar in PARTS + [CHARGER]:
            if name == "Solar panels":
                ps = PANEL_PRESETS[v["panel_set"]]
                g = ps["n"] * ps["mass_each"]
            total_price += price
            self.parts.insert("", "end", values=(f"{tr(name)}: {tr(model)}", f"{g:.0f}", f"{price:,}".replace(",", " "),
                                                 (tr("solar") + " · " if solar else "") + tr(src)))
        lines = []
        for mode in SOLAR_MODES:
            _r, m = mass_budget(v, mode)
            lines.append(f"{tr(mode):<30} {m * 1000:5.0f} {tr('g')}")
        lines.append(f"{tr('purchase list total'):<30} " + f"{total_price:,} ₸".replace(",", " "))
        self.mass_lab.configure(text="\n".join(lines))

    def edit(self, e):
        key = self.tree.focus()
        p = next((p for _g, p in self.app.params.all() if p["key"] == key), None)
        if p is None:
            return
        top = tk.Toplevel(self.frame)
        top.title(tr(p["label"]))
        top.transient(self.frame.winfo_toplevel())
        ttk.Label(top, text=f"{tr(p['label'])} [{tr(p['unit'])}]", padding=8).pack()
        if "choices" in p:
            pick = {"v": p["value"]}
            option_menu(top, p["choices"], p["value"], lambda o: pick.update(v=o))[0].pack(padx=10, pady=4)
        else:
            pick = None
            var = tk.StringVar(value=str(p["value"]))
            ent = ttk.Entry(top, textvariable=var, width=24)
            ent.pack(padx=10, pady=4)
            ent.focus_set()
            ent.select_range(0, "end")

        def ok(_e=None):
            val = pick["v"] if pick else var.get()
            try:
                self.app.params.set(key, val)
            except ValueError:
                messagebox.showerror(tr("Value"), tr("Not a number"), parent=top)
                return
            if key == "panel_set" and not val.startswith("Wing"):
                self.app.sel["panel"] = val
            top.destroy()
            self.refresh()
            self.app.update_note()
            self.app.status.configure(text=tr("value changed: press Calculate"))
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
        ttk.Label(bar, text=tr("★ best, red = worst.  Click a row to show that case in the animation.")).pack(side="left")
        ttk.Button(bar, text=tr("Export CSV…"), command=self.export).pack(side="right")
        cols = ("solar", "mppt", "ap", "mass", "load", "eta", "esun", "time", "diff")
        heads = ("solar parts", "MPPT", "autopilot", "mass, g", "load, W", "MPPT η, %", "solar, Wh", "flight, min",
                 "vs no solar")
        self.tree = ttk.Treeview(self.frame, columns=cols, show="tree headings", height=11)
        self.tree.heading("#0", text=tr("case"))
        self.tree.column("#0", width=230)
        for c, h, w in zip(cols, heads, (190, 70, 150, 70, 70, 80, 80, 90, 90)):
            self.tree.heading(c, text=tr(h))
            self.tree.column(c, width=w, anchor="e" if c not in ("solar", "mppt", "ap") else "w")
        self.tree.tag_configure("best", foreground=GOOD)
        self.tree.tag_configure("worst", foreground=BAD)
        self.tree.pack(fill="x", padx=6)
        self.tree.bind("<<TreeviewSelect>>", self.pick)
        ttk.Label(self.frame, text=tr("Autopilot on the detailed window (cost terms as MR2 eq. 30-31; lower is better)"),
                  font=("Helvetica", 12, "bold")).pack(anchor="w", padx=6, pady=(10, 2))
        cols2 = ("track", "effort", "alt", "xt", "spd", "load", "dt", "de")
        heads2 = ("tracking", "effort", "RMS alt, m", "RMS radial, m", "RMS speed, m/s", "load, W", "tracking vs PID",
                  "effort vs PID")
        self.tree2 = ttk.Treeview(self.frame, columns=cols2, show="tree headings", height=9)
        self.tree2.heading("#0", text=tr("flight"))
        self.tree2.column("#0", width=380)
        for c, h in zip(cols2, heads2):
            self.tree2.heading(c, text=tr(h))
            self.tree2.column(c, width=100, anchor="e")
        self.tree2.tag_configure("ref", foreground=INK2)
        self.tree2.pack(fill="x", padx=6)
        ttk.Label(self.frame, text=tr("MPPT trackers on the same light (detailed window, PID + MFAC flight)"),
                  font=("Helvetica", 12, "bold")).pack(anchor="w", padx=6, pady=(10, 2))
        cols3 = ("panels", "avail", "harv", "eta", "n")
        self.tree3 = ttk.Treeview(self.frame, columns=cols3, show="tree headings", height=8)
        self.tree3.heading("#0", text=tr("tracker"))
        self.tree3.column("#0", width=220)
        for c, h, w in zip(cols3, ("panels", "available, W", "harvested, W", "tracking η, %", "searches"),
                           (300, 100, 100, 100, 80)):
            self.tree3.heading(c, text=tr(h))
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
            self.tree.insert("", "end", iid=str(i), text=tr(c["label"]) + star, tags=tag, values=(
                tr(c["mode"]), SHORT.get(c["tracker"], c["tracker"]), c["autopilot"], f"{c['mass'] * 1000:.0f}",
                f"{c['p_load']:.1f}", f"{100 * c['eta']:.1f}" if c["eta"] else "–", f"{c['e_sun']:.2f}",
                f"{c['t_end'] / 60:.1f}", f"{(c['t_end'] - base) / 60:+.1f}"))
        v = res["values"]
        for (panel, mode, ai), (_a, s) in res["flights"].items():
            if ai == 1:
                continue
            s1 = res["flights"][(panel, mode, 1)][1]
            name = f"{'no solar parts' if mode == SOLAR_MODES[2] else ('C60 strips' if panel == C60 else 'purchased panels')}"
            for lab, ss in (("ArduPilot PID", s), ("PID + MFAC", s1)):
                dt = "" if ss is s else f"{100 * (ss['tracking'] / s['tracking'] - 1):+.1f} %"
                de = "" if ss is s else f"{100 * (ss['effort'] / s['effort'] - 1):+.1f} %"
                self.tree2.insert("", "end", text=tr(f"{name} · {lab} · {ss['mass'] * 1000:.0f} g"), values=(
                    f"{ss['tracking']:.2f}", f"{ss['effort']:.1f}", f"{ss['rms_alt']:.2f}", f"{ss['rms_xtrack']:.2f}",
                    f"{ss['rms_spd']:.2f}", f"{ss['p_load']:.1f}", dt, de))
        for lab, a, b in MR2_REF:
            self.tree2.insert("", "end", text=tr(lab), tags=("ref",), values=("", "", "", "", "", "", a, b))
        for panel in (v["panel_set"], C60):
            key = (panel, SOLAR_MODES[0], 1)
            if key not in res["flights"]:
                continue
            s = res["flights"][key][1]
            best = max(s["eta_track"].values())
            for name in TRACKERS:
                e = s["eta_track"][name]
                self.tree3.insert("", "end", text=SHORT[name], tags=("best",) if e == best else (), values=(
                    tr(PANEL_NAMES[panel == C60]), f"{s['p_avail']:.2f}",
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
            self.app.vars[k].set(tr(self.app._sel_label(k)))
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
        ttk.Button(bar, text=tr("Export TXT…"), command=self.export).pack(side="right")
        ttk.Button(bar, text=tr("Export window CSV…"), command=self.export_csv).pack(side="right", padx=4)
        self.txt = tk.Text(self.frame, wrap="none", font=(MONO, 11), background=PAPER, foreground=INK,
                           borderwidth=0, padx=12, pady=8)
        sb = ttk.Scrollbar(self.frame, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)

    def report(self):
        res = self.app.res
        if res is None:
            return self.error or tr("No result yet.")
        v = res["values"]
        L = []

        def add(key, **kw):
            L.append(tf(key, **kw))

        def names(panel, mode):
            return "no solar parts" if mode == SOLAR_MODES[2] else "C60 strips" if panel == C60 else "purchased panels"
        add("SOLAR FLYING WING · LOITER AROUND HOME · CALCULATION REPORT")
        L.append("=" * 72)
        add("\n1. Aircraft and mass budget")
        for mode in SOLAR_MODES:
            rows, m = mass_budget(v, mode)
            add("  {mode}: {g:.0f} g", mode=tr(mode), g=m * 1000)
        rows, m = mass_budget(v, SOLAR_MODES[0])
        for name, model, g, src in rows:
            add("    {name:<24} {g:6.0f} g   {model}  [{src}]", name=tr(name), g=g, model=tr(model), src=tr(src))
        AR = v["span"] ** 2 / v["area"]
        add("  wing: span {b} m, area {S} m², AR = b²/S = {AR:.2f}, CLα = 2πAR/(2+√(AR²+4)) = {cla:.2f} /rad",
            b=v["span"], S=v["area"], AR=AR, cla=2 * math.pi * AR / (2 + math.sqrt(AR * AR + 4)))
        L.append("  " + tr(NOTE_NO_RUDDER))
        add("\n2. Trim and power at the loiter (detailed window means)")
        for (panel, mode, ai), (_a, s) in res["flights"].items():
            add("  {name:<18} {ap:<22} m = {m:4.0f} g  ρ = {rho:.3f} kg/m³  α_trim = {a:.1f}°  D_trim = {D:.2f} N  "
                "P_load = {P:.1f} W", name=tr(names(panel, mode)), ap=AUTOPILOTS[ai], m=s["mass"] * 1000, rho=s["rho"],
                a=s["alpha_trim"], D=s["drag_trim"], P=s["p_load"])
        thr = res["throttle"]
        add("\n3. ESC check (full 3S pack, 100 % throttle)")
        for V, d in ((0.0, thr[0.0]), (v["v_cruise"], thr[v["v_cruise"]])):
            add("  V = {V:4.1f} m/s: thrust {T:.2f} N, motor {im:.1f} A, battery {ib:.1f} A, {rpm:.0f} rpm, {P:.0f} W",
                V=V, T=d["thrust"], im=d["i_motor"], ib=d["i_bat"], rpm=d["rpm"], P=d["p_in"])
        add("  ESC rating {i:.0f} A -> THR_MAX ≤ {thr:.0f} % on this prop", i=v["esc_imax"], thr=100 * thr["thr_for_esc"])
        add("\n4. Autopilot (ArduPlane LOITER, L1 + TECS + rate loops, MFAC per MR2)")
        L.append("  L1: a = ω² e_r + 2ζω ė_r + V_t²/R,  ω = 2π/NAVL1_PERIOD;  φ_c = atan(a/g)")
        L.append("  TECS: δ_t = T_ff + K(E_T,c − E_T + THR_DAMP·Ė_err) + I;  θ_c = (Ė_B,dem + I + PTCH_DAMP·ΔĖ_B)/(V g)")
        L.append("  MFAC: Δu = φ̂₃/(λ+φ̂₃²)[ρ(y_d − y) − ρφ̂₁Δy(k) − ρφ̂₂Δy(k−1)], u = u_PID + σ u_MFAC")
        for (panel, mode, ai), (_a, s) in res["flights"].items():
            if ai == 1:
                s0 = res["flights"][(panel, mode, 0)][1]
                add("  {name:<9} tracking {t0:.2f} -> {t1:.2f} ({dt:+.0f} %), effort {e0:.1f} -> {e1:.1f} ({de:+.0f} %), "
                    "RMS alt {a0:.2f} -> {a1:.2f} m, load {p0:.1f} -> {p1:.1f} W",
                    name=tf("no solar" if mode == SOLAR_MODES[2] else "C60" if panel == C60 else "panels"),
                    t0=s0["tracking"], t1=s["tracking"], dt=100 * (s["tracking"] / s0["tracking"] - 1),
                    e0=s0["effort"], e1=s["effort"], de=100 * (s["effort"] / s0["effort"] - 1),
                    a0=s0["rms_alt"], a1=s["rms_alt"], p0=s0["p_load"], p1=s["p_load"])
        add("\n5. MPPT (4 A buck, window V_bat + headroom ... V_oc)")
        add("  HBWO start: X_op = ub + lb − X; X_ad = X_op if r < α; z ← μz(1−z); X = X_ad if r9 < β else lb+(ub−lb)z")
        for panel in (v["panel_set"], C60):
            s = res["flights"][(panel, SOLAR_MODES[0], 1)][1]
            add("  {name}: available {p:.2f} W", name=tf("C60 strips" if panel == C60 else "purchased"), p=s["p_avail"])
            for k, e in s["eta_track"].items():
                add("     {name:<24} η = {eta:5.1f} %  searches {n}", name=tr(k), eta=100 * e, n=s["searches"].get(k, 0))
        add("\n6. Endurance (until the battery reserve)")
        for c in res["cases"]:
            add("  {name:<28} {trk:<5} {ap:<22} {t:6.1f} min   solar {e:.2f} Wh   load {p:.1f} W", name=tr(c["label"]),
                trk=SHORT.get(c["tracker"], c["tracker"]), ap=c["autopilot"], t=c["t_end"] / 60, e=c["e_sun"], p=c["p_load"])
        pr = self.app.pages["Panels"].res
        if pr:
            add("\nPanel choice: no solar parts {t:.1f} min, free wing area {a:.3f} m²", t=pr["base"] / 60, a=pr["area"])
            for c in pr["rows"]:
                add("  {name:<26} {n:>2} of {top:<2} pcs  {m:4.0f} g  sun {s:5.2f} W  {t:5.1f} min ({g:+5.1f})  {c:8.0f} KZT",
                    name=tr(c["model"]["name"]), n=c["n"], top=c["top"], m=c["mass"], s=c["p_sun"], t=c["t"] / 60,
                    g=c["gain"], c=c["cost"])
        sr = self.app.stab_res
        add("\n7. Pitch stabilisation: fuzzy pilot of the bachelor coursework (СРС1 ИСУТП)")
        if sr is None:
            add("  open the Stabilisation page to run it")
        else:
            from . import stab
            for c, au in sr["audit"].items():
                add("  {name:<32} {n} rules, {u} unique, {c} of {tot} input combinations covered", name=tr(c),
                    n=au["n_rules"], u=au["unique"], c=au["total"] - len(au["missing"]), tot=au["total"])
            add("  spot checks: inputs [α, γ, vz, disturbance] -> [Δθ, rate]")
            for name, d in sr["tests"].items():
                rep = tf("report {a:+.2f} {b:+.2f}  ", a=d["report"][0], b=d["report"][1]) if d["report"] else ""
                add("    {name:<46} {x:<18} {rep}as submitted {a:+.2f} {b:+.2f}  corrected {c:+.2f} {d:+.2f}",
                    name=tr(name), x=str(d["x"]), rep=rep, a=d["original"][0], b=d["original"][1],
                    c=d["corrected"][0], d=d["corrected"][1])
            add("  flights (RMS γ, share of time |γ| < 3°, max α, min V, Δh, time above the stall angle)")
            for (si, c), (_a, sm) in sr["runs"].items():
                add("    {scen:<38} {c:<20} {rms:5.1f}° {band:4.0f} %  {amax:5.1f}°  {vmin:5.1f} m/s  {dh:+6.1f} m  "
                    "{stall:4.1f} s", scen=tr(stab.SCENARIOS[si][0]), c=tr(stab.SHORT_C[c]), rms=sm["rms_gam"],
                    band=100 * sm["band"], amax=sm["max_alpha"], vmin=sm["min_V"], dh=sm["dh"], stall=sm["stall"])
        add("\n8. Inputs")
        for g, items in self.app.params.groups.items():
            L.append(f"  [{tr(g)}]")
            for p in items:
                add("    {label:<48} {val:>12} {unit:<10} {src}", label=tr(p["label"]), val=tr(fmt(p["value"])),
                    unit=tr(p["unit"]), src=tr(p["source"]))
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
    sys.setswitchinterval(0.0005)      # the calculation thread gives way sooner: the window answers while it runs
    root = tk.Tk()
    App(root)
    root.mainloop()
