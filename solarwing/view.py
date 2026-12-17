"""What the animation shows for the chosen case: the flight window, its twin with the other autopilot,
the battery state in the window, the formula of the moment, events and the endurance numbers.
Shared by the Tk page and the HTML export."""
import math

import numpy as np

from .params import PANEL_PRESETS, SOLAR_MODES, TRACKERS, AUTOPILOTS
from .pv import String
from .aircraft import G
from . import sim

SHORT = {"HBWO (beluga, hybrid)": "HBWO", "BWO (beluga, plain)": "BWO", "PSO": "PSO", "P&O": "P&O"}
NUM = ("t", "N", "E", "h", "V", "phi", "theta", "psi", "phi_c", "theta_c", "thr", "da", "de", "p_load", "p_motor",
       "i_motor", "p_avail", "wn", "we", "w_up", "mass", "xtrack", "cosi", "cloud", "shade", "v_bat", "light",
       "sun_el", "sun_az", "rpm", "u_mf_roll", "u_mf_pitch", "u_mf_t1", "u_mf_t2", "phi3_roll", "phi3_t1")

FX = {
    "energy": ("BATTERY ENERGY BALANCE",
               "E(t) = E₀ − ∫ ( P_load − η_mppt · P_pv ) dt",
               "{note}"),
    "hbwo_init": ("HBWO · HYBRID START (MR1, eq. 27-31)",
                  "X = X_op  if r < α,   else  lb + (ub − lb)·z,   z ← μ z (1 − z)",
                  "α = {a}  β = {b}  μ = {mu}  ·  search #{n}"),
    "hbwo_explore": ("HBWO · EXPLORATION (pair swimming)",
                     "X(T+1) = X_i + (X_r − X_i)(1 + r₁) sin 2πr₂",
                     "B_f = B₀ (1 − T / 2T_max) > 0.5  ·  search #{n}"),
    "hbwo_exploit": ("HBWO · EXPLOITATION (Lévy flight)",
                     "X(T+1) = r₃ X_best − r₄ X_i + C₁ · LF · (X_r − X_i)",
                     "C₁ = 2 r₄ (1 − T / T_max)  ·  search #{n}"),
    "hbwo_fall": ("HBWO · WHALE FALL",
                  "X(T+1) = r₅ X_i − r₆ X_r + r₇ X_step",
                  "W_f = 0.1 − 0.05 T / T_max  ·  search #{n}"),
    "pso": ("PSO SEARCH", "v ← w v + c₁ r₁ (p_best − x) + c₂ r₂ (g_best − x)", "search #{n}"),
    "mfac": ("MFAC · ADAPTIVE CORRECTION (MR2, eq. 29)",
             "Δu(k) = φ̂₃ / (λ + φ̂₃²) · [ ρ (y_d − y) − ρ φ̂₁ Δy(k) − ρ φ̂₂ Δy(k−1) ]",
             "added to the ArduPilot PID output:  u = u_PID + σ u_MFAC"),
    "tecs": ("TECS · TOTAL ENERGY → THROTTLE",
             "δ_t = T_ff + K_P (E_T,c − E_T) + K_I ∫ (E_T,c − E_T) dt",
             "E_T = ½V² + g h    ·    gust: airspeed {v:.1f} m/s"),
    "l1": ("L1 LOITER (AP_L1_Control)",
           "a_lat = ω² e_r + 2ζω ė_r + V_t² / R,     φ_c = atan(a_lat / g)",
           "ω = 2π / NAVL1_PERIOD   ·   radial error {xt:+.1f} m"),
    "cloud": ("CLOUD OVER THE WING",
              "P_pv ≈ N · V_mp · I_sc · G / 1000",
              "direct light cut by {c:.0f} %   ·   HBWO searches again"),
}


