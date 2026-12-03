"""ArduPlane loiter around home: L1 navigation, TECS, roll and pitch rate controllers, MFAC augmentation.

- L1 loiter: a port of AP_L1_Control::update_loiter (ArduPilot 4.6): PD on the radial error plus the
  centripetal term, with the L1 capture law outside the circle.
- TECS: total energy -> throttle, energy balance -> pitch demand (AP_TECS, simplified: no climb/land
  phases, same parameters).
- Roll / pitch: AP_RollController / AP_PitchController form: desired rate = angle error / TCONST, then
  FF + P + I on the rate error, scaled by κ = V_cruise / V (κ for FF, κ² for P and I), out in degrees
  of ±45 = full throw.
- MFAC (MR2): one corrector per loop, output added to the PID output with σ ∈ {0, 1}.
  The Rainbow has no rudder, so there is no side-slip loop.
"""
import math

from .mfac import MFAC

G = 9.80665


def clamp(x, a, b):
    return a if x < a else b if x > b else x


class L1Loiter:
    def __init__(self, period, damping, radius, direction):
        self.period, self.damping = period, damping
        self.radius, self.dir = radius, 1 if direction >= 0 else -1
        self.xtrack = 0.0
        self.mode = "capture"

    def lat_acc(self, pos_ne, vel_ne):
        vn, ve = vel_ne
        gs = max(math.hypot(vn, ve), 1.0)
        omega = 2 * math.pi / self.period
        kx, kv = omega * omega, 2 * self.damping * omega
        k_l1 = 4 * self.damping ** 2
        l1 = 0.3183099 * self.damping * self.period * gs
        an, ae = pos_ne                    # aircraft relative to the centre
        dist = math.hypot(an, ae)
        un, ue = (an / dist, ae / dist) if dist > 0.1 else (vn / gs, ve / gs)
        xtrack_vel_cap = un * ve - ue * vn          # A_air_unit % groundspeed (2D cross)
        ltrack_vel_cap = -(vn * un + ve * ue)
        nu = clamp(math.atan2(xtrack_vel_cap, ltrack_vel_cap), -math.pi / 2, math.pi / 2)
        acc_cap = k_l1 * gs * gs / l1 * math.sin(nu)
        xtrack_vel_circ = -ltrack_vel_cap
        xtrack_err = dist - self.radius
        self.xtrack = xtrack_err
        pd = xtrack_err * kx + xtrack_vel_circ * kv
        vel_tan = xtrack_vel_cap * self.dir
        if ltrack_vel_cap < 0 and vel_tan < 0:
            pd = max(pd, 0.0)
        ctr = vel_tan * vel_tan / max(0.5 * self.radius, self.radius + xtrack_err)
        acc_circ = self.dir * (pd + ctr)
        if xtrack_err > 0 and self.dir * acc_cap < self.dir * acc_circ:
            self.mode = "capture"
            return acc_cap
        self.mode = "circle"
        return acc_circ


class TECS:
    def __init__(self, v, h_dem, v_dem, alpha_trim):
        self.v = v
        self.h_dem, self.v_dem = h_dem, v_dem
        self.tc = v["tecs_tc"]
        self.ste_max, self.ste_min = 5.0 * G, -2.0 * G
        self.k_thr = 1.0 / (self.tc * (self.ste_max - self.ste_min))
        self.integ_thr = 0.0
        self.integ_seb = alpha_trim * v_dem * G
        self.thr_ff = v["thr_cruise"] / 100.0
        self.ste_err = self.seb_err = 0.0
        self.ste = self.ste_dem = self.seb = self.seb_dem = 0.0

    def update(self, h, hdot, V, vdot, phi, dt, underspeed=False):
        v = self.v
        self.underspeed = underspeed
        spe, ske = G * h, 0.5 * V * V
        spe_dot, ske_dot = G * hdot, V * vdot
        spe_dem, ske_dem = G * self.h_dem, 0.5 * self.v_dem ** 2
        self.ste, self.ste_dem = spe + ske, spe_dem + ske_dem
        ste_err = self.ste_dem - self.ste
        ste_dot_err = -(spe_dot + ske_dot)
        cphi2 = clamp(math.cos(phi) ** 2, 0.1, 1.0)
        ste_dot_dem = v["tecs_rll2thr"] * (1.0 / cphi2 - 1.0)
        ff = self.thr_ff + ste_dot_dem / (self.ste_max - self.ste_min)
        self.integ_thr = clamp(self.integ_thr + ste_err * v["tecs_integ"] * dt * self.k_thr, -0.3, 0.3)
        thr = ff + self.k_thr * (ste_err + ste_dot_err * v["tecs_thr_damp"]) + self.integ_thr
        # energy balance (SPDWEIGHT = 1: both weights 1)
        # SPDWEIGHT = 1: both weights 1; underspeed: speed only (weights 0 and 2), as in AP_TECS
        w_spe, w_ske = (0.0, 2.0) if underspeed else (1.0, 1.0)
        self.seb, self.seb_dem = w_spe * spe - w_ske * ske, w_spe * spe_dem - w_ske * ske_dem
        seb_err = self.seb_dem - self.seb
        seb_dot = w_spe * spe_dot - w_ske * ske_dot
        seb_dot_tot = seb_err / self.tc
        self.integ_seb = clamp(self.integ_seb + (seb_dot_tot - seb_dot) * v["tecs_integ"] * dt,
                               -0.35 * V * G, 0.35 * V * G)
        pitch = (seb_dot_tot + self.integ_seb + v["tecs_ptch_damp"] * (seb_dot_tot - seb_dot)) / (max(V, 5) * G)
        self.ste_err, self.seb_err = ste_err, seb_err
        self.underspeed = underspeed
        return thr, pitch


