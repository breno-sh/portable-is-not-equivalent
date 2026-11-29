#!/usr/bin/env python3
"""Operating curve of the acceptance rules (from inject.json): share of trials
in which a target with a known true loss is accepted, for the point rule and
the test, one workload, 3 and 10 runs per side. Losses beyond 9.1% (1-1/1.1)
should be refused. Usage: python3 fig_operating.py <out.pdf> [pt]"""
import json, os, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
H = os.path.dirname(os.path.abspath(__file__)); PT = len(sys.argv) > 2 and sys.argv[2] == "pt"
d = json.load(open(f"{H}/inject.json"))
L = [0, 3, 6, 8, 10, 12, 15, 20]
fig, ax = plt.subplots(figsize=(4.8, 1.75))
ax.axvspan(100 * (1 - 1 / 1.1), 21, color="#fbe3ee", zorder=0)
for n, ls in ((3, "-"), (10, "--")):
    for rule, c in (("point", "#b35806"), ("test", "#2d004b")):
        y = [100 * d[f"one workload|n={n}|L={l}"][rule] for l in L]
        name = {"point": ("point estimate", "estimativa pontual"), "test": ("test", "teste")}[rule][1 if PT else 0]
        ax.plot(L, y, ls, color=c, marker="o", ms=2.5, lw=1, label=f"{name}, n={n}")
ax.set_xlim(0, 20.5); ax.set_ylim(-3, 103)
ax.set_xlabel("perda real do destino (%)" if PT else "true loss of the target (%)", fontsize=6.5)
ax.set_ylabel("aceito (%)" if PT else "accepted (%)", fontsize=6.5)
ax.tick_params(labelsize=6)
ax.text(10.2, 90, "deveria recusar" if PT else "should refuse", fontsize=6, color="#8e0152")
ax.legend(fontsize=5.5, frameon=False, loc="lower left")
fig.tight_layout(pad=.3); fig.savefig(sys.argv[1]); print("wrote", sys.argv[1])
