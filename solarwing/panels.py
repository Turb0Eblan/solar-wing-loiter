"""Which solar panels, and how many, keep this wing in the air the longest, and at what price.

Every model of the catalogue is laid out on the real half-wing outline (no panel on the pod or on an elevon),
wired in every possible way that the MPPT board accepts, and flown until the battery reserve:

    mass -> cruise power (mean of detailed flights at several masses) -> endurance with the sun on each panel

The best set of each model is then repeated with a full detailed flight and the HBWO tracker.
"""
import math

import numpy as np

from . import sim
from .layout import pack, free_area  # noqa: F401
from .params import PANEL_PRESETS, SOLAR_MODES, TRACKERS, mass_budget

PURCHASED = list(PANEL_PRESETS)[0]
V_UP_MIN = 3.0              # V, a step-up board needs at least this much from the panels
V_IN_MAX = 28.0             # V, input limit assumed for the 4 A buck board
ETA_SCREEN = 0.95           # tracking efficiency during the screening; the winners use the simulated one
CONVERTERS = ("Step-down (purchased board)", "Step-up (to be bought)", "Any board")
BOARDS = {                  # mass g, price tenge
    "buck": dict(name="step-down 4 A (purchased)", mass=18.0, kzt=2656, eff=None),
    "boost": dict(name="step-up MPPT for 3S (estimate)", mass=20.0, kzt=7000, eff=0.85),
}

VOLTAIC = "voltaicsystems.com/solar-panels"
# w x h mm, electrical data at 1000 W/m² and 25 °C, mass g and price for ONE piece. cell = True: a bare cell strip,
# wired in series into one group per half-wing. usd or kzt. est lists what is estimated rather than published.
CATALOG = [
    dict(key="tzt", name="TZT 70x70, 0.55 W", w=70, h=70, voc=6.6, isc=0.12, vmp=5.5, imp=0.10, ns=11, mass=9.0,
         kzt=388, est="mass", src="purchase list"),
    dict(key="p121", name="Voltaic P121, 2 V", w=52, h=52, voc=2.9, isc=0.18, vmp=2.5, imp=0.17, ns=4, mass=8.0,
         usd=5.50, est="", src=VOLTAIC),
    dict(key="p122", name="Voltaic P122, 6 V", w=52, h=52, voc=7.3, isc=0.07, vmp=6.2, imp=0.06, ns=10, mass=8.0,
         usd=6.00, est="", src=VOLTAIC),
    dict(key="p123", name="Voltaic P123, 6 V", w=66, h=66, voc=7.3, isc=0.12, vmp=6.2, imp=0.11, ns=10, mass=14.0,
         usd=9.00, est="", src=VOLTAIC),
    dict(key="p124", name="Voltaic P124, 6 V", w=66, h=113, voc=7.3, isc=0.23, vmp=6.2, imp=0.22, ns=10, mass=32.0,
         usd=14.00, est="", src=VOLTAIC),
    dict(key="p126", name="Voltaic P126, 6 V", w=112, h=136, voc=8.7, isc=0.37, vmp=7.5, imp=0.35, ns=12, mass=79.0,
         usd=21.00, est="", src=VOLTAIC),
    dict(key="mpt75", name="PowerFilm MPT6-75 film", w=114, h=73, voc=8.0, isc=0.064, vmp=6.0, imp=0.05, ns=10,
         mass=2.3, usd=11.22, est="", src="powerfilmsolar.com"),
    # the maker gives 2.83 g, less than the film volume allows: twice the MPT6-75 is used
    dict(key="mpt150", name="PowerFilm MPT6-150 film", w=114, h=146, voc=8.0, isc=0.128, vmp=6.0, imp=0.10, ns=10,
         mass=4.6, usd=22.43, est="mass", src="powerfilmsolar.com"),
    dict(key="sm531", name="ANYSOLAR SM531K10TFS", w=89, h=65, voc=6.91, isc=0.218, vmp=5.58, imp=0.205, ns=10,
         mass=13.0, usd=24.81, est="mass", src="digikey.com"),
    # back-contact cells: the pads are on two opposite edges, so a cell can only be cut into strips 125 mm long.
    # Mass: 10.2 g for a whole cell with its laminate.
    dict(key="c60", name="SunPower C60, whole cell", w=125, h=125, voc=0.687, isc=6.3, vmp=0.582, imp=5.93, ns=1,
         mass=10.2, usd=2.99, est="mass", src="tindie.com (10 pcs)", cell=1),
    dict(key="c60_2", name="SunPower C60, 1/2 strips", w=125, h=62.5, voc=0.687, isc=3.15, vmp=0.582, imp=2.965,
         ns=1, mass=5.1, usd=2.99 / 2, est="mass", src="tindie.com (10 pcs)", cell=2),
    dict(key="c60_3", name="SunPower C60, 1/3 strips", w=125, h=41.7, voc=0.687, isc=2.1, vmp=0.582, imp=1.977,
         ns=1, mass=3.4, usd=2.99 / 3, est="mass", src="tindie.com (10 pcs)", cell=3),
]
BY_KEY = {m["key"]: m for m in CATALOG}


def place(model, per_side):
    """(x, y, width) in metres of the pieces on the right half."""
    out = []
    for q in pack(model["w"], model["h"])[:per_side]:
        xs = [p[0] for p in q]
        out.append((sum(p[1] for p in q) / 4000, sum(xs) / 4000, (max(xs) - min(xs)) / 1000))
    return out


