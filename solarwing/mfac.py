"""Model-free adaptive control (Hou), partial-form dynamic linearisation with Ly = 2, Lu = 1 (MR2, eq. 25-29).

    y(k+1) − y(k) = φᵀ(k) ΔH(k),   ΔH(k) = [Δy(k), Δy(k−1), Δu(k)]ᵀ

Estimation (27):
    φ̂(k) = φ̂(k−1) + η ΔH(k−1) [Δy(k) − φ̂ᵀ(k−1) ΔH(k−1)] / (μ + ‖ΔH(k−1)‖²)
Reset (28): φ̂(k) = φ̂(1) when |φ̂₃| ≤ ε or the sign of φ̂₃ changes.
Control (29), Lu = 1:
    Δu(k) = ξ(k) [ρ (y_d(k+1) − y(k)) − ρ φ̂₁ Δy(k) − ρ φ̂₂ Δy(k−1)],   ξ = φ̂₃ / (λ + φ̂₃²)

The correction is added to the ArduPilot PID output: u = u_PID + σ u_MFAC (σ = 0 or 1). Signals are
scaled (y/ys, u/us) so that φ̂ is of order 1 in every loop. The plant input used in ΔH is the total
command (PID + MFAC), since that is what the aircraft receives.
"""


class MFAC:
    def __init__(self, name, ys, us, eta, mu, rho, lam, lim, phi3_0=1.0, eps=1e-3):
        self.name = name
        self.ys, self.us = ys, us
        self.eta, self.mu, self.rho, self.lam = eta, mu, rho, lam
        self.lim = lim / us
        self.phi0 = [0.0, 0.0, phi3_0]
        self.phi = list(self.phi0)
        self.eps = eps
        self.y = [0.0] * 4
        self.u_tot = [0.0, 0.0]       # total input u(k-1), u(k-2) (scaled)
        self.u = 0.0                  # MFAC part (scaled)
        self.started = False
        self.resets = 0

    @property
    def xi(self):
        return self.phi[2] / (self.lam + self.phi[2] ** 2)

    def update(self, y, yd, u_pid):
        """One sample. y, yd in plant units, u_pid in actuator units. Returns u_MFAC in actuator units."""
        y, yd, u_pid = y / self.ys, yd / self.ys, u_pid / self.us
        if not self.started:
            self.y = [y, y, y, y]
            self.u_tot = [u_pid, u_pid]
            self.started = True
        self.y = [y] + self.y[:3]                  # y(k), y(k-1), y(k-2), y(k-3)
        dy_k = self.y[0] - self.y[1]
        dH = [self.y[1] - self.y[2], self.y[2] - self.y[3], self.u_tot[0] - self.u_tot[1]]
        n2 = dH[0] ** 2 + dH[1] ** 2 + dH[2] ** 2
        pred = sum(p * h for p, h in zip(self.phi, dH))
        sgn0 = self.phi[2] > 0
        if n2 > 1e-9:
            g = self.eta * (dy_k - pred) / (self.mu + n2)
            self.phi = [p + g * h for p, h in zip(self.phi, dH)]
        if abs(self.phi[2]) <= self.eps or (self.phi[2] > 0) != sgn0:
            self.phi = list(self.phi0)
            self.resets += 1
        du = self.xi * (self.rho * (yd - y) - self.rho * self.phi[0] * dy_k
                        - self.rho * self.phi[1] * (self.y[1] - self.y[2]))
        self.u = max(-self.lim, min(self.lim, 0.999 * self.u + du))
        self.u_tot = [u_pid + self.u, self.u_tot[0]]
        return self.u * self.us
