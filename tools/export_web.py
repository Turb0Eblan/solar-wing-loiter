"""Build web/index.html: the animation as one self-contained HTML file, with the default run inside.

    python tools/export_web.py            # default parameters
    python tools/export_web.py my.json    # parameters saved from the app (Parameters -> Save)
"""
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from solarwing.params import Params, SOLAR_MODES, TRACKERS, AUTOPILOTS, PANEL_PRESETS  # noqa: E402
from solarwing import sim  # noqa: E402
from solarwing.pv import String  # noqa: E402
from solarwing.aircraft import G  # noqa: E402
from solarwing.i18n import RU  # noqa: E402

STEP = 2          # 10 Hz log -> 5 Hz in the file
FIELDS = ["t", "N", "E", "h", "V", "phi", "phi_c", "psi", "thr", "da", "de", "p_load", "p_motor", "i_motor", "rpm",
          "p_avail", "wn", "we", "xtrack", "light", "sun_el", "sun_az", "v_bat", "mass", "u_mf_roll", "u_mf_pitch",
          "u_mf_t1", "u_mf_t2", "phi3_roll", "phi3_t1", "cloud"]


def r(x, d=3):
    return round(float(x), d)


def pack_flight(arr, with_solar):
    out = {k: [r(x, 4 if k in ("phi", "phi_c", "psi", "da", "de", "sun_el", "sun_az") else 3)
               for x in arr[k][::STEP]] for k in FIELDS}
    out["l1"] = [1 if m == "capture" else 0 for m in arr["l1_mode"][::STEP]]
    if with_solar:
        for name in TRACKERS:
            out["P_" + name] = [r(x) for x in arr["P_" + name][::STEP]]
            out["V_" + name] = [r(x, 2) for x in arr["V_" + name][::STEP]]
        curves = []
        for c in arr["curve"][::STEP]:
            V, P, lo, hi = c
            k = list(range(0, len(V), 2))
            curves.append([[r(V[i], 2) for i in k], [r(P[i], 3) for i in k], r(lo, 2)])
        out["curve"] = curves
        out["pop"] = [[[r(x, 2) for x in p[0]], 1 if p[1] == "search" else 0, r(p[2], 2)] for p in arr["pop"][::STEP]]
        out["fx"] = [("init" if "r9" in f else "fall" if "step" in f else "exploit" if "LF" in f else "explore")
                     for f in arr["formula"][::STEP]]
        out["shade"] = [[r(x, 2) for x in s] for s in arr["shade_p"][::STEP]]
    return out


def main():
    p = Params()
    if len(sys.argv) > 1:
        with open(sys.argv[1], encoding="utf-8") as f:
            p.load_values(json.load(f))
    res = sim.run_all(p)
    v = res["values"]
    data = {"values": v, "trackers": list(TRACKERS), "autopilots": list(AUTOPILOTS), "modes": list(SOLAR_MODES),
            "flights": {}, "cases": [], "throttle_esc": res["throttle"]["thr_for_esc"], "panels": {}}
    for (panel, mode, ai), (arr, s) in res["flights"].items():
        key = ("c60" if panel == sim.C60 else "bought") + "|" + ("nosolar" if mode == SOLAR_MODES[2] else "solar") + f"|{ai}"
        summ = {k: s[k] for k in ("mass", "rho", "p_load", "tracking", "effort", "rms_alt", "rms_xtrack", "p_avail")}
        summ["eta"] = s["eta_track"]
        summ["searches"] = s["searches"]
        data["flights"][key] = {"a": pack_flight(arr, mode != SOLAR_MODES[2]), "s": summ}
    for panel, name in ((v["panel_set"], "bought"), (sim.C60, "c60")):
        ps = PANEL_PRESETS[panel]
        data["panels"][name] = {"n": ps["n"], "stc": String(ps).stc_power, "label": panel,
                                "eff": ps.get("eff") or v["mppt_eff"], "boost": bool(ps.get("boost")),
                                "strips": ps.get("strips")}
    for c in res["cases"]:
        e = c["end"]
        k = max(1, len(e["t"]) // 160)
        data["cases"].append(dict(label=c["label"], mode=c["mode"], tracker=c["tracker"], autopilot=c["autopilot"],
                                  panel="c60" if c["panel"] == sim.C60 else "bought", mass=r(c["mass"], 4),
                                  p_load=r(c["p_load"], 2), eta=r(c["eta"], 4), t_end=r(c["t_end"], 1),
                                  e_sun=r(c["e_sun"], 3),
                                  soc_t=[r(x / 60, 2) for x in e["t"][::k]], soc=[r(x, 4) for x in e["soc"][::k]]))
    data["v_stall"] = {}
    for key, f in data["flights"].items():
        m, rho = f["s"]["mass"], f["s"]["rho"]
        data["v_stall"][key] = r(math.sqrt(2 * m * G / (rho * v["area"] * v["clmax"])), 2)
    tpl = os.path.join(ROOT, "web", "template.html")
    with open(tpl, encoding="utf-8") as f:
        html = f.read()
    blob = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    html = html.replace("/*DATA*/null", blob)
    html = html.replace("/*RU*/{}", json.dumps(RU["ui"], separators=(",", ":"), ensure_ascii=False))
    out = os.path.join(ROOT, "web", "index.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"wrote {out}  ({len(html) / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