# ---------------------------------------------------------------- one set of panels
def make_set(model, n, np_, boost, rate):
    """Preset for sim: n pieces, np_ strings in parallel. Cost includes the MPPT board."""
    right = place(model, n // 2)
    left = [(x, -y, w) for x, y, w in right]
    k = 1
    if model.get("cell"):
        if np_ == 1:                 # one string over the whole wing, a bypass diode for each half
            k, units = n // 2, [min(left, key=lambda p: -p[1]), min(right, key=lambda p: p[1])]
        else:                        # each half is its own string
            k, units = n // 2, [min(left, key=lambda p: -p[1]), min(right, key=lambda p: p[1])]
    elif np_ % 2 == 0:               # whole strings on one side: a shadow spoils only that side
        units = left + right
    else:
        units = [p for pair in zip(left, right) for p in pair]
    whole = math.ceil(n / model["cell"]) if model.get("cell") else n
    each = model.get("kzt") or model["usd"] * rate
    pieces = whole * each * (model.get("cell") or 1)
    board = BOARDS["boost" if boost else "buck"]
    return dict(n=len(units), np=np_, voc=model["voc"] * k, isc=model["isc"], vmp=model["vmp"] * k, imp=model["imp"],
                ns=model["ns"] * k, area=model["w"] * model["h"] / 1e6, mass_each=n * model["mass"] / len(units),
                note=model["name"], layout=units, boost=boost, board=board["mass"], eff=board["eff"], pieces=n,
                cost=pieces + board["kzt"], stc=n * model["vmp"] * model["imp"])


def wirings(model, n, conv):
    """(strings in parallel, step-up?) that the board can use."""
    for np_ in ([1, 2] if model.get("cell") else [p for p in range(1, n + 1) if n % p == 0]):
        s = n // np_
        vmp, voc = s * model["vmp"], s * model["voc"]
        if conv != CONVERTERS[1] and vmp >= 12.6 and voc <= V_IN_MAX:
            yield np_, False
        if conv != CONVERTERS[0] and V_UP_MIN <= vmp and voc <= 10.5:
            yield np_, True


# ---------------------------------------------------------------- search
def optimise(v, conv=CONVERTERS[2], budget=0.0, progress=None):
    """All models, all counts. Returns dict(base, rows, best, value, curves, area)."""
    say = progress or (lambda f, m="": None)
    v = dict(v)
    loads = []
    grid = (0, 40, 80, 120, 170, 230)
    for i, dm in enumerate(grid):
        say(0.4 * i / len(grid), "cruise power at several masses")
        loads.append(sim.cruise_power(v, True, dm))
    m0 = mass_budget(v, SOLAR_MODES[2])[1] * 1000
    base = sim.endurance(v, SOLAR_MODES[2], None, loads[0], 0)["t_end"]
    cands, curves, flights = [], {}, []
    for i, m in enumerate(CATALOG):
        say(0.3 + 0.3 * i / len(CATALOG), m["name"])
        top = 2 * len(pack(m["w"], m["h"]))
        pts = []
        for n in range(2, top + 1, 2):
            best = None
            for np_, boost in wirings(m, n, conv):
                ps = make_set(m, n, np_, boost, v["usd_kzt"])
                extra = n * m["mass"] + ps["board"]
                if (budget and ps["cost"] > budget) or extra > grid[-1]:
                    continue
                p = float(np.interp(extra, grid, loads))
                r = sim.endurance(dict(v, panel_set=ps), SOLAR_MODES[0], TRACKERS[0], p, ETA_SCREEN, dt=15.0)
                c = dict(model=m, n=n, np=np_, boost=boost, ps=ps, mass=m0 + extra, t=r["t_end"], p_load=p,
                         p_sun=r["e_sun"] * 3600 / r["t_end"], eta=ETA_SCREEN, top=top, cost=ps["cost"], detailed=False)
                if best is None or c["t"] > best["t"]:
                    best = c
            if best:
                pts.append(best)
        curves[m["key"]] = (top, pts)
        if pts:                      # the two best counts are worth a detailed flight, unless the model is hopeless
            lead = sorted(pts, key=lambda c: -c["t"])[:2]
            flights += lead if lead[0]["t"] > base - 180 else []
    for i, c in enumerate(flights):
        say(0.6 + 0.4 * i / len(flights), "detailed flight: " + c["model"]["name"])
        vv = dict(v, panel_set=c["ps"])
        _a, s = sim.fly(vv, True, SOLAR_MODES[0])
        c["eta"] = s["eta_track"][TRACKERS[0]]
        r = sim.endurance(vv, SOLAR_MODES[0], TRACKERS[0], c["p_load"], c["eta"])
        c.update(t=r["t_end"], p_sun=r["e_sun"] * 3600 / r["t_end"], detailed=True)
    for _top, pts in curves.values():
        for c in pts:
            c["gain"] = (c["t"] - base) / 60
            c["per_min"] = c["cost"] / c["gain"] if c["gain"] > 0.1 else None
        if pts:
            cands.append(max(pts, key=lambda c: (c["detailed"], c["t"])))
    cands.sort(key=lambda c: -c["t"])
    good = [c for c in cands if c["per_min"]]
    return dict(base=base, rows=cands, curves=curves, area=free_area(), conv=conv, budget=budget,
                best=cands[0] if good else None, value=min(good, key=lambda c: c["per_min"]) if good else None)
