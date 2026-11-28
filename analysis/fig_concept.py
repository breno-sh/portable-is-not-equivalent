#!/usr/bin/env python3
"""Figure 1 of the AINA paper: one declaration, its admissible sets, and the
three quantities (envelope, move, floor).

Two finishes from the same layout:
  flat   -- clean rounded cards, Helvetica Neue, one colour per silicon vendor
  sketch -- Excalidraw-like: doubled wobbly strokes, hachure fill, handwriting
Usage: python3 fig_concept.py flat|sketch <out.pdf>
Types and vendors are those of the campaign (envelope.py, silicon_vendor).
"""
import math
import random
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Polygon  # noqa: E402

STYLE = sys.argv[1] if len(sys.argv) > 1 else "flat"
OUT = sys.argv[2] if len(sys.argv) > 2 else f"fig_concept_{STYLE}.pdf"
SK = STYLE == "sketch"
PT = len(sys.argv) > 3 and sys.argv[3] == "pt"
ANNOT = len(sys.argv) > 4 and sys.argv[4] == "annot"
TX = ({"decl": "declaração:  2 vCPU,  8 GB", "burst": "burstable",
       "move": "migração D2s_v5 → n2: o destino entrega 58% da origem (CPU)",
       "floor1": "heterogeneidade: um tipo (D2s_v5), um preço, dois Xeons",
       "floor2": "sorteados 25 e 5 vezes no pool: 10\u201322% de diferença",
       "env1": "variação:", "env2": "entre\ntipos\nequivalentes"}
      if PT else
      {"decl": "declaration:  2 vCPU,  8 GB", "burst": "burstable",
       "move": "move D2s_v5 → n2: target delivers 58% of the source (CPU)",
       "floor1": "heterogeneity: one type (D2s_v5), one price, two Xeons in its pool",
       "floor2": "drawn 25 and 5 times: 10\u201322% apart",
       "env1": "variation:", "env2": "among\nequivalent\ntypes"})

if ANNOT:
    TX.update({"decl": r"declaração $d$:   $\sigma(d)$ = 2 vCPU, 8 GB",
               "move": r"migração $i \to j$ (D2s_v5 $\to$ n2):" + "\n" + r"$\phi_{i\to j,b}$ = 0,58 na CPU",
               "floor1": r"heterogeneidade $H_{t,b}$: um tipo $t$ (D2s_v5), dois Xeons",
               "floor2": "um preço, sorteados 25 e 5 vezes: 10\u201322%",
               "env1": "variação", "env2": r"$V_{\mathrm{GCP},b}(d)$" + "\nentre tipos\nequivalentes"}
              if PT else
              {"decl": r"declaration $d$:   $\sigma(d)$ = 2 vCPU, 8 GB",
               "move": r"move $i \to j$ (D2s_v5 $\to$ n2):" + "\n" + r"$\phi_{i\to j,b}$ = 0.58 on CPU",
               "floor1": r"heterogeneity $H_{t,b}$: one type $t$ (D2s_v5), two Xeons",
               "floor2": "one price, drawn 25 and 5 times: 10\u201322% apart",
               "env1": "variation", "env2": r"$V_{\mathrm{GCP},b}(d)$" + "\namong\nequivalent types"})
FONT = ["Chalkboard SE"] if SK else ["Helvetica Neue", "Arial Unicode MS"]
VENDOR = {"Intel": "#0072B2", "AMD": "#D55E00", "Graviton3": "#CC79A7",
          "Ampere": "#009E73"}
INK, MUTED = "#1F2328", "#8A9199"
rng = random.Random(7)

plt.rcParams.update({"font.family": FONT, "pdf.fonttype": 42})
fig = plt.figure(figsize=(4.8, 1.5))
ax = fig.add_axes([0, 0, 1, 1])
ax.set_xlim(0, 100)
ax.set_ylim(0, 41.7)
ax.axis("off")


