"""Mamdani fuzzy inference that reads MATLAB .fis files (Fuzzy Logic Toolbox, version 2.0 format).

Supported: gaussmf, gauss2mf, trimf, trapmf; AND = min, OR = max, implication = min, aggregation = max,
centroid defuzzification on 101 points (the toolbox default). When no rule fires the toolbox returns the
middle of the output range; this does the same.
"""
import math
import re

import numpy as np

N_POINTS = 101


def mf_value(kind, p, x):
    x = np.asarray(x, dtype=float)
    if kind == "gaussmf":
        s, c = p
        return np.exp(-((x - c) ** 2) / (2 * s * s))
    if kind == "gauss2mf":
        s1, c1, s2, c2 = p
        y1 = np.where(x < c1, np.exp(-((x - c1) ** 2) / (2 * s1 * s1)), 1.0)
        y2 = np.where(x > c2, np.exp(-((x - c2) ** 2) / (2 * s2 * s2)), 1.0)
        return y1 * y2
    if kind == "trimf":
        a, b, c = p
        l = np.where(b > a, (x - a) / max(b - a, 1e-12), (x >= b).astype(float))
        r = np.where(c > b, (c - x) / max(c - b, 1e-12), (x <= b).astype(float))
        return np.clip(np.minimum(l, r), 0, 1)
    if kind == "trapmf":
        a, b, c, d = p
        l = (x - a) / max(b - a, 1e-12) if b > a else np.where(x >= b, 1.0, 0.0)
        r = (d - x) / max(d - c, 1e-12) if d > c else np.where(x <= c, 1.0, 0.0)
        return np.clip(np.minimum(np.minimum(l, r), 1), 0, 1)
    raise ValueError(f"membership function {kind} is not supported")


class Var:
    def __init__(self, name, rng, mfs):
        self.name, self.range, self.mfs = name, rng, mfs      # mfs: list of (label, kind, params)

    def labels(self):
        return [m[0] for m in self.mfs]

    def mu(self, x):
        return [float(mf_value(k, p, x)) for _l, k, p in self.mfs]


