"""Simulations.

1. fly(): the detailed loiter window (default 240 s) at 100 Hz physics / 50 Hz autopilot / 20 Hz MPPT, with
   wind, turbulence, a gust, a payload change, elevon damage and a cloud. All four MPPT trackers run side
   by side on the same panel light, so their harvest can be compared on identical conditions.
2. endurance(): the whole flight, from take-off until the battery reaches the reserve, at 2 s steps. The
   electrical load comes from the detailed window (same mass and autopilot), the solar harvest is
   recomputed for every step from the sun, the orbit (heading and bank change around the circle) and
   clouds, times the tracking efficiency each tracker reached in the detailed window.
"""
import math
import random

import numpy as np

from . import sun, pv, mppt
from .aircraft import Airframe, Prop, Battery, G
from .autopilot import Autopilot
from .params import (PANEL_PRESETS, SOLAR_MODES, TRACKERS, AUTOPILOTS, mass_budget, air_density, preset)
from .wind import Wind

DT = 0.01
LOG_EVERY = 10          # 10 Hz log
AP_EVERY = 2            # 50 Hz autopilot


def trim(v, af, V):
    W = af.m * G
    qbar = 0.5 * af.rho * V * V
    cl = W / (qbar * af.S)
    alpha = (cl - v["cl0"]) / v["cla"]
    de = -(v["cm0"] + v["cma"] * alpha) / v["cmde"]
    cd = v["cd0"] + af.k * cl * cl
    return alpha, de, qbar * af.S * cd


def panel_set(v, solar_mode):
    if solar_mode == SOLAR_MODES[2]:
        return None
    return preset(v)