class View:
    def __init__(self, res, sel):
        v = res["values"]
        self.res, self.v = res, v
        panel = sel["panel"]
        mode = sel["mode"]
        ai = sel["ap"]
        self.adaptive = ai == 1
        self.tracker = sel["tracker"]
        self.tracker_short = SHORT.get(self.tracker, self.tracker)
        self.ap_short = "PID + MFAC" if self.adaptive else "ArduPilot PID"
        self.ghost_short = "ArduPilot PID" if self.adaptive else "PID + MFAC"
        fmode = SOLAR_MODES[2] if mode == SOLAR_MODES[2] else SOLAR_MODES[0]
        fpanel = v["panel_set"] if fmode == SOLAR_MODES[2] else panel
        self.a, self.summ = res["flights"][(fpanel, fmode, ai)]
        self.ghost, _ = res["flights"][(fpanel, fmode, 1 - ai)]
        self.mode = mode
        self.charging = mode == SOLAR_MODES[0]
        ps = PANEL_PRESETS[panel] if fmode != SOLAR_MODES[2] else None
        self.n_panels = ps["n"] if ps else 0
        self.strips = ps.get("strips") if ps else None
        self.boost = bool(ps and ps.get("boost"))
        self.eff = (ps.get("eff") if ps else None) or v["mppt_eff"]
        self.panel_name = "4 strips of C60" if self.strips else "70x70 0.55 W"
        self.p_stc = String(ps).stc_power if ps else 0.0
        self.mass = self.summ["mass"]
        rho = self.summ["rho"]
        self.v_stall = math.sqrt(2 * self.mass * G / (rho * v["area"] * v["clmax"]))
        self.thr_esc = res["throttle"]["thr_for_esc"]
        hh = v["t_start"]
        self.takeoff = f"{int(hh):02d}:{int(round((hh % 1) * 60)):02d}, day {v['day_of_year']}"
        self.subtitle = (f"{mode} · {self.tracker_short if self.n_panels else 'no MPPT'} · {self.ap_short} · "
                         f"Almaty {v['site_lat']:.1f}°N · wind {v['wind_speed']:.0f} m/s, gust "
                         f"{v['gust_v']:.0f} m/s, payload {v['mass_dm']:+.0f} g, cloud")
        self.footer = ("Model: MR1 (HBWO MPPT, Kothapalli & Sundar Rajan 2025) + MR2 (ArduPilot + MFAC, Baldi et al.) "
                       "on the purchase-list aircraft · ArduPlane 4.6 L1 / TECS / rate loops · estimates marked in "
                       "Parameters")
        self._soc()
        self.events = []
        if v["gust_t"] > 0:
            self.events.append((v["gust_t"], f"gust {v['gust_v']:.0f} m/s"))
        if v["mass_t"] > 0 and v["mass_dm"] != 0:
            self.events.append((v["mass_t"], f"payload {v['mass_dm']:+.0f} g"))
        if v["elevon_t"] > 0:
            self.events.append((v["elevon_t"], f"elevons {v['elevon_eff']:.0f} %"))
        if v["cloud_t"] > 0 and v["cloud_len"] > 0 and self.n_panels:
            self.events.append((v["cloud_t"], "cloud"))
        self.endurance_rows = self._endurance_rows(sel)

    # -------------------------------------------------------------- battery in the window
    def _soc(self):
        a, v = self.a, self.v
        t = a["t"]
        dt = np.diff(t, prepend=t[0])
        p_in = np.zeros_like(t)
        if self.charging and self.n_panels:
            p_in = a["P_" + self.tracker] * self.eff
        i = (a["p_load"] - p_in) / np.maximum(a["v_bat"], 1.0)
        self.soc = v["soc0"] / 100 - np.cumsum(i * dt) / (v["cap"] * 3600)

    def _endurance_rows(self, sel):
        rows = []
        cases = self.res["cases"]

        def find(label, ai, tracker=None):
            for c in cases:
                if c["label"] == label and c["autopilot"] == AUTOPILOTS[ai] and (tracker is None or c["tracker"] == tracker):
                    return c
            return None
        ai = sel["ap"]
        c0 = find("No solar parts", ai)
        c1 = find("Panels fitted, MPPT off", 1)
        trk = sel["tracker"]
        c2 = find("Panels + " + SHORT.get(trk, trk), ai, trk) or find("Panels + " + SHORT.get(trk, trk), 1, trk)
        c3 = find("C60 strips (to buy) + HBWO", 1)
        if c0:
            rows.append(("No solar parts", c0["t_end"], f"{c0['mass'] * 1000:.0f} g · {c0['p_load']:.1f} W",
                         self.mode == SOLAR_MODES[2]))
        if c1:
            rows.append(("Panels on board, not charging", c1["t_end"], f"{c1['mass'] * 1000:.0f} g · +{(c1['mass'] - c0['mass']) * 1000:.0f} g",
                         self.mode == SOLAR_MODES[1]))
        if c2:
            rows.append((f"Purchased panels + {SHORT.get(trk, trk)}", c2["t_end"],
                         f"{c2['e_sun']:.2f} Wh from the sun", self.mode == SOLAR_MODES[0] and self.n_panels == 4))
        if c3:
            rows.append(("C60 strips (to buy) + HBWO", c3["t_end"], f"{c3['e_sun']:.1f} Wh from the sun",
                         self.mode == SOLAR_MODES[0] and self.n_panels == 2))
        return rows

    # -------------------------------------------------------------- sampling
    def index(self, t):
        return int(min(max(round(t * 10), 0), len(self.a["t"]) - 1))

    def sample(self, t):
        a = self.a
        n = len(a["t"])
        x = min(max(t * 10, 0), n - 1.001)
        i = int(x)
        f = x - i
        s = {}
        for k in NUM:
            arr = a[k]
            s[k] = float(arr[i] + (arr[i + 1] - arr[i]) * f)
        for k in ("psi", "sun_az"):
            d = (a[k][i + 1] - a[k][i] + math.pi) % (2 * math.pi) - math.pi
            s[k] = float(a[k][i] + d * f)
        s["soc"] = float(self.soc[i] + (self.soc[i + 1] - self.soc[i]) * f)
        j = self.index(t)
        s["l1_mode"] = a["l1_mode"][j]
        s["u_roll"], s["u_pitch"], s["u_tecs1"], s["u_tecs2"] = (s["u_mf_roll"], s["u_mf_pitch"], s["u_mf_t1"],
                                                                 s["u_mf_t2"])
        s["mf_active"] = (abs(s["u_mf_t1"]) > 0.02 or abs(s["u_mf_t2"]) > 0.01 or abs(s["u_mf_pitch"]) > 1.5)
        if self.n_panels:
            s["curve"] = a["curve"][j]
            s["pop"] = a["pop"][j]
            s["phase"] = a["phase"][j]
            s["formula_hb"] = a["formula"][j]
            s["shade_p"] = a["shade_p"][j]
            for name in TRACKERS:
                s["P_" + name] = float(a["P_" + name][i] + (a["P_" + name][i + 1] - a["P_" + name][i]) * f)
                s["V_" + name] = float(a["V_" + name][j])
            s["P_sel"] = s["P_" + self.tracker] if self.charging else 0.0
            s["V_sel"] = s["V_" + self.tracker]
            Vc, Pc, lo, _hi = s["curve"]
            s["n_peaks"] = sum(1 for k in range(1, len(Pc) - 1) if Pc[k] >= Pc[k - 1] and Pc[k] > Pc[k + 1]
                               and Vc[k] > 0 and Pc[k] > 0.02 * max(Pc))
        else:
            s["P_sel"] = 0.0
        return s

    def event_now(self, t):
        for t0, lab in self.events:
            dur = 8.0 if "gust" in lab else 12.0 if "payload" in lab else self.v["cloud_len"] if lab == "cloud" else 10
            if t0 <= t <= t0 + dur:
                return lab
        return ""

    def formula(self, s):
        v = self.v
        t = s["t"]
        for t0, lab in self.events:
            if "payload" in lab and t0 <= t <= t0 + 15 and self.adaptive:
                k = "mfac"
                return (k,) + self._fx(k, s)
            if "gust" in lab and t0 - 1 <= t <= t0 + 8:
                k = "tecs"
                return (k,) + self._fx(k, s)
            if lab == "cloud" and t0 <= t <= t0 + v["cloud_len"]:
                k = "cloud"
                return (k,) + self._fx(k, s)
        if self.n_panels and s.get("phase") == "search" and self.charging and self.tracker != "P&O":
            fh = s.get("formula_hb", "")
            k = ("pso" if self.tracker == "PSO" else "hbwo_init" if "r9" in fh else "hbwo_fall" if "step" in fh
                 else "hbwo_exploit" if "LF" in fh else "hbwo_explore")
            return (k,) + self._fx(k, s)
        if s.get("l1_mode") == "capture" or abs(s["xtrack"]) > 4:
            return ("l1",) + self._fx("l1", s)
        if self.adaptive and s["mf_active"] and int(t / 12) % 2 == 1:
            return ("mfac",) + self._fx("mfac", s)
        return ("energy",) + self._fx("energy", s)

    def _fx(self, k, s):
        v = self.v
        cap, fx, note = FX[k]
        n = self.summ["searches"].get(self.tracker, 0) if self.summ["searches"] else 0
        if k == "energy":
            ps = s.get("P_sel", 0.0) * self.eff
            note = (f"P_load {s['p_load']:.1f} W   ·   η·P_pv {ps:.2f} W   ·   net {s['p_load'] - ps:.1f} W"
                    if self.n_panels else f"P_load {s['p_load']:.1f} W   ·   no solar input")
        else:
            note = note.format(a=v["hb_alpha"], b=v["hb_beta"], mu=v["hb_mu"], n=n, v=s["V"], xt=s["xtrack"],
                               c=100 * s["cloud"], note="")
        return cap, fx, note


def make_view(res, sel):
    try:
        return View(res, sel)
    except KeyError:
        return None


__all__ = ["View", "make_view", "sim"]
