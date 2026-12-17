"""
All inputs in one place.

Every parameter has: key, label, value, unit, source. The aircraft is the one in the purchase list
(Список закупок.xlsx): DW Hobby E05 Rainbow V2 flying wing kit, Pixhawk 2.4.8 + M8N GPS, 3S 2200 mAh
LiPo, 4 x 70x70 mm solar panels and the 4 A buck MPPT board. Values that no datasheet gives are marked
"estimate" and stay editable: weigh the real parts and type the numbers in.
"""
import copy
import json
import math

from .layout import pack

KIT = "DW Hobby E05 Rainbow V2 kit (800 mm, 1404 2900KV, 5030, ESC 10 A)"
STL = "Модель самолёта 1.stl (planform 0.156 m², span 0.81 m)"
XLSX = "Список закупок.xlsx"
MR1 = "Master's work 1 (HBWO MPPT), table 6.1"
MR2 = "Master's work 2 (adaptive ArduPilot), tables 2.1-2.2"
AP = "ArduPilot 4.6 source (default)"
DS = "datasheet / product page"
EST = "estimate (editable)"
TUNE = "tuned in this app on the Rainbow model (like AUTOTUNE)"
CALC = "calculated"
ASSUMED = "assumption (editable)"


def P(key, label, value, unit="", source=ASSUMED, choices=None):
    d = {"key": key, "label": label, "value": value, "unit": unit, "source": source}
    if choices:
        d["choices"] = choices
    return d


# ---------------------------------------------------------------- parts list (mass budget)
# name, maker / model, mass [g], price [tenge] (from the xlsx), source of the mass, solar part?
PARTS = [
    ("Airframe kit", "DW Hobby E05 Rainbow V2: EPP wing, MM1404 2900KV, ESC 10 A, 2 x 5 g servos, 5030 prop",
     160, 30988, "vendor flying weight without battery", False),
    ("Flight controller", "Pixhawk 2.4.8 (ArduPlane 4.6.3, Pixhawk1 FIXED_WING .apj)", 38, 47777, DS, False),
    ("GPS", "Ublox M8N + compass, mast holder", 45, 0, DS + " + holder", False),
    ("Power module", "3DR power module (V/I sense, 5.3 V BEC)", 16, 0, DS, False),
    ("Safety switch + buzzer", "Pixhawk kit", 10, 0, EST, False),
    ("RC receiver", "HotRC F-10A (HT-10A transmitter stays on the ground)", 8, 20437, EST, False),
    ("Electronics pod", "3D print, Артур Самолёт front + rear .stl", 60, 0, EST + ": weigh the print", False),
    ("Wiring, XT60, velcro", "", 20, 0, EST, False),
    ("Battery", "Liiskey LiPo 3S 11.1 V 2200 mAh", 175, 6823, DS + " (typical 3S 2200)", False),
    ("Solar panels", "4 x TZT 70x70 mm, 5.5 V / 0.55 W, epoxy", 36, 4 * 388, EST + " (9 g each)", True),
    ("MPPT board", "eletechsup 4 A buck MPPT solar charger", 18, 2656, EST, True),
]
CHARGER = ("Ground charger", "iMAX B6 80 W (not carried)", 0, 14130, "", False)


# ---------------------------------------------------------------- solar options
C60_STRIPS = [[tuple(p) for p in q] for q in pack(125, 41.7)[:4]]       # right half, mm, the outer four


def _nearest(strips):
    """(x, y, width) in metres of the strip next to the pod: a shadow on it limits the whole half."""
    q = strips[-1]
    xs = [p[0] for p in q]
    return sum(p[1] for p in q) / 4000, sum(xs) / 4000, (max(xs) - min(xs)) / 1000