def fly(v, adaptive, solar_mode, progress=None):
    rng = random.Random(int(v["seed"]))
    _rows, mass = mass_budget(v, solar_mode)
    rho = air_density(v["site_alt"] + v["alt_rel"], v["t_air"])
    af = Airframe(v, mass, rho)
    prop = Prop(v)
    bat = Battery(v)
    wind = Wind(v, v["alt_rel"], seed=int(v["seed"]))
    V0 = v["v_cruise"]
    a_tr, de_tr, d_tr = trim(v, af, V0)
    de_max, da_max = math.radians(v["de_max"]), math.radians(v["da_max"])
    ap = Autopilot(v, adaptive, v["alt_rel"], a_tr, a_tr)
    ap.pitch.integ = -de_tr / de_max * 45.0
    # start 25 m outside the circle, north of home, flying east (clockwise)
    R = v["loiter_rad"]
    N, E, h = R + 25.0, 0.0, v["alt_rel"]
    V, gam, psi = V0, 0.0, math.radians(90.0)
    phi, theta, p, q = 0.0, a_tr, 0.0, 0.0
    da, de, thr = 0.0, de_tr, v["thr_cruise"] / 100
    cmd = (0.0, -de_tr / de_max * 45.0, thr)
    hdot = vdot = 0.0
    w_al_prev = None
    ps = panel_set(v, solar_mode)
    strg = pv.String(ps, bypass=v["bypass"] >= 0.5, tcv=v["t_coef_v"], tci=v["t_coef_i"]) if ps else None
    cfg = {k: v[k] for k in ("hb_pop", "hb_iter", "hb_alpha", "hb_beta", "hb_mu", "hb_z0", "hb_retrig",
                             "po_step", "pso_w")}
    if strg and strg.boost:          # the hold step suits a 26 V array, a low-voltage one needs a finer step
        cfg["po_step"] *= strg.n / strg.np * strg.panel.voc / 26.4
    trackers = {name: mppt.make(name, cfg, seed=11 + i) for i, name in enumerate(TRACKERS)} if strg else {}
    mppt_every = max(1, int(round(v["mppt_dt"] / DT)))
    harvest = {name: 0.0 for name in trackers}
    last_p = {name: 0.0 for name in trackers}
    p_avail = 0.0
    curve_cache = None
    sun_info = (0, 0, 0, 0)
    cloud_t, cloud_len, cloud_depth = v["cloud_t"], v["cloud_len"], v["cloud_depth"] / 100.0
    n_steps = int(v["t_window"] / DT)
    log = {k: [] for k in ("t", "N", "E", "h", "V", "phi", "theta", "psi", "phi_c", "theta_c", "thr", "da",
                           "de", "p_load", "p_motor", "i_motor", "p_avail", "wn", "we", "w_up", "mass", "xtrack",
                           "cosi", "cloud", "shade", "v_bat", "ste_err", "seb_err", "rate_err_r", "rate_err_p",
                           "u_mf_roll", "u_mf_pitch", "u_mf_t1", "u_mf_t2", "phi3_roll", "phi3_t1", "light",
                           "sun_el", "sun_az", "rpm")}
    for name in trackers:
        log["P_" + name] = []
        log["V_" + name] = []
    log["pop"] = []
    log["curve"] = []
    log["phase"] = []
    log["formula"] = []
    log["shade_p"] = []
    log["l1_mode"] = []
    mass_done = elevon_done = False
    energy_load = 0.0
    sq = {"rate_r": 0.0, "rate_p": 0.0, "ste": 0.0, "seb": 0.0, "xtrack": 0.0, "alt": 0.0, "spd": 0.0,
          "da": 0.0, "de": 0.0, "thr": 0.0, "th_c": 0.0, "dthr": 0.0, "dth_c": 0.0}
    prev_cmd = None
    n_sq = 0
    meas_lp = {"V": V, "h": h}
    v_bat = bat.ocv()
    for k in range(n_steps):
        t = k * DT
        # ---- events
        if not mass_done and v["mass_t"] > 0 and t >= v["mass_t"]:
            af.set_mass(af.m + v["mass_dm"] / 1000.0)
            mass_done = True
        if not elevon_done and v["elevon_t"] > 0 and t >= v["elevon_t"]:
            af.eff = v["elevon_eff"] / 100.0
            elevon_done = True
        wn, we, w_up = wind.step(t, DT, V)
        if w_al_prev is not None:
            # a change of the wind in time (not of the heading) shows up as airspeed
            V -= (wn - w_al_prev[0]) * math.cos(psi) + (we - w_al_prev[1]) * math.sin(psi)
        w_al_prev = (wn, we)
        # ---- autopilot at 50 Hz with sensor noise
        if k % AP_EVERY == 0:
            vn = V * math.cos(gam) * math.cos(psi) + wn
            ve = V * math.cos(gam) * math.sin(psi) + we
            meas_lp["V"] += 0.15 * (V + rng.gauss(0, 0.4) - meas_lp["V"])   # synthetic airspeed
            meas_lp["h"] += 0.3 * (h + rng.gauss(0, 0.3) - meas_lp["h"])
            m = dict(pos=(N + rng.gauss(0, 0.3), E + rng.gauss(0, 0.3)), vel=(vn, ve), V=meas_lp["V"],
                     h=meas_lp["h"], hdot=hdot, vdot=vdot,
                     phi=phi + rng.gauss(0, 0.009), theta=theta + rng.gauss(0, 0.009),
                     p=p + rng.gauss(0, 0.002), q=q + rng.gauss(0, 0.002))
            cmd = ap.update(m, DT * AP_EVERY)
        # ---- servos / ESC
        da_c = cmd[0] / 45.0 * da_max
        de_c = -cmd[1] / 45.0 * de_max
        a = DT / v["servo_tau"]
        da += (da_c - da) * a
        de += (de_c - de) * a
        lim = math.radians(25.0)                   # elevon travel: pitch has priority
        if abs(da) + abs(de) > lim:
            da = math.copysign(max(lim - abs(de), 0.0), da)
        thr += (cmd[2] - thr) * DT / 0.05
        # ---- aerodynamics and propulsion
        cphi = max(math.cos(phi), 0.5)
        alpha = (theta - gam) / cphi + w_up / max(V, 3.0)
        L, D, qbar = af.forces(V, alpha, da, de)
        T, i_bat_m, i_m, rpm = prop.solve(thr, v_bat, V, rho)
        p_motor = i_bat_m * v_bat
        # ---- equations of motion
        vdot = (T - D) / af.m - G * math.sin(gam)
        gdot = (L * math.cos(phi) - af.m * G * math.cos(gam)) / (af.m * V)
        psidot = L * math.sin(phi) / (af.m * V * max(math.cos(gam), 0.3))
        pdot = af.roll_acc(qbar, V, p, da)
        qdot = af.pitch_acc(qbar, V, alpha, q, de)
        r = G * math.sin(phi) * math.cos(theta) / max(V, 3.0)
        phidot = p + (q * math.sin(phi) + r * math.cos(phi)) * math.tan(theta)
        thetadot = q * math.cos(phi) - r * math.sin(phi)
        p += pdot * DT
        q += qdot * DT
        phi += phidot * DT
        theta += thetadot * DT
        V = max(V + vdot * DT, 3.0)
        gam += gdot * DT
        psi = (psi + psidot * DT) % (2 * math.pi)
        hdot = V * math.sin(gam) + w_up
        N += (V * math.cos(gam) * math.cos(psi) + wn) * DT
        E += (V * math.cos(gam) * math.sin(psi) + we) * DT
        h += hdot * DT
        # ---- electrical load
        servo_p = v["servo_w"] * (0.6 + 4.0 * abs(da_c - da) + 4.0 * abs(de_c - de))
        p_load = p_motor + v["avionics_w"] + servo_p
        energy_load += p_load * DT
        v_bat = bat.ocv() - (p_load / max(bat.ocv(), 1)) * bat.r
        # ---- solar + MPPT at 20 Hz
        if strg and k % mppt_every == 0:
            hour = v["t_start"] + t / 3600.0
            el, az = sun.sun_position(v["day_of_year"], hour, v["site_lat"], v["site_lon"], v["utc_offset"])
            dni, dhi = sun.clear_sky(el, v["site_alt"] + v["alt_rel"])
            cloud = cloud_depth if (cloud_len > 0 and cloud_t <= t <= cloud_t + cloud_len) else 0.0
            light, cosi, shade = sun.panel_light(dni, dhi, el, az, phi, theta, psi, strg.n, v["pod_h"], cloud, strg.layout)
            tc = pv.cell_temp(v["t_air"], sum(light) / len(light), v["t_rise"])
            Vc, Ic = strg.curve(light, tc)
            lo, hi = mppt.window(v_bat, float(Vc[0]), v["mppt_vmin"], strg.boost)
            Pc = Vc * Ic
            ok = (Vc >= lo) & (Vc <= hi + 1e-9)
            p_avail = float(Pc[ok].max()) if ok.any() else 0.0
            for name, tr in trackers.items():
                x = tr.propose()
                v_op = lo + x * (hi - lo)
                p_meas = strg.current_at(Vc, Ic, v_op) * v_op
                p_noisy = p_meas * (1 + rng.gauss(0, v["mppt_noise"] / 100))
                tr.observe(p_noisy, t, span=hi - lo)
                last_p[name] = p_meas
                harvest[name] += p_meas * v["mppt_dt"]
            curve_cache = (Vc, Ic, lo, hi)
            sun_info = (el, az, cosi, cloud, shade, sum(light) / len(light))
        # ---- cost terms (MR2 eq. 30 style) after the first 20 s
        if t > 20.0:
            n_sq += 1
            sq["rate_r"] += ap.roll.err ** 2
            sq["rate_p"] += ap.pitch.err ** 2
            sq["ste"] += (ap.tecs.ste_err / 10.0) ** 2
            sq["seb"] += (ap.tecs.seb_err / 10.0) ** 2
            sq["xtrack"] += ap.l1.xtrack ** 2
            sq["alt"] += (h - v["alt_rel"]) ** 2
            sq["spd"] += (V - V0) ** 2
            sq["da"] += math.degrees(da) ** 2
            sq["de"] += math.degrees(de - de_tr) ** 2
            sq["thr"] += (100 * thr) ** 2
            sq["th_c"] += math.degrees(ap.theta_c) ** 2
            if prev_cmd is not None:
                sq["dthr"] += (100 * (ap.thr - prev_cmd[0]) / DT) ** 2
                sq["dth_c"] += (math.degrees(ap.theta_c - prev_cmd[1]) / DT) ** 2
            prev_cmd = (ap.thr, ap.theta_c)
        # ---- log
        if k % LOG_EVERY == 0:
            L_ = log
            L_["t"].append(t); L_["N"].append(N); L_["E"].append(E); L_["h"].append(h); L_["V"].append(V)
            L_["phi"].append(phi); L_["theta"].append(theta); L_["psi"].append(psi)
            L_["phi_c"].append(ap.phi_c); L_["theta_c"].append(ap.theta_c); L_["thr"].append(thr)
            L_["da"].append(da); L_["de"].append(de); L_["p_load"].append(p_load); L_["p_motor"].append(p_motor)
            L_["i_motor"].append(i_m); L_["rpm"].append(rpm)
            L_["p_avail"].append(p_avail); L_["wn"].append(wn); L_["we"].append(we); L_["w_up"].append(w_up)
            L_["mass"].append(af.m); L_["xtrack"].append(ap.l1.xtrack); L_["v_bat"].append(v_bat)
            L_["ste_err"].append(ap.tecs.ste_err); L_["seb_err"].append(ap.tecs.seb_err)
            L_["rate_err_r"].append(ap.roll.err); L_["rate_err_p"].append(ap.pitch.err)
            L_["u_mf_roll"].append(ap.u_mf["roll"]); L_["u_mf_pitch"].append(ap.u_mf["pitch"])
            L_["u_mf_t1"].append(ap.u_mf["tecs1"]); L_["u_mf_t2"].append(ap.u_mf["tecs2"])
            L_["phi3_roll"].append(ap.mf["roll"].phi[2]); L_["phi3_t1"].append(ap.mf["tecs1"].phi[2])
            L_["l1_mode"].append(ap.l1.mode)
            if strg:
                el, az, cosi, cloud, shade, lt = sun_info if len(sun_info) == 6 else (0, 0, 0, 0, [0], 0)
                L_["sun_el"].append(el); L_["sun_az"].append(az); L_["cosi"].append(cosi)
                L_["cloud"].append(cloud); L_["shade"].append(max(shade) if shade else 0.0); L_["light"].append(lt)
                Vc, Ic, lo, hi = curve_cache
                # resample on a voltage grid (V decreasing, like the string curve)
                vg = np.linspace(max(float(Vc[0]), 0.1), 0.0, 56)
                ig = np.interp(vg, Vc[::-1], Ic[::-1])
                L_["curve"].append((vg.round(3).tolist(), (vg * ig).round(4).tolist(), lo, hi))
                for name, tr in trackers.items():
                    L_["P_" + name].append(last_p[name])
                    L_["V_" + name].append(lo + tr.x * (hi - lo))
                hb = trackers[TRACKERS[0]]
                pop = [lo + min(1, max(0, x)) * (hi - lo) for x in hb.pos]
                L_["pop"].append((pop, hb.phase, lo + hb.best_x * (hi - lo)))
                L_["phase"].append(hb.phase)
                L_["formula"].append(hb.formula)
                L_["shade_p"].append([round(x, 3) for x in shade])
            else:
                for key in ("sun_el", "sun_az", "cosi", "cloud", "shade", "light"):
                    L_[key].append(0.0)
        if progress and k % 2000 == 0:
            progress(k / n_steps)
    arr = {k: np.array(x) for k, x in log.items() if k not in ("curve", "pop", "phase", "formula", "shade_p", "l1_mode")}
    for k in ("curve", "pop", "phase", "formula", "shade_p", "l1_mode"):
        arr[k] = log[k]
    n = max(n_sq, 1)
    cost = {k: x / n for k, x in sq.items()}
    tw = v["t_window"]
    summary = dict(
        mass=mass, rho=rho, alpha_trim=math.degrees(a_tr), drag_trim=d_tr,
        p_load=energy_load / tw,
        tracking=cost["rate_r"] / 100 + cost["rate_p"] / 100 + cost["ste"] + cost["seb"],
        effort=(cost["da"] + cost["de"]) / 10 + cost["thr"] / 100 + cost["th_c"] / 10,
        rms_xtrack=math.sqrt(cost["xtrack"]), rms_alt=math.sqrt(cost["alt"]), rms_spd=math.sqrt(cost["spd"]),
        rms_rate_r=math.sqrt(cost["rate_r"]), rms_rate_p=math.sqrt(cost["rate_p"]),
        chatter=math.sqrt(cost["dthr"]) / 10 + math.sqrt(cost["dth_c"]),
        harvest={k: x / tw for k, x in harvest.items()},
        p_avail=float(np.mean(arr["p_avail"])) if strg else 0.0,
        searches={k: tr.searches for k, tr in trackers.items()},
        i_motor_max=float(np.max(arr["i_motor"])),
        mfac_resets={k: m.resets for k, m in ap.mf.items()},
    )
    summary["eta_track"] = {k: (x / summary["p_avail"] if summary["p_avail"] > 1e-6 else 0.0)
                            for k, x in summary["harvest"].items()}
    return arr, summary


