"""Flying wing model: aerodynamics, motor + propeller, LiPo battery.

Longitudinal and lateral dynamics follow the design models of MR2 (eq. 1-4): roll is driven by the
aileron part of the elevons against roll damping, pitch by the elevator part against pitch stiffness and
damping; the path (speed V, flight path γ, heading ψ) follows lift, drag, thrust and weight.
"""
import math

G = 9.80665


class Prop:
    """Motor + propeller: the shaft speed that balances motor and propeller torque."""

    def __init__(self, v):
        self.kv = v["kv"] * 2 * math.pi / 60          # rad/s per volt
        self.rm, self.i0 = v["rm"], v["i0"]
        self.d = v["prop_d"] * 0.0254
        self.pitch = v["prop_p"] * 0.0254
        self.ct0, self.cp0 = v["ct0"], v["cp0"]
        self.j_t0 = 1.35 * self.pitch / self.d          # advance ratio at zero thrust
        self.j_p0 = 1.60 * self.pitch / self.d          # advance ratio at zero power
        self.eta_esc = v["esc_eff"]
        self.w = 500.0

    def coeffs(self, J):
        ct = self.ct0 * (1 - J / self.j_t0)
        cp = self.cp0 * max(1 - (J / self.j_p0) ** 2, 0.05)
        return ct, cp

    def solve(self, throttle, v_bat, airspeed, rho):
        """Thrust (N), battery-side current (A), motor current (A), rpm."""
        vm = max(throttle, 0.0) * v_bat
        if vm < 0.3:
            self.w = 0.0
            return 0.0, 0.0, 0.0, 0.0
        w = max(self.w, 200.0)
        for _ in range(6):
            n = w / (2 * math.pi)
            J = airspeed / max(n * self.d, 1e-3)
            _ct, cp = self.coeffs(J)
            q_prop = cp * rho * n * n * self.d ** 5 / (2 * math.pi)
            i_m = self.i0 + q_prop * self.kv
            w_new = (vm - i_m * self.rm) * self.kv
            w = max(0.5 * w + 0.5 * w_new, 0.0)
        self.w = w
        n = w / (2 * math.pi)
        J = airspeed / max(n * self.d, 1e-3)
        ct, cp = self.coeffs(J)
        thrust = max(ct * rho * n * n * self.d ** 4, 0.0)
        q_prop = cp * rho * n * n * self.d ** 5 / (2 * math.pi)
        i_m = self.i0 + q_prop * self.kv
        p_in = vm * i_m / self.eta_esc
        return thrust, p_in / v_bat, i_m, w * 60 / (2 * math.pi)


class Battery:
    OCV = [(0, 3.27), (5, 3.61), (10, 3.69), (20, 3.73), (30, 3.77), (40, 3.79), (50, 3.82), (60, 3.87),
           (70, 3.92), (80, 4.00), (90, 4.08), (100, 4.20)]

    def __init__(self, v):
        self.cells = int(v["cells"])
        self.cap_as = v["cap"] * 3600.0
        self.r = v["r_cell"] * self.cells
        self.soc = v["soc0"] / 100.0
        self.v_cut = v["v_cut"] * self.cells
        self.energy_out = 0.0
        self.energy_in = 0.0

    def ocv(self, soc=None):
        s = 100 * (self.soc if soc is None else soc)
        s = max(0.0, min(100.0, s))
        for (a, va), (b, vb) in zip(self.OCV, self.OCV[1:]):
            if s <= b:
                return self.cells * (va + (vb - va) * (s - a) / (b - a))
        return self.cells * 4.2

    def step(self, p_net, dt):
        """p_net > 0 discharges. Returns terminal voltage and current."""
        e = self.ocv()
        disc = e * e - 4 * self.r * p_net
        i = (e - math.sqrt(max(disc, 0.0))) / (2 * self.r) if p_net != 0 else 0.0
        self.soc -= i * dt / self.cap_as
        self.soc = min(1.0, self.soc)
        if p_net > 0:
            self.energy_out += p_net * dt
        else:
            self.energy_in -= p_net * dt
        return e - i * self.r, i


class Airframe:
    def __init__(self, v, mass, rho):
        self.v = v
        self.m0 = mass
        self.m = mass
        self.rho = rho
        self.S, self.b = v["area"], v["span"]
        self.c = self.S / self.b
        self.k = 1.0 / (math.pi * v["oswald"] * self.b ** 2 / self.S)
        self.jx, self.jy = v["jx"], v["jy"]
        self.eff = 1.0                       # elevon effectiveness (damage)
        self.alpha_stall = (v["clmax"] - v["cl0"]) / v["cla"]

    def set_mass(self, m):
        # payload near the centre of gravity: inertia grows a little (0.06 m radius of gyration)
        self.jx = self.v["jx"] + (m - self.m0) * 0.06 ** 2
        self.jy = self.v["jy"] + (m - self.m0) * 0.05 ** 2
        self.m = m

    def cl(self, alpha):
        v = self.v
        if alpha <= self.alpha_stall:
            return v["cl0"] + v["cla"] * alpha
        return v["clmax"] - 2.0 * (alpha - self.alpha_stall)    # gentle stall break

    def forces(self, V, alpha, da, de):
        v = self.v
        qbar = 0.5 * self.rho * V * V
        cl = self.cl(alpha)
        cd = v["cd0"] + self.k * cl * cl + 0.03 * (abs(da) + abs(de))
        return qbar * self.S * cl, qbar * self.S * cd, qbar

    def roll_acc(self, qbar, V, p, da):
        v = self.v
        L = qbar * self.S * self.b * (v["clp"] * p * self.b / (2 * max(V, 3.0)) + v["clda"] * self.eff * da)
        return L / self.jx

    def pitch_acc(self, qbar, V, alpha, q, de):
        v = self.v
        M = qbar * self.S * self.c * (v["cm0"] + v["cma"] * alpha + v["cmq"] * q * self.c / (2 * max(V, 3.0))
                                      + v["cmde"] * self.eff * de)
        return M / self.jy