class RateLoop:
    """AP_RollController / AP_PitchController shape, output in degrees (±45 = full throw)."""

    def __init__(self, tau, ff, p, i, imax=0.666):
        self.tau, self.ff, self.p, self.i = tau, ff, p, i
        self.imax = imax * 45
        self.integ = 0.0
        self.rate_dem = 0.0
        self.err = 0.0

    def update(self, angle_err_deg, rate_deg, kappa, dt, rate_offset=0.0, rate_max=90.0):
        rd = clamp(angle_err_deg / self.tau, -rate_max, rate_max) + rate_offset
        e = rd - rate_deg
        self.integ = clamp(self.integ + self.i * e * kappa * kappa * dt, -self.imax, self.imax)
        out = kappa * self.ff * rd + kappa * kappa * self.p * e + self.integ
        self.rate_dem, self.err = rd, e
        return out


class Autopilot:
    def __init__(self, v, adaptive, h_dem, alpha_trim, theta_trim):
        self.v = v
        self.adaptive = adaptive
        self.l1 = L1Loiter(v["l1_period"], v["l1_damp"], v["loiter_rad"], v["loiter_dir"])
        self.tecs = TECS(v, h_dem, v["v_cruise"], alpha_trim)
        self.roll = RateLoop(v["roll_tau"], v["roll_ff"], v["roll_p"], v["roll_i"])
        self.pitch = RateLoop(v["ptch_tau"], v["ptch_ff"], v["ptch_p"], v["ptch_i"])
        self.pitch.integ = 0.0
        self.v_nom = v["v_cruise"]
        lim = v["mf_lim"] / 100.0
        self.sigma = {k: (adaptive and v[f"mf_{k}"] >= 0.5) for k in ("roll", "pitch", "tecs1", "tecs2")}

        def mk(name, ys, us, ulim):
            return MFAC(name, ys, us, eta=v["mf_eta"], mu=v["mf_mu"], rho=v[f"mf_rho_{name}"],
                        lam=v[f"mf_lam_{name}"], lim=ulim)
        # scales make the one-sample plant gain about 1: y in natural units, u in actuator units
        # roll/pitch: rate (deg/s) vs output (deg of ±45) at 50 Hz; TECS at 10 Hz: energy (m²/s²) vs
        # throttle (0..1) and pitch demand (rad)
        self.mf = {
            "roll": mk("roll", 1.0, 1.0, lim * 45),
            "pitch": mk("pitch", 0.6, 1.0, lim * 45),
            "tecs1": mk("tecs1", 0.04, 0.01, lim * 0.5),
            "tecs2": mk("tecs2", 0.02, 0.01, lim * 0.25),
        }
        self.u_mf = {k: 0.0 for k in self.mf}
        self.phi_c = 0.0
        self.theta_c = theta_trim
        self.thr = v["thr_cruise"] / 100.0
        self.n_calls = 0
        self.out = (0.0, 0.0, v["thr_cruise"] / 100.0)

    def update(self, m, dt):
        """m: measured state dict. Returns (roll_out_deg, pitch_out_deg, throttle 0..1)."""
        v = self.v
        V = max(m["V"], 4.0)
        kappa = clamp(self.v_nom / V, 0.5, 2.0)
        # navigation
        acc = self.l1.lat_acc(m["pos"], m["vel"])
        self.phi_c = clamp(math.atan(acc / G), -math.radians(v["roll_lim"]), math.radians(v["roll_lim"]))
        # TECS at 10 Hz (as in ArduPlane)
        self.n_calls += 1
        if self.n_calls % 5 == 1:
            thr, theta_c = self.tecs.update(m["h"], m["hdot"], V, m["vdot"], m["phi"], 5 * dt,
                                            underspeed=V < 0.9 * v["arspd_min"])
            if self.sigma["tecs1"]:
                self.u_mf["tecs1"] = self.mf["tecs1"].update(self.tecs.ste, self.tecs.ste_dem, thr)
                thr += self.u_mf["tecs1"]
            if self.sigma["tecs2"]:
                self.u_mf["tecs2"] = self.mf["tecs2"].update(self.tecs.seb, self.tecs.seb_dem, theta_c)
                theta_c += self.u_mf["tecs2"]
            if self.tecs.underspeed:
                thr = v["thr_max"] / 100.0
            self.theta_c = clamp(theta_c, math.radians(-20), math.radians(20))
            self.thr = clamp(thr, 0.0, v["thr_max"] / 100.0)
        theta_c, thr = self.theta_c, self.thr
        # attitude
        roll_out = self.roll.update(math.degrees(self.phi_c - m["phi"]), math.degrees(m["p"]), kappa, dt)
        if self.sigma["roll"]:
            self.u_mf["roll"] = self.mf["roll"].update(math.degrees(m["p"]), self.roll.rate_dem, roll_out)
            roll_out += self.u_mf["roll"]
        phi = m["phi"]
        offset = math.degrees(G / V * abs(math.tan(phi) * math.sin(phi))) * math.cos(m["theta"])
        pitch_out = self.pitch.update(math.degrees(theta_c - m["theta"]), math.degrees(m["q"]), kappa, dt,
                                      rate_offset=offset)
        if self.sigma["pitch"]:
            self.u_mf["pitch"] = self.mf["pitch"].update(math.degrees(m["q"]), self.pitch.rate_dem, pitch_out)
            pitch_out += self.u_mf["pitch"]
        self.out = (clamp(roll_out, -45, 45), clamp(pitch_out, -45, 45), thr)
        return self.out