def full_throttle(v):
    """Static and cruise-speed current at 100 % throttle on a full 3S pack (ESC check)."""
    prop = Prop(v)
    vb = Battery(v).ocv(1.0)
    rho = air_density(v["site_alt"], v["t_air"])
    out = {}
    for V in (0.0, v["v_cruise"]):
        prop.w = 1500
        T, ib, im, rpm = prop.solve(1.0, vb - 0.5, V, rho)
        out[V] = dict(thrust=T, i_bat=ib, i_motor=im, rpm=rpm, p_in=ib * vb)
    # throttle that keeps the motor current at the ESC rating, static
    lo, hi = 0.05, 1.0
    for _ in range(30):
        mid = (lo + hi) / 2
        prop.w = 1500
        _T, _ib, im, _r = prop.solve(mid, vb - 0.5, 0.0, rho)
        lo, hi = (mid, hi) if im < v["esc_imax"] else (lo, mid)
    out["thr_for_esc"] = lo
    return out


def orbit_attitude(v, t, V, wind_vec):
    """Heading and bank on the loiter circle at time t (steady orbit with wind)."""
    R = v["loiter_rad"]
    wn, we = wind_vec
    omega = V / R
    psi = (omega * t) % (2 * math.pi) * (1 if v["loiter_dir"] >= 0 else -1)
    vg = V + wn * math.cos(psi) + we * math.sin(psi)
    phi = math.atan(vg * vg / (G * R)) * (1 if v["loiter_dir"] >= 0 else -1)
    return phi, psi


