"""Sun position, clear-sky light and the light on each panel of a banking wing.

Frames: NED (x north, y east, z down) as in ArduPilot. Body: x forward, y right wing, z down.
"""
import math

import numpy as np

S0 = 1361.0  # solar constant, W/m²


def sun_position(day, hour_local, lat, lon, utc_offset):
    """Elevation and azimuth (rad, azimuth from north, clockwise). NOAA short formulas."""
    g = 2 * math.pi / 365 * (day - 1 + (hour_local - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    dec = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
           + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    tst = hour_local * 60 + eqt + 4 * lon - 60 * utc_offset
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)
    cz = max(-1.0, min(1.0, cz))
    zen = math.acos(cz)
    el = math.pi / 2 - zen
    sa = -math.sin(ha) * math.cos(dec) / max(math.sin(zen), 1e-9)
    ca = (math.sin(dec) - math.sin(la) * cz) / max(math.cos(la) * math.sin(zen), 1e-9)
    az = math.atan2(sa, ca) % (2 * math.pi)
    return el, az


def clear_sky(el, alt_m):
    """Direct normal and diffuse horizontal light (W/m²), Meinel model with the altitude term."""
    if el <= 0.0:
        return 0.0, 0.0
    zen = math.degrees(math.pi / 2 - el)
    am = 1.0 / (math.cos(math.radians(zen)) + 0.50572 * (96.07995 - zen) ** -1.6364)
    h = alt_m / 1000.0
    dni = S0 * ((1 - 0.14 * h) * 0.7 ** (am ** 0.678) + 0.14 * h)
    dhi = 0.1 * dni * math.sin(el) + 15.0 * math.sin(el)
    return dni, dhi


def sun_vector_ned(el, az):
    return np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), -math.sin(el)])


def rot_body_to_ned(phi, theta, psi):
    cf, sf, ct, st, cp, sp = (math.cos(phi), math.sin(phi), math.cos(theta), math.sin(theta),
                              math.cos(psi), math.sin(psi))
    return np.array([
        [ct * cp, sf * st * cp - cf * sp, cf * st * cp + sf * sp],
        [ct * sp, sf * st * sp + cf * cp, cf * st * sp - sf * cp],
        [-st, sf * ct, cf * ct]])


def panel_layout(n):
    """Lateral position y (m, + right wing) and chord-wise x of each panel or panel group."""
    if n == 4:
        return [(-0.04, -0.23), (-0.02, -0.14), (-0.02, 0.14), (-0.04, 0.23)]
    if n == 2:
        return [(-0.03, -0.20), (-0.03, 0.20)]
    step = 0.6 / max(n, 1)
    return [(-0.03, -0.3 + step * (i + 0.5)) for i in range(n)]


POD_HALF_W = 0.062  # pod half width (m), from the .stl
PANEL_W = 0.07


def panel_light(dni, dhi, el, az, phi, theta, psi, n_panels, pod_h, cloud=0.0, layout=None):
    """Light on each panel (W/m²), its incidence cosine and the shaded share of each panel.

    cloud: share of direct light blocked (0..1). The shadow is the pod's (height pod_h) cast across the
    wing: a panel on the side away from the sun is shaded when the sun is low over the wing plane.
    layout: (x, y, width) of each panel in metres; without it the panels are spread evenly.
    """
    if dni <= 0.0:
        return [0.0] * n_panels, 0.0, [0.0] * n_panels
    s = sun_vector_ned(el, az)
    R = rot_body_to_ned(phi, theta, psi)
    sb = R.T @ s                      # sun in body axes
    up_b = np.array([0.0, 0.0, -1.0])
    cosi = float(up_b @ sb)           # = sin(sun elevation above the wing plane)
    tilt = math.acos(max(-1.0, min(1.0, float((R @ up_b) @ np.array([0, 0, -1.0])))))
    diffuse = dhi * (1 + math.cos(tilt)) / 2 + 0.2 * (dhi + dni * math.sin(el)) * (1 - math.cos(tilt)) / 2
    direct = dni * max(cosi, 0.0) * (1.0 - cloud)
    out, shade = [], []
    for (_x, y, w) in layout or [(x, y, PANEL_W) for x, y in panel_layout(n_panels)]:
        f = 0.0
        if 0.0 < cosi < 0.95 and sb[1] * y < 0:     # sun on the other side of the pod
            tan_el = cosi / max(math.sqrt(max(1 - cosi * cosi, 1e-9)), 1e-6)
            reach = pod_h / max(tan_el, 1e-3) * abs(sb[1]) / max(math.hypot(sb[0], sb[1]), 1e-6)
            near = abs(y) - POD_HALF_W - w / 2
            f = max(0.0, min(1.0, (reach - near) / w))
        # cells in one panel are in series: a shadow over a third of the cells takes the direct
        # current of the whole panel down to the shaded cells' level
        out.append(diffuse + direct * (1.0 - min(1.0, 3.0 * f)))
        shade.append(f)
    return out, cosi, shade
