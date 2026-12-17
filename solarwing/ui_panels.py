"""Panels page: catalogue of panels that can be bought, the best number of each, flight time and price."""
import csv
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.patches import Polygon

from . import panels
from .i18n import tr
from .layout import leading, rear, pack
from .style import INK, INK2, SUN, ADAPT, GHOST, FAINT, PAPER, GOOD, BAD, mix
from .ui_anim import HALF, POD, MENU, option_menu

COLS = (("n", "pieces", 60), ("top", "fit on wing", 75), ("wire", "wiring", 90), ("board", "MPPT board", 95),
        ("mass", "aircraft, g", 75), ("sun", "from the sun, W", 105), ("time", "flight, min", 80),
        ("gain", "vs no solar, min", 110), ("cost", "price, KZT", 85), ("per", "KZT per extra min", 125))


def wiring(c):
    """Pieces in series x strings in parallel."""
    return f"{c['n'] // c['np']}S{c['np']}P"


class PanelsPage:
    def __init__(self, parent, app):
        self.app = app
        self.res = None
        self.busy = False
        self.tags = {}
        self.conv = panels.CONVERTERS[2]
        self.frame = ttk.Frame(parent)
        bar = ttk.Frame(self.frame, padding=(6, 4))
        bar.pack(side="top", fill="x")
        self.btn = ttk.Button(bar, text=tr("Find the best panels"), command=self.run)
        self.btn.pack(side="left")
        ttk.Label(bar, text=tr("MPPT board:")).pack(side="left", padx=(12, 3))
        om, self.conv_var = option_menu(bar, panels.CONVERTERS, self.conv, self._conv, 24)
        om.pack(side="left")
        ttk.Label(bar, text=tr("Budget, KZT (0 = no limit):")).pack(side="left", padx=(12, 3))
        self.budget = tk.StringVar(value="0")
        ttk.Entry(bar, textvariable=self.budget, width=8).pack(side="left")
        ttk.Button(bar, text=tr("Export CSV…"), command=self.export).pack(side="right")
        self.info = ttk.Label(bar, text="", foreground=INK2)
        self.info.pack(side="left", padx=12)
        self.answer = ttk.Label(self.frame, text=tr("Press the button: every model is laid out on the wing and flown."),
                                font=("Helvetica", 13, "bold"), padding=(8, 4), justify="left")
        self.answer.pack(side="top", fill="x")
        self.tree = ttk.Treeview(self.frame, columns=[c[0] for c in COLS], show="tree headings",
                                 height=len(panels.CATALOG))
        self.tree.heading("#0", text=tr("model"))
        self.tree.column("#0", width=230)
        for key, head, w in COLS:
            self.tree.heading(key, text=tr(head))
            self.tree.column(key, width=w, anchor="e")
        self.tree.tag_configure("plus", foreground=GOOD)
        self.tree.tag_configure("minus", foreground=BAD)
        self.tree.tag_configure("none", foreground=GHOST)
        self.tree.pack(side="top", fill="x", padx=6)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._pick())
        ttk.Label(self.frame, foreground=INK2, padding=(8, 2), text=tr(
            "~ mass is estimated, not published. Prices without delivery, from shop pages of December 2026; "
            "the step-up board is an estimate.")).pack(side="top", anchor="w")
        self.fig = Figure(figsize=(12, 4))
        self.canvas = FigureCanvasTkAgg(self.fig, self.frame)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def take(self, old):
        """Results of the same page in the other language."""
        self.res, self.conv = old.res, old.conv
        self.conv_var.set(tr(self.conv))
        self.budget.set(old.budget.get())

    def _conv(self, val):
        self.conv = val

    def _budget(self):
        try:
            return max(0.0, float(self.budget.get().replace(" ", "").replace(",", ".")))
        except ValueError:
            self.budget.set("0")
            return 0.0

    # ------------------------------------------------------------ calculation
    def run(self):
        if self.busy:
            return
        self.busy = True
        self.btn.configure(state="disabled")
        v, conv, budget, box = self.app.params.values(), self.conv, self._budget(), {}

        def work():
            try:
                box["res"] = panels.optimise(v, conv, budget, lambda f, m="": box.update(p=(f, m)))
            except Exception:  # noqa: BLE001
                box["err"] = traceback.format_exc()
        th = threading.Thread(target=work, daemon=True)
        th.start()

        def poll():
            if MENU["open"]:
                self.app.root.after(100, poll)
                return
            here = self.app.pages["Panels"]            # the page is rebuilt when the language changes
            if "p" in box and here is self:
                self.info.configure(text=f"{100 * box['p'][0]:.0f} %  " + tr(box["p"][1]))
            if th.is_alive():
                self.app.root.after(100, poll)
                return
            self.busy = False
            if "err" in box:
                messagebox.showerror(tr("Calculation failed"), box["err"][-800:])
            else:
                here.res = box["res"]
            if here is self:
                self.btn.configure(state="normal")
                self.info.configure(text="")
            here.refresh()
        poll()

    # ------------------------------------------------------------ view
    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        r = self.res
        if r is None:
            self._draw()
            return
        if r["best"]:
            b, w = r["best"], r["value"]
            txt = tr("Longest flight:") + " " + self._say(b)
            if w is not b:
                txt += "\n" + tr("Cheapest extra minute:") + " " + self._say(w)
        else:
            txt = tr("No set pays for its own mass: the longest flight is without panels.")
        self.answer.configure(text=txt)
        shown = set()
        self.tags = {m["key"]: "none" for m in panels.CATALOG}
        for c in r["rows"]:
            m = c["model"]
            shown.add(m["key"])
            self.tags[m["key"]] = "plus" if c["gain"] > 0.1 else "minus"
            self.tree.insert("", "end", iid=m["key"], tags=(self.tags[m["key"]],),
                             text=tr(m["name"]) + (" ~" if m["est"] else "") + (" ★" if c is r["best"] else ""), values=(
                c["n"], c["top"], wiring(c), tr("step-up" if c["boost"] else "step-down"), f"{c['mass']:.0f}",
                f"{c['p_sun']:.2f}", f"{c['t'] / 60:.1f}", f"{c['gain']:+.1f}", f"{c['cost']:,.0f}".replace(",", " "),
                f"{c['per_min']:,.0f}".replace(",", " ") if c["per_min"] else "–"))
        for m in panels.CATALOG:
            if m["key"] not in shown:
                self.tree.insert("", "end", iid=m["key"], text=tr(m["name"]), tags=("none",), values=(
                    "–", r["curves"][m["key"]][0], tr("no fit"), "", "", "", "", "", "", ""))
        if r["rows"]:
            self.tree.selection_set(r["rows"][0]["model"]["key"])
        self._draw()

    def _say(self, c):
        return (tr(c["model"]["name"]) + f": {c['n']} " + tr("pcs") + f", {wiring(c)}, {c['t'] / 60:.1f} " + tr("min")
                + f" ({c['gain']:+.1f}), " + f"{c['cost']:,.0f} ".replace(",", " ") + tr("KZT"))

    def _pick(self):
        """Row colours are unreadable on the selection colour, so the selected row drops its tag."""
        for key, tag in self.tags.items():
            self.tree.item(key, tags=() if key in self.tree.selection() else (tag,))
        self._draw()

    def _draw(self):
        self.fig.clear()
        r = self.res
        if r is None:
            self.canvas.draw_idle()
            return
        a, w = self.fig.subplots(1, 2, gridspec_kw={"width_ratios": (1, 1.25)})
        self.fig.subplots_adjust(left=0.05, right=0.99, top=0.9, bottom=0.14, wspace=0.08)
        pick = (self.tree.selection() or [None])[0]
        for key, (_top, pts) in r["curves"].items():
            if not pts:
                continue
            on = key == pick
            a.plot([c["n"] for c in pts], [c["t"] / 60 for c in pts], color=ADAPT if on else GHOST, lw=2 if on else 0.9,
                   marker="o", ms=5 if on else 2.5, zorder=3 if on else 2,
                   label=tr(panels.BY_KEY[key]["name"]) if on else None)
        a.axhline(r["base"] / 60, color=INK, lw=1, ls="--", label=tr("no solar parts"))
        a.set_xlabel(tr("number of pieces"))
        a.set_title(tr("Flight time, min, and number of panels (grey: other models)"), fontsize=9.5, loc="left")
        a.legend(fontsize=8)
        # wing with the layout
        w.set_aspect("equal")
        w.axis("off")
        c = next((c for c in r["rows"] if c["model"]["key"] == pick), None)
        for sg in (-1, 1):
            w.add_patch(Polygon([(sg * x, z) for x, z in HALF], fc=PAPER, ec=INK, lw=1.2))
            xs = list(range(62, 400, 4))
            w.add_patch(Polygon([(sg * x, leading(x)) for x in xs] + [(sg * x, rear(x)) for x in reversed(xs)],
                                fc=FAINT, ec="none"))
            if pick:
                m = panels.BY_KEY[pick]
                for i, q in enumerate(pack(m["w"], m["h"])):
                    used = c is not None and i < c["n"] // 2
                    w.add_patch(Polygon([(sg * x, z) for x, z in q], fc=mix(PAPER, SUN, 0.6) if used else "none",
                                        ec=INK if used else GHOST, lw=1, ls="-" if used else ":"))
            w.add_patch(Polygon([(sg * x, z) for x, z in POD], fc=PAPER, ec=INK, lw=1.2))
        w.set_xlim(-415, 415)
        w.set_ylim(-240, 150)
        w.set_title(tr("Layout: filled = fitted, dotted = there is room but it does not pay"), fontsize=9.5, loc="left")
        self.canvas.draw_idle()

    def export(self):
        if self.res is None:
            return
        f = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not f:
            return
        with open(f, "w", newline="", encoding="utf-8") as fh:
            out = csv.writer(fh)
            out.writerow(["model", "pieces", "fit", "wiring", "board", "aircraft_g", "sun_W", "flight_min", "gain_min",
                          "price_KZT", "KZT_per_min", "detailed", "source"])
            for _key, (top, pts) in self.res["curves"].items():
                for c in pts:
                    out.writerow([c["model"]["name"], c["n"], top, wiring(c), "step-up" if c["boost"] else "step-down",
                                  round(c["mass"]), round(c["p_sun"], 2), round(c["t"] / 60, 2), round(c["gain"], 2),
                                  round(c["cost"]), round(c["per_min"]) if c["per_min"] else "", c["detailed"],
                                  c["model"]["src"]])