def endurance(v, solar_mode, tracker, p_load, eta_track, t_max_h=8.0, dt=2.0, seed=3):
    """Flight until the battery reserve. Returns dict of time series and the flight time (s)."""
    bat = Battery(v)
    ps = panel_set(v, solar_mode)
    charging = ps is not None and solar_mode == SOLAR_MODES[0]
    strg = pv.String(ps, bypass=v["bypass"] >= 0.5, tcv=v["t_coef_v"], tci=v["t_coef_i"]) if ps else None
    rng = random.Random(seed)
    # clouds: blocks of 1-5 min covering cloud_hours % of the time
    clouds = []
    share = v["cloud_hours"] / 100.0
    t = 0.0
    while t < t_max_h * 3600:
        gap = rng.expovariate(1.0 / max(180.0 * (1 - share) / max(share, 1e-3), 1.0)) if share > 0 else 1e9
        t += gap
        dur = rng.uniform(60, 300)
        clouds.append((t, t + dur))
        t += dur
    wn = -v["wind_speed"] * math.cos(math.radians(v["wind_dir"]))
    we = -v["wind_speed"] * math.sin(math.radians(v["wind_dir"]))
    theta = 0.05
    reserve = v["reserve"] / 100.0
    ts, socs, psol, pav, vbat = [], [], [], [], []
    t = 0.0
    ci = 0
    v_bat = bat.ocv()
    t_end = None
    while t < t_max_h * 3600:
        hour = v["t_start"] + t / 3600.0
        p_sun = 0.0
        p_av = 0.0
        if strg:
            el, az = sun.sun_position(v["day_of_year"], hour, v["site_lat"], v["site_lon"], v["utc_offset"])
            dni, dhi = sun.clear_sky(el, v["site_alt"] + v["alt_rel"])
            while ci < len(clouds) and clouds[ci][1] < t:
                ci += 1
            cloud = 0.8 if (ci < len(clouds) and clouds[ci][0] <= t <= clouds[ci][1]) else 0.0
            phi, psi = orbit_attitude(v, t + rng.random() * 30, v["v_cruise"], (wn, we))
            light, _c, _s = sun.panel_light(dni, dhi, el, az, phi, theta, psi, strg.n, v["pod_h"], cloud, strg.layout)
            tc = pv.cell_temp(v["t_air"], sum(light) / len(light), v["t_rise"])
            Vc, Ic = strg.curve(light, tc)
            lo, hi = mppt.window(v_bat, float(Vc[0]), v["mppt_vmin"], strg.boost)
            Pc = Vc * Ic
            ok = (Vc >= lo) & (Vc <= hi + 1e-9)
            p_av = float(Pc[ok].max()) if ok.any() else 0.0
            if charging:
                p_sun = p_av * eta_track * (ps.get("eff") or v["mppt_eff"])
        v_bat, _i = bat.step(p_load - p_sun, dt)
        ts.append(t); socs.append(bat.soc); psol.append(p_sun); pav.append(p_av); vbat.append(v_bat)
        if bat.soc <= reserve or v_bat < bat.v_cut:
            t_end = t
            break
        t += dt
    if t_end is None:
        t_end = t
    return dict(t=np.array(ts), soc=np.array(socs), p_sun=np.array(psol), p_avail=np.array(pav),
                v_bat=np.array(vbat), t_end=t_end, e_sun=float(np.sum(psol) * dt / 3600),
                e_bat=bat.energy_out / 3600)


