"""Solar panels: single-diode model per panel, panels in series, optional bypass diodes.

Per panel (Ns cells in series), with the shunt resistance neglected, the voltage is explicit in the current:

    V(I) = Ns·n·Vt · ln((Iph − I)/I0 + 1) − Rs·I,      Iph = Isc·G/1000·(1 + αI(Tc − 25))

so the string curve is built on a current grid without solving any implicit equation. A panel whose
photocurrent is below the string current is reverse-biased: with a bypass diode it drops −0.4 V, without
one it blocks (large negative voltage), so the string current cannot pass it.
"""
import math

import numpy as np

K_B, Q_E = 1.380649e-23, 1.602176634e-19
N_IDEAL = 1.3
V_BYPASS = -0.4
V_BLOCK = -40.0


class Panel:
    def __init__(self, voc, isc, vmp, imp, ns):
        self.voc, self.isc, self.vmp, self.imp, self.ns = voc, isc, vmp, imp, ns
        vt = K_B * 298.15 / Q_E
        self.a = ns * N_IDEAL * vt
        self.i0 = isc / (math.exp(voc / self.a) - 1)
        rs = (self.a * math.log((isc - imp) / self.i0 + 1) - vmp) / imp
        self.rs = max(rs, 0.0)

    def params_at(self, g, tc, tcv, tci):
        """Photocurrent and saturation current at light g (W/m²) and cell temperature tc (°C)."""
        iph = self.isc * g / 1000.0 * (1 + tci / 100 * (tc - 25))
        voc_t = self.voc * (1 + tcv / 100 * (tc - 25))
        a = self.a * (tc + 273.15) / 298.15
        i0 = self.isc * (1 + tci / 100 * (tc - 25)) / (math.exp(voc_t / a) - 1)
        return iph, i0, a


class String:
    """n identical panels in series, or np equal strings of them in parallel."""

    def __init__(self, preset, n=None, bypass=True, tcv=-0.35, tci=0.05):
        self.panel = Panel(preset["voc"], preset["isc"], preset["vmp"], preset["imp"], preset["ns"])
        self.n = n or preset["n"]
        self.np = preset.get("np", 1)
        self.layout = preset.get("layout")
        self.boost = preset.get("boost", False)
        self.bypass = bypass
        self.tcv, self.tci = tcv, tci
        self.stc_power = self.n * preset["vmp"] * preset["imp"]
        self.grid = np.linspace(0.0, 1.0, 241)

    def curve(self, light, tc):
        """Return (V, I) arrays of the whole array, V decreasing with I, for per-panel light list."""
        if self.np == 1:
            return self._series(light, tc)
        k = self.n // self.np
        parts = [self._series(light[i:i + k], tc) for i in range(0, self.n, k)]
        V = np.linspace(max(p[0][0] for p in parts), 0.0, 481)
        return V, sum(np.interp(V, p[0][::-1], p[1][::-1], right=0.0) for p in parts)

    def _series(self, light, tc):
        p = self.panel
        pars = [p.params_at(g, tc, self.tcv, self.tci) for g in light]
        imax = max(max(x[0] for x in pars), 1e-6)
        I = self.grid * imax
        V = np.zeros_like(I)
        for iph, i0, a in pars:
            arg = (iph - I) / i0 + 1.0
            vi = np.where(arg > 1e-300, a * np.log(np.maximum(arg, 1e-300)) - p.rs * I, -1e9)
            vi = np.where(I > iph, V_BYPASS if self.bypass else V_BLOCK, vi)
            V = V + np.maximum(vi, V_BYPASS if self.bypass else V_BLOCK)
        return V, I

    @staticmethod
    def current_at(V, I, v_op):
        """String current at the operating voltage v_op (interpolated on the curve)."""
        if v_op >= V[0]:
            return 0.0
        # V decreases along I: reverse both for np.interp
        return float(np.interp(v_op, V[::-1], I[::-1]))

    @staticmethod
    def mpp(V, I):
        P = V * I
        k = int(np.argmax(P))
        return float(V[k]), float(I[k]), float(P[k])

    @staticmethod
    def peaks(V, I, v_lo):
        """Local maxima of P(V) above v_lo: list of (V, P), largest first."""
        P = V * I
        out = []
        for k in range(1, len(P) - 1):
            if P[k] >= P[k - 1] and P[k] >= P[k + 1] and V[k] > v_lo and P[k] > 1e-3:
                out.append((float(V[k]), float(P[k])))
        out.sort(key=lambda t: -t[1])
        return out


def cell_temp(t_air, g, k_rise):
    return t_air + k_rise * g