_X, _Y, _W = _nearest(C60_STRIPS)
_C60_LAYOUT = [(_X, -_Y, _W), (_X, _Y, _W)]
PANEL_PRESETS = {
    "4 x 70x70 mm 0.55 W (purchased)": dict(n=4, voc=6.6, isc=0.12, vmp=5.5, imp=0.10, ns=11, area=0.0049,
                                             mass_each=9.0, note="TZT epoxy mini panel, rated 5.5 V / 110 mA"),
    # Best set of the Panels page: 3 SunPower C60 cells (125 mm, 0.687 V / 6.3 A) cut into thirds, 8 strips in
    # series, 4 on each half-wing with a bypass diode per half. 4.7 V needs a step-up MPPT board.
    "SunPower C60: 8 strips 125x42 mm + step-up MPPT (to buy)": dict(
        n=2, voc=4 * 0.687, isc=2.1, vmp=4 * 0.582, imp=1.977, ns=4, area=4 * 0.0052, mass_each=13.6, boost=True,
        board=20.0, eff=0.85, layout=_C60_LAYOUT, strips=C60_STRIPS,
        note="4 strips of SunPower C60, 1/3 cell each, laminated (not bought)"),
}

TRACKERS = ("HBWO (beluga, hybrid)", "BWO (beluga, plain)", "PSO", "P&O")
AUTOPILOTS = ("ArduPilot PID", "ArduPilot PID + MFAC")
SOLAR_MODES = ("Panels + MPPT charging", "Panels fitted, MPPT off", "No solar parts")