CASES = [
    # label, solar mode, tracker, autopilot index, panel set override
    ("No solar parts", SOLAR_MODES[2], None, 0, None),
    ("No solar parts", SOLAR_MODES[2], None, 1, None),
    ("Panels fitted, MPPT off", SOLAR_MODES[1], None, 1, None),
    ("Panels + P&O", SOLAR_MODES[0], "P&O", 1, None),
    ("Panels + PSO", SOLAR_MODES[0], "PSO", 1, None),
    ("Panels + BWO", SOLAR_MODES[0], "BWO (beluga, plain)", 1, None),
    ("Panels + HBWO", SOLAR_MODES[0], "HBWO (beluga, hybrid)", 0, None),
    ("Panels + HBWO", SOLAR_MODES[0], "HBWO (beluga, hybrid)", 1, None),
]
C60 = "SunPower C60: 8 strips 125x42 mm + step-up MPPT (to buy)"
CASES_WHATIF = [
    ("C60 strips (to buy) + P&O", SOLAR_MODES[0], "P&O", 1, C60),
    ("C60 strips (to buy) + HBWO", SOLAR_MODES[0], "HBWO (beluga, hybrid)", 1, C60),
]


def cruise_power(v, adaptive, extra=0.0, pairs=3):
    """Mean electrical load of the loiter, W, with `extra` grams on the wing without solar parts.

    One 240 s window is not enough: its slow updraughts and downdraughts shift the mean by ±4 W. Every turbulence
    record is flown twice, the second time mirrored, so the free lift cancels; a pair repeats within ±0.5 W.
    """
    p = [fly(dict(v, seed=int(v["seed"]) + k, turb_sign=sg, mass_extra=float(extra)), adaptive, SOLAR_MODES[2])[1]["p_load"]
         for k in range(pairs) for sg in (1, -1)]
    return sum(p) / len(p)