# ---------------------------------------------------------------- primitives
def wobble(pts, amp):
    """Hand-drawn look: smooth random offset along a polyline."""
    out, off = [], 0.0
    for x, y in pts:
        off = 0.7 * off + rng.uniform(-amp, amp)
        out.append((x + off * 0.6, y + off))
    return out


def rect_outline(x, y, w, h, r, step=0.6):
    pts = []
    corners = [(x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
               (x + r, y + h - r, 90), (x + r, y + r, 180)]
    for cx, cy, a0 in corners:
        for k in range(7):
            a = math.radians(a0 + 15 * k)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    pts.append(pts[0])
    dense = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
        dense += [(x0 + (x1 - x0) * t / n, y0 + (y1 - y0) * t / n) for t in range(n)]
    return dense + [pts[-1]]


def card(x, y, w, h, fill, edge, lw=0.8, dashed=False, r=1.4):
    if not SK:
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                                    fc=fill, ec=edge, lw=lw, ls="--" if dashed else "-",
                                    zorder=1))
        return
    # hachure fill, clipped to the card
    clip = FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                          fc="none", ec="none")
    ax.add_patch(clip)
    if fill != "none":
        for k in range(-int(h), int(w) + int(h), 2):
            x0, y0 = x + k, y
            line = ax.plot([x0, x0 + h], [y0, y0 + h], color=edge, lw=0.35,
                           alpha=0.28, zorder=1)[0]
            line.set_clip_path(clip)
    for amp in (0.13, 0.18):
        pts = wobble(rect_outline(x, y, w, h, r), amp)
        xs, ys = zip(*pts)
        ax.plot(xs, ys, color=edge, lw=lw * 0.85, ls=(0, (3, 2)) if dashed else "-",
                solid_capstyle="round", zorder=2)


def arrow(x0, y0, x1, y1, color=INK, lw=0.8, head=1.3):
    passes = (0.10, 0.14) if SK else (0,)
    for amp in passes:
        n = max(2, int(math.hypot(x1 - x0, y1 - y0) / 0.6))
        pts = [(x0 + (x1 - x0) * t / n, y0 + (y1 - y0) * t / n) for t in range(n + 1)]
        if SK:
            pts = wobble(pts, amp)
        xs, ys = zip(*pts)
        ax.plot(xs, ys, color=color, lw=lw, solid_capstyle="round", zorder=4)
    a = math.atan2(y1 - y0, x1 - x0)
    tri = [(x1, y1),
           (x1 - head * math.cos(a - 0.45), y1 - head * math.sin(a - 0.45)),
           (x1 - head * math.cos(a + 0.45), y1 - head * math.sin(a + 0.45))]
    ax.add_patch(Polygon(tri, closed=True, fc=color, ec=color, lw=0.5, zorder=4))


def text(x, y, s, size=6.6, color=INK, weight="normal", ha="left", va="center"):
    ax.text(x, y, s, fontsize=size + (0.4 if SK else 0), color=color,
            fontweight=weight, ha=ha, va=va, zorder=5)


def chip(x, y, vendor, faded):
    c = VENDOR[vendor]
    w = 2.2 + 1.15 * len(vendor)
    if SK:
        card(x, y - 1.35, w, 2.7, c, c, lw=0.6, r=1.2)
        text(x + w / 2, y, vendor, size=5.6, color=c if not faded else MUTED,
             ha="center")
    else:
        ax.add_patch(FancyBboxPatch((x, y - 1.35), w, 2.7,
                                    boxstyle="round,pad=0,rounding_size=1.3",
                                    fc=c, ec="none", alpha=0.25 if faded else 1.0,
                                    zorder=3))
        text(x + w / 2, y, vendor, size=5.4, color="white", ha="center",
             weight="bold")