def _defaults():
    return {
        "Mission": [
            P("site_lat", "Site latitude", 43.24, "deg", "Almaty"),
            P("site_lon", "Site longitude", 76.95, "deg", "Almaty"),
            P("site_alt", "Site altitude (AMSL)", 850.0, "m", "Almaty"),
            P("utc_offset", "Local time offset from UTC", 5.0, "h", "Kazakhstan"),
            P("day_of_year", "Day of the year", 172, "", "21 June", ),
            P("t_start", "Take-off time (local)", 11.0, "h", ASSUMED),
            P("t_air", "Air temperature", 25.0, "°C", ASSUMED),
            P("loiter_rad", "Loiter radius WP_LOITER_RAD", 60.0, "m", AP),
            P("loiter_dir", "Loiter direction (1 = clockwise)", 1, "", AP),
            P("alt_rel", "Loiter altitude above home", 100.0, "m", ASSUMED),
            P("v_cruise", "Cruise airspeed AIRSPEED_CRUISE", 12.0, "m/s", AP + ", 12 m/s"),
            P("reserve", "Battery reserve at which RTL/land starts", 20.0, "%", "BATT_LOW (assumption)"),
            P("t_window", "Detailed simulation window", 240.0, "s", ASSUMED),
        ],
        "Disturbances": [
            P("wind_speed", "Mean wind speed", 4.0, "m/s", "MR2 SITL tests (4 m/s)"),
            P("wind_dir", "Wind from (direction)", 270.0, "deg", ASSUMED),
            P("turb", "Dryden turbulence (0 none, 1 light, 2 moderate)", 1, "", "MIL-F-8785C"),
            P("gust_t", "Gust: start time", 50.0, "s", ASSUMED),
            P("gust_v", "Gust: peak speed (1-cos)", 3.0, "m/s", ASSUMED),
            P("gust_len", "Gust: duration", 3.0, "s", ASSUMED),
            P("wind_swing", "Wind direction swing (sine)", 60.0, "deg", "MR2 3.3 uses 90°"),
            P("wind_swing_T", "Wind swing period", 120.0, "s", ASSUMED),
            P("mass_t", "Payload change: time", 130.0, "s", "MR2 3.3: mass step"),
            P("mass_dm", "Payload change: mass added (- dropped)", 120.0, "g", ASSUMED),
            P("elevon_t", "Elevon damage: time (0 = never)", 0.0, "s", ASSUMED),
            P("elevon_eff", "Elevon effectiveness after damage", 60.0, "%", ASSUMED),
            P("cloud_t", "Cloud: start time", 170.0, "s", ASSUMED),
            P("cloud_len", "Cloud: duration", 25.0, "s", ASSUMED),
            P("cloud_depth", "Cloud: direct light blocked", 80.0, "%", ASSUMED),
            P("cloud_hours", "Endurance run: cloudy share of time", 10.0, "%", ASSUMED),
            P("seed", "Random seed (turbulence, noise)", 7, "", ""),
        ],
        "Airframe": [
            P("span", "Wing span", 0.81, "m", STL),
            P("area", "Wing area (planform)", 0.156, "m²", STL),
            P("cla", "Lift slope CLα", 3.96, "1/rad", CALC + ": 2πAR/(2+√(AR²+4))"),
            P("cl0", "Lift at zero AoA CL0 (reflex)", 0.05, "", EST),
            P("clmax", "Max lift CLmax", 0.80, "", EST),
            P("cd0", "Zero-lift drag CD0 (wing + pod + GPS mast)", 0.035, "", EST),
            P("oswald", "Oswald factor e", 0.80, "", EST),
            P("cm0", "Pitch moment Cm0", 0.010, "", EST),
            P("cma", "Pitch stiffness Cmα", -0.25, "1/rad", EST + " (static margin ~6 %)"),
            P("cmq", "Pitch damping Cmq", -1.4, "", EST),
            P("cmde", "Elevator power Cmδe", -0.35, "1/rad", EST),
            P("clp", "Roll damping Clp", -0.45, "", EST),
            P("clda", "Aileron power Clδa", 0.18, "1/rad", EST),
            P("jx", "Roll inertia Jx", 0.0055, "kg·m²", EST + " (MR2 Bixler scaled)"),
            P("jy", "Pitch inertia Jy", 0.0040, "kg·m²", EST),
            P("da_max", "Aileron throw", 25.0, "deg", KIT),
            P("de_max", "Elevator throw", 15.0, "deg", "MR2 table 4.1"),
            P("servo_tau", "Servo time constant (5 g servo)", 0.06, "s", EST),
            P("servo_w", "Servo power (both, average)", 0.4, "W", EST),
        ],
        "Propulsion": [
            P("kv", "Motor Kv (MM1404)", 2900.0, "rpm/V", KIT),
            P("rm", "Motor resistance Rm", 0.26, "Ω", EST),
            P("i0", "No-load current I0", 0.45, "A", EST),
            P("prop_d", "Propeller diameter (5030)", 5.0, "in", KIT),
            P("prop_p", "Propeller pitch (5030)", 3.0, "in", KIT),
            P("ct0", "Thrust coefficient CT0 (static)", 0.105, "", EST + " (APC-like 5x3)"),
            P("cp0", "Power coefficient CP0 (static)", 0.055, "", EST),
            P("esc_imax", "ESC continuous current", 10.0, "A", KIT),
            P("esc_eff", "ESC efficiency", 0.93, "", EST),
            P("thr_max", "THR_MAX", 100.0, "%", AP),
            P("avionics_w", "Avionics power (Pixhawk + GPS + RX)", 2.6, "W", EST + ": 5 V x 0.52 A"),
        ],
        "Battery": [
            P("cells", "Cells in series", 3, "", "3S 11.1 V (user)"),
            P("cap", "Capacity", 2.2, "Ah", "2200 mAh (user)"),
            P("r_cell", "Internal resistance per cell", 0.012, "Ω", EST),
            P("v_cut", "Cut-off voltage per cell", 3.5, "V", "ArduPilot BATT_CRT_VOLT typical"),
            P("soc0", "State of charge at take-off", 100.0, "%", ASSUMED),
        ],
        "Solar": [
            P("panel_set", "Panel set", "4 x 70x70 mm 0.55 W (purchased)", "", XLSX,
              choices=list(PANEL_PRESETS)),
            P("bypass", "Bypass diode across each panel (1 = yes)", 1, "",
              "assumption: add 4 x 1N5819 (the TZT panels have none)"),
            P("t_coef_v", "Voc temperature coefficient", -0.35, "%/°C", DS),
            P("t_coef_i", "Isc temperature coefficient", 0.05, "%/°C", DS),
            P("t_rise", "Cell heating above air in flight", 0.010, "°C per W/m²", EST + " (cooled by airflow)"),
            P("pod_h", "Pod height above the wing (shadow)", 0.098, "m", "Артур Самолёт .stl"),
            P("mppt_eff", "MPPT buck efficiency", 0.90, "", EST),
            P("mppt_vmin", "MPPT minimum headroom Vin - Vbat", 1.5, "V", EST),
            P("usd_kzt", "Dollar rate for panel prices", 460.0, "KZT/USD", ASSUMED + ", December 2026"),
            P("mppt_dt", "MPPT sample period", 0.05, "s", ASSUMED),
            P("mppt_noise", "Power measurement noise", 0.5, "%", ASSUMED),
        ],
        "MPPT algorithms": [
            P("hb_pop", "Belugas (population)", 5, "", MR1),
            P("hb_iter", "Iterations per search", 8, "", MR1 + " uses 100 offline; fewer in flight"),
            P("hb_alpha", "Opposition coefficient α", 0.5, "", MR1),
            P("hb_beta", "Chaos / opposition balance β", 0.8, "", MR1),
            P("hb_mu", "Logistic map parameter μ", 4.0, "", MR1),
            P("hb_z0", "Logistic map start z0", 0.1, "", MR1),
            P("hb_retrig", "Search again on a sudden power jump of", 4.0, "% per sample", ASSUMED),
            P("po_step", "P&O voltage step", 0.15, "V", ASSUMED),
            P("pso_w", "PSO inertia w", 0.4, "", "literature"),
        ],
        "Autopilot PID": [
            P("roll_tau", "RLL2SRV_TCONST", 0.5, "s", AP),
            P("roll_ff", "RLL_RATE_FF", 0.14, "", TUNE + " (default 0.345)"),
            P("roll_p", "RLL_RATE_P", 0.05, "", TUNE + " (default 0.08)"),
            P("roll_i", "RLL_RATE_I", 0.10, "", TUNE + " (default 0.15)"),
            P("ptch_tau", "PTCH2SRV_TCONST", 0.5, "s", AP),
            P("ptch_ff", "PTCH_RATE_FF", 0.10, "", TUNE + " (default 0.345)"),
            P("ptch_p", "PTCH_RATE_P", 0.06, "", TUNE + " (default 0.04)"),
            P("ptch_i", "PTCH_RATE_I", 0.18, "", TUNE + " (default 0.15)"),
            P("l1_period", "NAVL1_PERIOD", 17.0, "s", AP),
            P("l1_damp", "NAVL1_DAMPING", 0.75, "", AP),
            P("roll_lim", "ROLL_LIMIT_DEG", 45.0, "deg", AP),
            P("tecs_tc", "TECS_TIME_CONST", 5.0, "s", AP),
            P("tecs_thr_damp", "TECS_THR_DAMP", 0.5, "", AP),
            P("tecs_ptch_damp", "TECS_PTCH_DAMP", 0.3, "", AP),
            P("tecs_integ", "TECS_INTEG_GAIN", 0.3, "", AP),
            P("tecs_rll2thr", "TECS_RLL2THR", 10.0, "", AP),
            P("thr_cruise", "TRIM_THROTTLE", 45.0, "%", TUNE),
            P("arspd_min", "AIRSPEED_MIN (underspeed protection)", 9.0, "m/s", AP + " ARSPD_FBW_MIN 9"),
        ],
        "MFAC": [
            P("mf_roll", "Roll loop on (σφ)", 1, "", MR2),
            P("mf_pitch", "Pitch loop on (σθ)", 1, "", MR2),
            P("mf_tecs1", "TECS1 throttle loop on (σthr)", 1, "", MR2),
            P("mf_tecs2", "TECS2 pitch-demand loop on (σΘ)", 1, "", MR2),
            P("mf_eta", "Estimation step η (all loops)", 0.5, "", MR2 + ", retuned"),
            P("mf_mu", "Estimation weight μ (all loops)", 1.0, "", MR2 + ", retuned"),
            P("mf_rho_roll", "Roll: control step ρ", 0.02, "", TUNE),
            P("mf_lam_roll", "Roll: control weight λ", 3.0, "", TUNE),
            P("mf_rho_pitch", "Pitch: control step ρ", 0.1, "", TUNE),
            P("mf_lam_pitch", "Pitch: control weight λ", 3.0, "", TUNE),
            P("mf_rho_tecs1", "TECS1: control step ρ", 0.005, "", TUNE),
            P("mf_lam_tecs1", "TECS1: control weight λ", 0.05, "", TUNE),
            P("mf_rho_tecs2", "TECS2: control step ρ", 0.0005, "", TUNE),
            P("mf_lam_tecs2", "TECS2: control weight λ", 0.1, "", TUNE),
            P("mf_lim", "MFAC share of the surface/throttle range", 35.0, "%", ASSUMED + " (anti-windup)"),
        ],
        "Fuzzy pilot (bachelor СРС1)": [
            P("fz_t", "Stabilisation run length", 30.0, "s", ASSUMED),
            P("fz_sigma", "Vertical turbulence σ per disturbance point", 0.2, "m/s", ASSUMED + " (10 points = 2 m/s)"),
            P("fz_rate_k", "Rate output scale (An-2 deg/s -> small wing)", 4.0, "", ASSUMED),
        ],
    }


