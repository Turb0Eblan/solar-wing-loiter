"""Pitch stabilisation with the fuzzy pilot of the bachelor coursework (СРС1 ИСУТП, PlaneFuzzy.fis).

The fuzzy system has four inputs: angle of attack α, flight path angle to the horizon γ ("Горизонт"),
vertical speed and the disturbance level (0..10 points). It has two outputs: the pitch correction Δθ (deg)
and the rate of change (deg/s). Here it flies the Rainbow wing in the vertical plane with the motor at
cruise throttle, as in the coursework, and is compared with ArduPilot FBWA (pitch held at trim).

How the two outputs move the elevons: the pitch-rate demand is Δθ/τ, limited to |rate| × rate scale, and
it goes into the ArduPilot pitch rate loop (AP_PitchController shape). The rate scale (default 4) maps the
±5 °/s of the An-2 study to the faster small wing; it is an assumption and is listed in Parameters.

Three controllers fly every scenario:
  "Fuzzy pilot (coursework .fis)": the file as submitted, α fed as measured;
  "Fuzzy pilot (corrected)": vertical-speed terms where the text puts them, full rule base with stall
      protection, α fed relative to the trim angle of attack (see build_corrected);
  "ArduPilot FBWA, hands off": stick centred, so the pitch demand is the trim pitch, the same rate loop and the
      same fixed throttle. It holds the attitude, not the path: the reference without path stabilisation.
"""
import itertools
import math
import os
import random

import numpy as np

from .aircraft import Airframe, Prop, G
from .autopilot import RateLoop, clamp
from .fuzzy import FIS
from .params import SOLAR_MODES, mass_budget, air_density
from .sim import trim

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
FIS_ORIGINAL = os.path.join(DATA, "PlaneFuzzy_original.fis")
FIS_CORRECTED = os.path.join(DATA, "PlaneFuzzy_corrected.fis")

CONTROLLERS = ("Fuzzy pilot (coursework .fis)", "Fuzzy pilot (corrected)", "ArduPilot FBWA, hands off")
SHORT_C = {CONTROLLERS[0]: "fuzzy, as submitted", CONTROLLERS[1]: "fuzzy, corrected", CONTROLLERS[2]: "FBWA, hands off"}

# name, start γ (deg), start α (deg, None = trim), disturbance level (points), vertical gust (m/s at 5 s), note
SCENARIOS = [
    ("Report test 1: γ +4°, α −5°, wind 5", 4.0, -5.0, 5, 0.0,
     "inputs of test 1 in the report (figure 12): path 4° above the horizon, α −5°, wind 5 points"),
    ("Report test 2: γ −7°, α +10°, wind 5", -7.0, 10.0, 5, 0.0,
     "inputs of test 2 (figure 14): path 7° below the horizon, α +10°, wind 5 points"),
    ("Upset: 25° dive", -25.0, None, 3, 0.0, "recovery from a 25° dive at trim α"),
    ("Level flight, 4 m/s up-gust, wind 5", 0.0, None, 5, 4.0, "trimmed level flight, 1 − cos up-gust of 4 m/s at 5 s"),
    ("Storm, 9 points", 0.0, None, 9, -4.0, "trimmed level flight in heavy turbulence, 4 m/s down-gust at 5 s"),
]
TERMS5 = ["NB", "NS", "Z", "PS", "PB"]

# static checks of the two systems: (name, [α, γ, vz, disturbance], result in the report or None)
SPOT_CHECKS = [
    ("Report test 1", [-5, 4, 4, 5], (-3.14, -1.54)),
    ("Report test 2", [10, -7, -8, 5], (6.92, 1.98)),
    ("Climb 4 m/s, level path, calm", [0, 0, 4, 1], None),
    ("Near stall and sinking (α 22°, γ −10°, vz −6)", [22, -10, -6, 5], None),
    ("α 10°, level, strong wind 8", [10, 0, 0, 8], None),
    ("Steep dive, strong wind (γ −20°, vz −9)", [0, -20, -9, 8], None),
]