class FIS:
    def __init__(self, name, inputs, outputs, rules):
        self.name, self.inputs, self.outputs = name, inputs, outputs
        self.rules = rules        # list of (antecedent idx list, consequent idx list, weight, conn)  1-based, 0 = none
        self.grid = [np.linspace(o.range[0], o.range[1], N_POINTS) for o in outputs]
        self.out_mf = [[mf_value(k, p, g) for _l, k, p in o.mfs] for o, g in zip(outputs, self.grid)]

    # ------------------------------------------------------------------ reading
    @staticmethod
    def read(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        sec = {}
        cur = None
        for line in txt.splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r"\[(\w+)\]", line)
            if m:
                cur = m.group(1)
                sec[cur] = []
                continue
            sec.setdefault(cur, []).append(line)

        def kv(lines):
            d = {}
            for ln in lines:
                if "=" in ln:
                    k, val = ln.split("=", 1)
                    d[k.strip()] = val.strip()
            return d

        def var(lines):
            d = kv(lines)
            rng = [float(a) for a in d["Range"].strip("[]").split()]
            mfs = []
            for i in range(1, int(d["NumMFs"]) + 1):
                m = re.match(r"'(.*)':'(\w+)',\[(.*)\]", d[f"MF{i}"])
                mfs.append((m.group(1), m.group(2), [float(a) for a in m.group(3).split()]))
            return Var(d["Name"].strip("'"), rng, mfs)
        system = kv(sec["System"])
        ni, no = int(system["NumInputs"]), int(system["NumOutputs"])
        inputs = [var(sec[f"Input{i}"]) for i in range(1, ni + 1)]
        outputs = [var(sec[f"Output{i}"]) for i in range(1, no + 1)]
        rules = []
        for ln in sec.get("Rules", []):
            m = re.match(r"([\d\s-]+),([\d\s-]+)\(([\d.]+)\)\s*:\s*(\d)", ln)
            if m:
                ante = [int(a) for a in m.group(1).split()]
                cons = [int(a) for a in m.group(2).split()]
                rules.append((ante, cons, float(m.group(3)), int(m.group(4))))
        return FIS(system["Name"].strip("'"), inputs, outputs, rules)

    def copy(self):
        return FIS(self.name, self.inputs, self.outputs, [(list(a), list(c), w, k) for a, c, w, k in self.rules])

    def write(self, path):
        L = ["[System]", f"Name='{self.name}'", "Type='mamdani'", "Version=2.0", f"NumInputs={len(self.inputs)}",
             f"NumOutputs={len(self.outputs)}", f"NumRules={len(self.rules)}", "AndMethod='min'", "OrMethod='max'",
             "ImpMethod='min'", "AggMethod='max'", "DefuzzMethod='centroid'", ""]
        for tag, vs in (("Input", self.inputs), ("Output", self.outputs)):
            for i, v in enumerate(vs, 1):
                L += [f"[{tag}{i}]", f"Name='{v.name}'", f"Range=[{v.range[0]:g} {v.range[1]:g}]", f"NumMFs={len(v.mfs)}"]
                L += [f"MF{j}='{l}':'{k}',[{' '.join(f'{x:.6g}' for x in p)}]" for j, (l, k, p) in enumerate(v.mfs, 1)]
                L.append("")
        L.append("[Rules]")
        for a, c, w, k in self.rules:
            L.append(f"{' '.join(map(str, a))}, {' '.join(map(str, c))} ({w:g}) : {k}")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")

    # ------------------------------------------------------------------ inference
    def evaluate(self, x, detail=False):
        """x: list of crisp inputs (clipped to the ranges, as the toolbox does). Returns outputs (and detail)."""
        x = [min(max(xi, v.range[0]), v.range[1]) for xi, v in zip(x, self.inputs)]
        mu = [v.mu(xi) for v, xi in zip(self.inputs, x)]
        fire = []
        for ante, _cons, w, conn in self.rules:
            vals = []
            for i, a in enumerate(ante):
                if a == 0:
                    continue
                m = mu[i][abs(a) - 1]
                vals.append(1 - m if a < 0 else m)
            f = (min(vals) if conn == 1 else max(vals)) if vals else 0.0
            fire.append(f * w)
        outs, aggs = [], []
        for o, (var, grid, omf) in enumerate(zip(self.outputs, self.grid, self.out_mf)):
            agg = np.zeros_like(grid)
            for (ante, cons, _w, _k), f in zip(self.rules, fire):
                c = cons[o]
                if c == 0 or f <= 0:
                    continue
                m = omf[abs(c) - 1] if c > 0 else 1 - omf[-c - 1]
                agg = np.maximum(agg, np.minimum(f, m))
            s = agg.sum()
            outs.append(float((grid * agg).sum() / s) if s > 1e-12 else 0.5 * (var.range[0] + var.range[1]))
            aggs.append(agg)
        if detail:
            return outs, dict(x=x, mu=mu, fire=fire, agg=aggs)
        return outs

    # ------------------------------------------------------------------ checks
    def audit(self):
        """Duplicate and contradicting rules, and input combinations that no rule covers."""
        seen, dup, contra = {}, [], []
        for n, (a, c, _w, _k) in enumerate(self.rules, 1):
            key = tuple(a)
            if key in seen:
                (dup if self.rules[seen[key] - 1][1] == c else contra).append((seen[key], n))
            else:
                seen[key] = n
        import itertools
        sizes = [len(v.mfs) for v in self.inputs]
        total = math.prod(sizes)
        covered = set(seen)
        missing = [k for k in itertools.product(*[range(1, s + 1) for s in sizes]) if k not in covered]
        return dict(n_rules=len(self.rules), unique=len(seen), duplicates=dup, contradictions=contra,
                    total=total, missing=missing)