NOTE_NO_RUDDER = ("The Rainbow is a flying wing with two elevons and no rudder, so the side-slip loop of MR2 "
                  "(σψ) has nothing to act on. Roll, pitch, TECS1 and TECS2 are augmented.")


class Params:
    def __init__(self):
        self.groups = _defaults()

    def all(self):
        for g, items in self.groups.items():
            for p in items:
                yield g, p

    def get(self, key):
        for _, p in self.all():
            if p["key"] == key:
                return p["value"]
        raise KeyError(key)

    def set(self, key, value):
        for _, p in self.all():
            if p["key"] == key:
                if isinstance(p["value"], str):
                    p["value"] = str(value)
                elif isinstance(p["value"], int) and not isinstance(p["value"], bool):
                    p["value"] = int(round(float(value)))
                else:
                    p["value"] = float(value)
                return
        raise KeyError(key)

    def values(self):
        return {p["key"]: p["value"] for _, p in self.all()}

    def copy(self):
        q = Params.__new__(Params)
        q.groups = copy.deepcopy(self.groups)
        return q

    def to_json(self):
        return json.dumps(self.values(), indent=1)

    def load_values(self, d):
        for k, v in d.items():
            try:
                self.set(k, v)
            except (KeyError, ValueError):
                pass


def preset(v):
    """Data of the chosen panel set: a name from PANEL_PRESETS or a ready dict from panels.make_set."""
    p = v["panel_set"]
    return p if isinstance(p, dict) else PANEL_PRESETS[p]


def mass_budget(v, solar_mode):
    """Rows (name, model, grams) and total mass [kg] for a solar mode."""
    rows = []
    for name, model, g, _price, src, solar in PARTS:
        if solar and solar_mode == SOLAR_MODES[2]:
            continue
        if name == "Solar panels":
            ps = preset(v)
            g = ps["n"] * ps["mass_each"]
            model = f"{ps['n']} x " + ps["note"]
        if name == "MPPT board":
            g = preset(v).get("board", g)
        rows.append((name, model, g, src))
    if v.get("mass_extra"):
        rows.append(("Extra mass", "", v["mass_extra"], ""))
    total = sum(r[2] for r in rows)
    return rows, total / 1000.0


def prop_m(v):
    return v["prop_d"] * 0.0254, v["prop_p"] * 0.0254


def air_density(alt_m, t_c):
    p = 101325.0 * (1 - 2.25577e-5 * alt_m) ** 5.25588
    return p / (287.05 * (t_c + 273.15))


def aspect_ratio(v):
    return v["span"] ** 2 / v["area"]


def k_induced(v):
    return 1.0 / (math.pi * v["oswald"] * aspect_ratio(v))
