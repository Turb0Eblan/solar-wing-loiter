"""MPPT trackers for the 4 A buck charger.

The tracker sets the panel operating voltage v (the buck duty is d = V_bat / v) once per sample and reads
back the panel power. The search variable is x in [0, 1] (lb = 0, ub = 1 as in MR1, table 6.1):

    v = v_lo + x (v_hi − v_lo),    v_lo = V_bat + headroom,  v_hi = open-circuit voltage of the string

Each fitness evaluation costs one sample, so a metaheuristic spends (population x iterations) samples per
search, then holds the best point until the power changes enough to search again.

HBWO = beluga whale optimisation (Zhong et al.) + the hybrid initialisation of MR1, section 5:
    opposition       X_op = ub + lb − X                                (27)
    adaptive         X_ad = X_op if r < α else X                       (28)
    logistic chaos   z(n+1) = μ z(n) (1 − z(n)),  X_ch = lb + (ub − lb) z  (29, 30)
    hybrid           X = X_ad if r9 < β else X_ch                      (31)
Exploration (20), exploitation with Lévy flight (21-23) and whale fall (24-26) follow the BWO paper.
"""
import math
import random

import numpy as np


def levy(rng, beta=1.5):
    sig = (math.gamma(1 + beta) * math.sin(math.pi * beta / 2)
           / (math.gamma((1 + beta) / 2) * beta * 2 ** ((beta - 1) / 2))) ** (1 / beta)
    return 0.05 * rng.gauss(0, 1) * sig / abs(rng.gauss(0, 1)) ** (1 / beta)


class Tracker:
    name = ""
    phase = "hold"

    def __init__(self, cfg, seed=1):
        self.cfg = cfg
        self.rng = random.Random(seed)
        self.x = 0.8
        self.t = 0.0
        self.p_ref = None
        self.searches = 0
        self.formula = ""

    def propose(self):
        return self.x

    def observe(self, p, t):
        self.t = t


class PandO(Tracker):
    name = "P&O"
    phase = "climb"

    def __init__(self, cfg, seed=1):
        super().__init__(cfg, seed)
        self.dir = -1.0
        self.p_last = 0.0
        self.phase = "climb"
        self.formula = "v(k+1) = v(k) + Δv · sign(ΔP · Δv)"

    def observe(self, p, t, span=1.0):
        super().observe(p, t)
        if p < self.p_last:
            self.dir = -self.dir
        self.p_last = p
        self.x = min(1.0, max(0.0, self.x + self.dir * self.cfg["po_step"] / max(span, 1e-3)))


class Swarm(Tracker):
    """Common part of the population trackers: search -> hold -> search again."""

    def __init__(self, cfg, seed=1):
        super().__init__(cfg, seed)
        self.n = int(cfg["hb_pop"])
        self.tmax = int(cfg["hb_iter"])
        self.pos = []
        self.fit = []
        self.best_x, self.best_p = 0.8, -1.0
        self.queue = []          # candidate positions waiting for a sample
        self.pending = None      # (index, x) of the sample in progress
        self.it = 0
        self.last_search_t = -1e9
        self.start_search()

    # -- to be filled by subclasses
    def init_population(self):
        return [self.rng.random() for _ in range(self.n)]

    def next_generation(self):
        return list(self.pos)

    # -- engine
    def start_search(self):
        self.searches += 1
        self.phase = "search"
        self.it = 0
        self.pos = self.init_population()
        self.fit = [-1.0] * self.n
        self.queue = [(i, x) for i, x in enumerate(self.pos)]
        self.new = None
        self.best_p = -1.0

    def propose(self):
        if self.phase == "search" and self.queue:
            self.pending = self.queue.pop(0)
            self.x = self.pending[1]
        else:
            self.pending = None
            self.x = self.best_x
        return self.x

    def observe(self, p, t, span=1.0):
        super().observe(p, t)
        if self.pending is not None:
            i, x = self.pending
            if self.new is None:          # evaluating the initial population
                self.fit[i] = p
            elif p > self.fit[i]:         # greedy selection of the new position
                self.pos[i], self.fit[i] = x, p
            if p > self.best_p:
                self.best_x, self.best_p = x, p
            if not self.queue:
                self.it += 1
                spread = max(self.pos) - min(self.pos)
                if self.it > self.tmax or spread < 0.01:
                    self.phase = "hold"
                    self.x = self.best_x
                    self.p_ref = None
                    self.last_search_t = t
                else:
                    self.new = self.next_generation()
                    self.queue = [(i, min(1.0, max(0.0, x))) for i, x in enumerate(self.new)]
            return
        # holding: fine tracking with a small P&O step; a sudden jump of power between two samples
        # (shadow edge, cloud) or a large drift since the search means the curve changed: search again
        if self.p_ref is None:
            self.p_ref, self.p_prev, self.dir = p, p, 1.0
            return
        jump = abs(p - self.p_prev) > self.cfg["hb_retrig"] / 100 * max(self.p_prev, 1e-3)
        drift = abs(p - self.p_ref) > 4 * self.cfg["hb_retrig"] / 100 * max(self.p_ref, 1e-3)
        if (jump or drift) and t - self.last_search_t > 2.0:
            self.start_search()
            return
        if p < self.p_prev:
            self.dir = -self.dir
        self.p_prev = p
        self.best_x = min(1.0, max(0.0, self.best_x + self.dir * 0.5 * self.cfg["po_step"] / max(span, 1e-3)))
        self.x = self.best_x


