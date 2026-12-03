"""Search of the MFAC steps ρ and weights λ (MR2 tuned them by trial and error; this does it on a grid).

Cost of a set = mean over seeds of  tracking / tracking_PID + 0.5 · effort / effort_PID + 2 · power / power_PID
                                     + chatter / chatter_PID   (rate of throttle and pitch demand),
on the default disturbance scenario. Coordinate descent: one parameter at a time over a log grid.

    python tools/tune_mfac.py            # prints the best values to put in solarwing/params.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solarwing.params import Params, SOLAR_MODES  # noqa: E402
from solarwing import sim  # noqa: E402

SEEDS = (7, 21, 33)
KEYS = ["mf_rho_roll", "mf_rho_pitch", "mf_rho_tecs1", "mf_rho_tecs2",
        "mf_lam_roll", "mf_lam_pitch", "mf_lam_tecs1", "mf_lam_tecs2"]
GRID = {"rho": [0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2],
        "lam": [0.05, 0.1, 0.3, 1.0, 3.0]}


def score(v, base):
    s = 0.0
    for sd in SEEDS:
        vv = dict(v, seed=sd, t_window=180.0)
        _a, r = sim.fly(vv, True, SOLAR_MODES[2])
        bt, be, bp, bc = base[sd]
        s += r["tracking"] / bt + 0.5 * r["effort"] / be + 2.0 * r["p_load"] / bp + r["chatter"] / bc
    return s / len(SEEDS)


def main():
    v = Params().values()
    base = {}
    for sd in SEEDS:
        _a, r = sim.fly(dict(v, seed=sd, t_window=180.0), False, SOLAR_MODES[2])
        base[sd] = (r["tracking"], r["effort"], r["p_load"], r["chatter"])
    best = score(v, base)
    print(f"start {best:.3f} (PID alone = 4.5)")
    for _pass in range(2):
        for k in KEYS:
            grid = GRID["rho" if "rho" in k else "lam"]
            for x in grid:
                trial = dict(v, **{k: x})
                s = score(trial, base)
                if s < best - 1e-4:
                    best, v = s, trial
                    print(f"  {k} = {x}  ->  {best:.3f}")
    print("\nbest:", {k: v[k] for k in KEYS}, f"cost {best:.3f}")


if __name__ == "__main__":
    main()
