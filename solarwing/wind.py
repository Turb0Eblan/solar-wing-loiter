"""Wind: mean wind with a slow direction swing, Dryden turbulence (MIL-F-8785C, low altitude) and a
1 − cos gust. Returns the horizontal wind (NED, m/s) and the vertical gust (m/s, up positive)."""
import math
import random

W20 = {0: 0.0, 1: 7.7, 2: 15.4}     # wind at 20 ft for light / moderate turbulence (m/s)


class Wind:
    def __init__(self, v, h, seed=7):
        self.v = v
        self.rng = random.Random(seed)
        self.h = max(h, 10.0)
        lvl = int(v["turb"])
        self.sw = 0.1 * W20.get(lvl, 0.0)
        self.sign = v.get("turb_sign", 1)      # -1: the same turbulence mirrored
        k = (0.177 + 0.000823 * self.h)
        self.su = self.sw / k ** 0.4
        self.lu = self.h / k ** 1.2
        self.lw = self.h
        self.ug = self.vg = self.wg = 0.0

    def mean(self, t):
        v = self.v
        sw = math.radians(v["wind_swing"]) * math.sin(2 * math.pi * t / max(v["wind_swing_T"], 1.0))
        frm = math.radians(v["wind_dir"]) + sw
        # wind FROM direction frm blows TOWARDS frm + 180°
        return -v["wind_speed"] * math.cos(frm), -v["wind_speed"] * math.sin(frm)

    def gust(self, t):
        v = self.v
        t0, T = v["gust_t"], max(v["gust_len"], 0.1)
        if t0 <= 0 or not (t0 <= t <= t0 + T):
            return 0.0
        return 0.5 * v["gust_v"] * (1 - math.cos(2 * math.pi * (t - t0) / T))

    def step(self, t, dt, V):
        """Advance turbulence; return (wn, we, w_up)."""
        V = max(V, 3.0)
        if self.sw > 0:
            au = math.exp(-V * dt / self.lu)
            aw = math.exp(-V * dt / self.lw)
            self.ug = au * self.ug + self.su * math.sqrt(1 - au * au) * self.rng.gauss(0, 1)
            self.vg = au * self.vg + self.su * math.sqrt(1 - au * au) * self.rng.gauss(0, 1)
            self.wg = aw * self.wg + self.sw * math.sqrt(1 - aw * aw) * self.rng.gauss(0, 1)
        wn, we = self.mean(t)
        g = self.gust(t)
        frm = math.radians(self.v["wind_dir"])
        wn += self.sign * self.ug - g * math.cos(frm)
        we += self.sign * self.vg - g * math.sin(frm)
        return wn, we, self.sign * self.wg