# ---------------------------------------------------------------- content
CARD_FILL, CARD_EDGE = ("#F4F6F8", "#B8C1CC") if not SK else ("#E8EEF5", "#4A5560")
clouds = [
    ("AWS", 0.5, [("m6i", "Intel", 0), ("m6a", "AMD", 0), ("m7g", "Graviton3", 1)]),
    ("Azure", 30.2, [("D2s_v5", "Intel", 0), ("D2as_v5", "AMD", 0),
                     ("D2ps_v5", "Ampere", 1)]),
    ("GCP", 59.9, [("n2", "Intel", 0), ("n2d", "AMD", 0), ("t2a", "Ampere", 1)]),
]
W, Y0, H = 23.2, 12.0, 18.5
rowy = [24.4, 20.4, 16.4]

# declaration
DX, DY, DW, DH = 29.0, 34.6, 42.0, 6.2
card(DX, DY, DW, DH, "#EEF1FF" if not SK else "#DDE3FF", "#5B67D8", lw=0.9)
text(50, DY + DH / 2, TX["decl"], size=7.2, weight="bold",
     ha="center")

anchor = {}
for name, x, types in clouds:
    card(x, Y0, W, H, CARD_FILL, CARD_EDGE)
    text(x + 1.6, Y0 + H - 2.3, name, size=7.2, weight="bold")
    if ANNOT:
        ax.text(x + W - 1.2, Y0 + H - 2.3, r"$A_{\mathrm{%s}}(d)$" % name, fontsize=6.6,
                color="#B3261E", ha="right", va="center", zorder=5)
    arrow(50, DY, x + W / 2, Y0 + H + 0.3, color="#6B7280", lw=0.7, head=1.1)
    for (tname, vendor, faded), y in zip(types, rowy):
        col = MUTED if faded else INK
        lab = tname
        if ANNOT and tname == "D2s_v5":
            lab = "D2s_v5  ($i$)"
        if ANNOT and tname == "n2":
            lab = "n2  ($j$)"
        text(x + 1.6, y, lab, size=6.2, color=col,
             weight="bold" if tname in ("D2s_v5", "n2") else "normal")
        chip(x + W - 1.2 - (2.2 + 1.15 * len(vendor)), y, vendor, faded)
        anchor[(name, tname)] = (x, y)

# move: Azure D2s_v5 -> GCP n2
ax_, ay = anchor[("Azure", "D2s_v5")]
gx, gy = anchor[("GCP", "n2")]
arrow(ax_ + W - 0.2, ay, gx + 0.4, gy, color=INK, lw=1.1, head=1.4)
mx = (ax_ + W + gx) / 2
ax.plot([mx, mx], [ay - 0.4, 5.6], color="#6B7280", lw=0.5, ls=":", zorder=3)
text(mx + 0.8, 3.1, TX["move"].replace(": ", ":\n", 1), size=6.0)

# floor: inside one Azure type
card(0.5, 0.8, 54.0, 6.4, "none", "#6B7280", lw=0.7, dashed=True, r=1.2)
text(1.8, 5.2, TX["floor1"], size=6.0)
text(1.8, 2.6, TX["floor2"], size=6.0, color="#3F4650")
ax.plot([ax_ + 6, ax_ + 6], [Y0 - 0.2, 7.3], color="#6B7280", lw=0.5, ls=":",
        zorder=3)

# envelope: inside one set
bx = 59.9 + W + 1.0
for amp in ((0.08, 0.12) if SK else (0,)):
    pts = [(bx, Y0 + 0.5), (bx + 1.0, Y0 + 1.5), (bx + 1.0, Y0 + H / 2 - 1),
           (bx + 2.0, Y0 + H / 2), (bx + 1.0, Y0 + H / 2 + 1),
           (bx + 1.0, Y0 + H - 1.5), (bx, Y0 + H - 0.5)]
    if SK:
        pts = wobble(pts, amp)
    xs, ys = zip(*pts)
    ax.plot(xs, ys, color=INK, lw=0.8, zorder=4)
text(bx + 2.6, Y0 + H / 2 + 1.6, TX["env1"], size=6.2, weight="bold")
text(bx + 2.6, Y0 + H / 2 - 1.4, TX["env2"], size=6.0, va="top")

fig.savefig(OUT)
print("wrote", OUT)