# ====================================================================== corrected fuzzy system
def build_corrected(orig):
    """Corrections, keeping the coursework's variables, ranges, Gauss shapes and its own control logic.

    1. Vertical speed terms placed where section 2.1 defines them (NS −6..−2, Z −2..2, PS 2..6 m/s): the
       .fis has NS/PS at ±2.1 m/s and NB/PB from ±5.8, so 3..5 m/s belongs to no term (μ < 0.1).
    2. A complete rule base, 5 × 5 × 5 × 3 = 375 rules (the .fis covers 188 of 375 combinations; with no rule
       firing the toolbox returns 0). Every rule follows the coursework's logic: correct the path toward the
       horizon from γ and the vertical speed together, plus half of the angle-of-attack term:
           s = −(γ_term + vz_term) − 0.5·α_term,  Δθ term = s rounded toward zero, limited to ±2 (NB..PB);
    3. Stall protection: with α PB the output is at most NS (nose down) and with α PS at most PS, also when
       the aircraft is descending. The .fis answers "α PB, descending" with Δθ PB (pull up), which deepens
       a stall: the spin the report itself warns about.
    4. Rate output: the stronger the disturbance the faster (PS for weak, PB for strong, by |Δθ| for moderate),
       with the sign of Δθ, and Z when Δθ is Z. In the .fis the moderate level only repeats the weak one and
       two states (α PS/PB, γ Z, vz Z) have rules for weak wind only.
    5. Duplicates removed (rules 7/8 and 44-46/59-61 of the .fis are the same rule twice).
    """
    f = orig.copy()
    import copy
    f.inputs = copy.deepcopy(orig.inputs)
    vz = f.inputs[2]
    s = 1.274                    # the coursework's own width for the output NS/PS terms (FWHM 3)
    vz.mfs = [("NB", "gauss2mf", [s, -11.0, s, -8.0]), ("NS", "gaussmf", [s, -4.0]), ("Z", "gaussmf", [s, 0.0]),
              ("PS", "gaussmf", [s, 4.0]), ("PB", "gauss2mf", [s, 8.0, s, 11.0])]
    idx_in = [[v.labels().index(t) + 1 for t in TERMS5] for v in f.inputs[:3]]
    dist_lab = f.inputs[3].labels()                    # PS, PM, PB
    out_idx = [[o.labels().index(t) + 1 for t in TERMS5] for o in f.outputs]
    rules = []
    for a, h, v, d in itertools.product(range(5), range(5), range(5), range(3)):
        at, ht, vt = a - 2, h - 2, v - 2
        sc = -(ht + vt) - 0.5 * at
        o = int(math.copysign(math.floor(abs(sc)), sc))
        o = max(-2, min(2, o))
        if at == 2:
            o = min(o, -1)
        elif at == 1:
            o = min(o, 1)
        elif at == -2:
            o = max(o, 1)
        if o == 0:
            r = 0
        else:
            mag = 1 if dist_lab[d] == "PS" else 2 if dist_lab[d] == "PB" else abs(o)
            r = int(math.copysign(mag, o))
        rules.append(([idx_in[0][a], idx_in[1][h], idx_in[2][v], d + 1],
                      [out_idx[0][o + 2], out_idx[1][r + 2]], 1.0, 1))
    f.rules = rules
    f.name = "PlaneFuzzyCorrected"
    return f


def load_systems():
    orig = FIS.read(FIS_ORIGINAL)
    corr = build_corrected(orig)
    if not os.path.exists(FIS_CORRECTED):
        try:
            corr.write(FIS_CORRECTED)
        except OSError:
            pass
    return orig, corr