def run_all(params, progress=None):
    """Every detailed window and every endurance case. Returns a result dict."""
    v = params.values()
    res = {"values": v, "flights": {}, "cases": []}
    jobs = []
    for panel in (v["panel_set"], C60):
        for mode in (SOLAR_MODES[2], SOLAR_MODES[0]):
            if mode == SOLAR_MODES[2] and panel == C60:
                continue
            for ai in (0, 1):
                jobs.append((panel, mode, ai))
    for j, (panel, mode, ai) in enumerate(jobs):
        vv = dict(v, panel_set=panel)

        def prog(f, j=j):
            if progress:
                progress(0.5 * (j + f) / len(jobs), f"flight {j + 1}/{len(jobs)}")
        arr, summ = fly(vv, ai == 1, mode, progress=prog)
        res["flights"][(panel, mode, ai)] = (arr, summ)
    m0 = mass_budget(v, SOLAR_MODES[2])[1]
    for j, (panel, mode, ai) in enumerate(jobs):
        if progress:
            progress(0.5 + 0.45 * j / len(jobs), "mean power over several wind records")
        s = res["flights"][(panel, mode, ai)][1]
        s["p_cruise"] = cruise_power(v, ai == 1, (s["mass"] - m0) * 1000)
    for label, mode, trk, ai, panel in CASES + CASES_WHATIF:
        panel = panel or v["panel_set"]
        vv = dict(v, panel_set=panel)
        fmode = SOLAR_MODES[2] if mode == SOLAR_MODES[2] else SOLAR_MODES[0]
        arr, summ = res["flights"][(panel, fmode, ai)]
        eta = summ["eta_track"].get(trk, 0.0) if trk else 0.0
        end = endurance(vv, mode, trk, summ["p_cruise"], eta)
        res["cases"].append(dict(label=label, mode=mode, tracker=trk or "-", autopilot=AUTOPILOTS[ai],
                                 panel=panel, mass=summ["mass"], p_load=summ["p_cruise"], eta=eta,
                                 t_end=end["t_end"], e_sun=end["e_sun"], end=end, summ=summ))
        if progress:
            progress(0.97, "endurance")
    res["throttle"] = full_throttle(v)
    return res