class BWO(Swarm):
    name = "BWO"
    formula_explore = "X(T+1) = X_i + (X_r − X_i)(1 + r1) sin(2π r2)"
    formula_exploit = "X(T+1) = r3·X_best − r4·X_i + C1·LF·(X_r − X_i)"
    formula_fall = "X(T+1) = r5·X_i − r6·X_r + r7·X_step"

    def next_generation(self):
        r = self.rng
        T, Tm = self.it, self.tmax
        wf = 0.1 - 0.05 * T / Tm
        out = []
        for i, x in enumerate(self.pos):
            bf = r.random() * (1 - T / (2 * Tm))
            xr = self.pos[r.randrange(self.n)]
            if bf > 0.5:
                nx = x + (xr - x) * (1 + r.random()) * math.sin(2 * math.pi * r.random())
                self.formula = self.formula_explore
            else:
                c1 = 2 * r.random() * (1 - T / Tm)
                nx = r.random() * self.best_x - r.random() * x + c1 * levy(r) * (xr - x)
                self.formula = self.formula_exploit
                if bf <= wf:
                    c2 = 2 * wf * self.n
                    step = 1.0 * math.exp(-c2 * T / Tm)
                    nx = r.random() * x - r.random() * xr + r.random() * step
                    self.formula = self.formula_fall
            out.append(nx)
        return out


class HBWO(BWO):
    name = "HBWO"

    def init_population(self):
        c = self.cfg
        z = c["hb_z0"] + 0.013 * self.searches        # a fresh chaotic sequence for each search
        out = []
        for _ in range(self.n):
            z = c["hb_mu"] * z * (1 - z)
            x_ch = z
            x = self.rng.random()
            x_op = 1.0 - x
            x_ad = x_op if self.rng.random() < c["hb_alpha"] else x
            out.append(x_ad if self.rng.random() < c["hb_beta"] else x_ch)
        # keep the last best point in the new search (warm start)
        if self.best_x is not None and self.searches > 1:
            out[0] = self.best_x
        self.formula = "X = X_adaptive if r9 < β else lb + (ub − lb)·z,  z ← μz(1 − z)"
        return out


class PSO(Swarm):
    name = "PSO"

    def init_population(self):
        self.vel = [0.0] * self.n
        self.pbest = None
        self.formula = "v ← w·v + c1 r1 (p_best − x) + c2 r2 (g_best − x)"
        return [(i + 0.5) / self.n for i in range(self.n)]

    def next_generation(self):
        if self.pbest is None:
            self.pbest = list(self.pos)
        else:
            self.pbest = list(self.pos)
        w = self.cfg["pso_w"]
        out = []
        for i, x in enumerate(self.pos):
            self.vel[i] = (w * self.vel[i] + 1.2 * self.rng.random() * (self.pbest[i] - x)
                           + 1.6 * self.rng.random() * (self.best_x - x))
            out.append(x + self.vel[i])
        return out


def make(name, cfg, seed=1):
    if name.startswith("HBWO"):
        return HBWO(cfg, seed)
    if name.startswith("BWO"):
        return BWO(cfg, seed)
    if name.startswith("PSO"):
        return PSO(cfg, seed)
    return PandO(cfg, seed)


def buck_ok(v_pv, v_bat, headroom):
    return v_pv >= v_bat + headroom


def window(v_bat, voc, headroom, boost=False):
    """Voltages the converter can use: above the battery for a step-down board, below it for a step-up one."""
    if boost:
        hi = min(voc, v_bat - headroom)
        return min(1.0, 0.5 * hi), hi
    lo = v_bat + headroom
    return lo, max(voc, lo + 0.1)


def positions_to_v(xs, lo, hi):
    return [lo + min(1, max(0, x)) * (hi - lo) for x in xs]


__all__ = ["make", "window", "positions_to_v", "np"]