# ====================================================================== flight in the vertical plane
def fly(v, ctrl, scen, fis=None, seed=5):
    """One scenario with one controller. 100 Hz physics, 50 Hz rate loop, 10 Hz fuzzy pilot, 20 Hz log."""
    name, g0, a0, level, gust, _note = scen
    rng = random.Random(seed)
    _rows, mass = mass_budget(v, SOLAR_MODES[2])
    rho = air_density(v["site_alt"] + v["alt_rel"], v["t_air"])
    af = Airframe(v, mass, rho)
    prop = Prop(v)
    V0 = v["v_cruise"]
    a_tr, de_tr, _d = trim(v, af, V0)
    de_max = math.radians(v["de_max"])
    DT, T = 0.01, v["fz_t"]
    loop = RateLoop(v["ptch_tau"], v["ptch_ff"], v["ptch_p"], v["ptch_i"])
    loop.integ = -de_tr / de_max * 45.0
    gam = math.radians(g0)
    alpha0 = a_tr if a0 is None else math.radians(a0)
    theta = gam + alpha0
    V, q, h, x = V0, 0.0, v["alt_rel"], 0.0
    de = de_tr
    thr = v["thr_cruise"] / 100.0
    v_bat = 3.8 * v["cells"]
    sig = v["fz_sigma"] * level
    Lw = max(v["alt_rel"], 10.0)
    wg = ug = 0.0
    out = [0.0, 0.0]
    q_dem = 0.0
    det = None
    stall_t = 0.0
    log = {k: [] for k in ("t", "x", "h", "V", "gam", "theta", "alpha", "q", "de", "vz", "w_up", "u1", "u2",
                           "q_dem", "in_a", "in_g", "in_vz")}
    log["mu"], log["fire"], log["agg"] = [], [], []
    n = int(T / DT)
    for k in range(n + 1):
        t = k * DT
        # ---- disturbances: Dryden-like first order, the level in points sets σ; plus the 1 − cos gust
        if sig > 0:
            aw = math.exp(-V * DT / Lw)
            au = math.exp(-V * DT / (2 * Lw))
            wg = aw * wg + sig * math.sqrt(1 - aw * aw) * rng.gauss(0, 1)
            ug_new = au * ug + 0.7 * sig * math.sqrt(1 - au * au) * rng.gauss(0, 1)
            V -= ug_new - ug
            ug = ug_new
        g1 = 0.0
        if gust and 5.0 <= t <= 7.0:
            g1 = 0.5 * gust * (1 - math.cos(2 * math.pi * (t - 5.0) / 2.0))
        w_up = wg + g1
        # γ is the air-relative path; a vertical gust changes α at once and the path seen from the ground
        a_eff = theta - gam + w_up / max(V, 3.0)
        vz = V * math.sin(gam) + w_up
        gam_in = math.degrees(math.atan2(vz, V * math.cos(gam)))
        # ---- fuzzy pilot at 10 Hz
        if ctrl != CONTROLLERS[2] and k % 10 == 0:
            a_in = math.degrees(a_eff) + rng.gauss(0, 0.3)
            if ctrl == CONTROLLERS[1]:
                a_in -= math.degrees(a_tr)                   # α relative to the trim angle of attack
            xin = [a_in, gam_in + rng.gauss(0, 0.3), vz + rng.gauss(0, 0.15), float(level)]
            out, det = fis.evaluate(xin, detail=True)
            det["xin"] = xin
        # ---- rate loop at 50 Hz
        if k % 2 == 0:
            if ctrl == CONTROLLERS[2]:
                err = math.degrees(a_tr - theta)             # FBWA, stick centred: hold the trim pitch
                q_dem = clamp(err / v["ptch_tau"], -60, 60)
            else:
                lim = max(abs(out[1]) * v["fz_rate_k"], 0.5)
                q_dem = clamp(out[0] / v["ptch_tau"], -lim, lim)
            kappa = clamp(V0 / max(V, 4.0), 0.5, 2.0)
            cmd = loop.update(q_dem * v["ptch_tau"], math.degrees(q) + rng.gauss(0, 0.1), kappa, DT * 2)
            de_c = -clamp(cmd, -45, 45) / 45.0 * de_max
        de += (de_c - de) * DT / v["servo_tau"]
        # ---- log at 20 Hz
        if k % 5 == 0:
            for key, val in (("t", t), ("x", x), ("h", h), ("V", V), ("gam", gam_in), ("theta", math.degrees(theta)),
                             ("alpha", math.degrees(a_eff)), ("q", math.degrees(q)),
                             ("de", math.degrees(de)), ("vz", vz), ("w_up", w_up), ("u1", out[0]), ("u2", out[1]),
                             ("q_dem", q_dem)):
                log[key].append(val)
            if det is not None:
                log["in_a"].append(det["xin"][0])
                log["in_g"].append(det["xin"][1])
                log["in_vz"].append(det["xin"][2])
                log["mu"].append([[round(m, 3) for m in mu] for mu in det["mu"]])
                f = np.asarray(det["fire"])
                top = np.argsort(-f)[:6]
                log["fire"].append([(int(i), round(float(f[i]), 3)) for i in top if f[i] > 0.005])
                log["agg"].append([a[::2].round(3).tolist() for a in det["agg"]])
            else:
                for key in ("in_a", "in_g", "in_vz"):
                    log[key].append(0.0)
                log["mu"].append(None)
                log["fire"].append([])
                log["agg"].append(None)
        # ---- aircraft
        if a_eff > af.alpha_stall:
            stall_t += DT
        L, D, qbar = af.forces(V, a_eff, 0.0, de)
        Tn, _ib, _im, _rpm = prop.solve(thr, v_bat, V, rho)
        vdot = (Tn * math.cos(a_eff) - D) / af.m - G * math.sin(gam)
        gdot = (L + Tn * math.sin(a_eff) - af.m * G * math.cos(gam)) / (af.m * max(V, 3.0))
        qdot = af.pitch_acc(qbar, V, a_eff, q, de)
        q += qdot * DT
        theta += q * DT
        V = max(V + vdot * DT, 3.0)
        gam += gdot * DT
        h += (V * math.sin(gam) + w_up) * DT
        x += V * math.cos(gam) * DT
    arr = {k: np.asarray(val) for k, val in log.items() if k not in ("mu", "fire", "agg")}
    arr["mu"], arr["fire"], arr["agg"] = log["mu"], log["fire"], log["agg"]
    t = arr["t"]
    summ = dict(
        rms_gam=float(np.sqrt(np.mean(arr["gam"] ** 2))),
        band=float(np.mean(np.abs(arr["gam"]) < 3.0)),
        max_alpha=float(np.max(arr["alpha"])),
        min_V=float(np.min(arr["V"])),
        dh=float(arr["h"][-1] - arr["h"][0]),
        h_min=float(np.min(arr["h"]) - arr["h"][0]),
        stall=stall_t,
        de_act=float(np.mean(np.abs(np.diff(arr["de"])))) * 20,
        alpha_trim=math.degrees(a_tr), alpha_stall=math.degrees(af.alpha_stall),
    )
    return arr, summ


def run_all(v, progress=None):
    orig, corr = load_systems()
    systems = {CONTROLLERS[0]: orig, CONTROLLERS[1]: corr, CONTROLLERS[2]: None}
    res = {"runs": {}, "systems": systems, "audit": {CONTROLLERS[0]: orig.audit(), CONTROLLERS[1]: corr.audit()},
           "tests": {}}
    total = len(SCENARIOS) * len(CONTROLLERS)
    i = 0
    for si, scen in enumerate(SCENARIOS):
        for c in CONTROLLERS:
            res["runs"][(si, c)] = fly(v, c, scen, systems[c])
            i += 1
            if progress:
                progress(i / total, f"stabilisation: {scen[0]} · {SHORT_C[c]}")
    for name, xin, rep in SPOT_CHECKS:
        res["tests"][name] = dict(x=xin, report=rep, original=orig.evaluate(xin), corrected=corr.evaluate(xin))
    return res
