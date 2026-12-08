#!/usr/bin/env python3
"""Operating curve of the acceptance rules (from inject.json): share of trials
in which a target with a known true loss is accepted, for the point rule and
the test, one workload, 3 and 10 runs per side. Losses beyond 9.1% (1-1/1.1)
should be refused. Usage: python3 fig_operating.py <out.pdf> [pt]"""
import json, os, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
H = os.path.dirname(os.path.abspath(__file__)); PT = len(sys.argv) > 2 and sys.argv[2] == "pt"
d = json.load(open(f"{H}/inject.json")); d2 = json.load(open(f"{H}/inject2.json"))  # margin point: inject2 scaled copy, same design
L = [0, 3, 6, 8, 10, 12, 15, 20]
INK, MUTED, GRID = "#262626", "#6b6b6b", "#e9e9e9"
plt.rcParams.update({"font.family": "Helvetica Neue", "pdf.fonttype": 42, "font.size": 7.5, "axes.titlesize": 8,
                     "axes.labelsize": 7.5, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
                     "axes.edgecolor": "#9a9a9a", "axes.linewidth": .6, "xtick.color": MUTED, "ytick.color": MUTED,
                     "axes.labelcolor": INK, "text.color": INK, "ytick.major.size": 0, "xtick.major.size": 2.5,
                     "xtick.major.width": .6, "axes.titleweight": "medium", "axes.titlelocation": "left"})
MARGIN = 100 * (1 - 1 / 1.1)
C = {"point": "#E69F00", "test": "#0072B2"}
NAME = {"point": ("median", "mediana"), "test": ("test", "teste")}
fig, axs = plt.subplots(1, 2, figsize=(3.65, 1.33), sharey=True)
for ax, n in zip(axs, (3, 10)):
    ax.axvspan(MARGIN, 21, color="#f1f1f1", zorder=0, lw=0)
    ax.axvline(MARGIN, color="#8a8a8a", lw=.7, ls=(0, (3, 2)), zorder=1)
    ax.axhline(5, color="#8a8a8a", lw=.6, ls=":", zorder=1)
    ax.grid(axis="y", color=GRID, lw=.6, zorder=0)
    for rule, m in (("point", "o"), ("test", "s")):
        LL = [0, 3, 6, 8, MARGIN, 10, 12, 15, 20]
        y = [100 * (d2[f"scaled copy|n={n}|L=9.09"] if l == MARGIN else d[f"one workload|n={n}|L={l}"])[rule] for l in LL]
        ax.plot(LL, y, "-", color=C[rule], marker=m, ms=2.6, lw=1.6, zorder=3, solid_capstyle="round",
                markeredgecolor="white", markeredgewidth=.4)
        if rule == "test":
            ym = y[LL.index(MARGIN)]
            ax.annotate(f"{ym:.0f}%", (MARGIN, ym), xytext=(MARGIN + 1.3, ym + 16), fontsize=6.5, color=C[rule],
                        arrowprops=dict(arrowstyle="-", color=C[rule], lw=.6), zorder=5)
    ax.set_xlim(0, 20.5); ax.set_ylim(-3, 103); ax.set_xticks([0, 5, 10, 15, 20])
    ax.set_title((f"{n} execuções por lado" if PT else f"{n} runs per side"), pad=4)
    ax.set_xlabel("perda real do destino (%)" if PT else "true loss of the target (%)")
    ax.text(MARGIN + .7, 99, "deveria recusar" if PT else "should refuse", fontsize=6.3, color=MUTED, va="top")
    ax.text(20.3, 7, "5% nominal" if PT else "nominal 5%", fontsize=6.3, color=MUTED, ha="right", va="bottom")
axs[0].set_ylabel("aceito (%)" if PT else "accepted (%)")
axs[0].text(10.4, 52, NAME["point"][1 if PT else 0], color="#b07800", fontsize=7, fontweight="medium", va="center")
axs[0].text(5.6, 50, NAME["test"][1 if PT else 0], color=C["test"], fontsize=7, fontweight="medium", va="center", ha="right")
fig.tight_layout(pad=.3, w_pad=.8); fig.savefig(sys.argv[1]); print("wrote", sys.argv[1])
