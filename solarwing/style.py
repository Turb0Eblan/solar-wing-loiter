"""Colours and fonts shared by the drawing, the charts and the HTML animation.

Black ink on paper, like a technical drawing. Two accents only: ochre for solar energy and brick red for
the adaptive (MFAC) part. Everything else is ink and greys.
"""
import matplotlib

PAPER = "#fbfaf7"
INK = "#141414"
INK2 = "#666359"
RULE = "#d8d4ca"
FAINT = "#ece9e1"
SUN = "#b7791f"
ADAPT = "#b0372b"
GHOST = "#9c988d"
GOOD = "#2f6b3a"
BAD = "#b0372b"

SANS = "Helvetica"
MONO = "Menlo"
SERIF = "Times New Roman"


def mix(c1, c2, t):
    """Blend two #rrggbb colours, t = 0 -> c1, t = 1 -> c2."""
    t = max(0.0, min(1.0, t))
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


matplotlib.rcParams.update({
    "font.size": 9, "axes.grid": True, "grid.color": "#e6e3da", "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "figure.dpi": 100,
    "figure.facecolor": PAPER, "axes.facecolor": PAPER, "savefig.facecolor": PAPER,
    "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
    "font.family": "sans-serif", "font.sans-serif": ["Helvetica", "Arial", "DejaVu Sans"],
    "axes.prop_cycle": matplotlib.cycler(color=[INK, SUN, ADAPT, GHOST, "#3b5b7a", GOOD]),
    "legend.frameon": False,
})
