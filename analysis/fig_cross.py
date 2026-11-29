#!/usr/bin/env python3
"""Heatmaps of the change in US$ per unit of work, target vs source, for every
pair of machines on different providers (and the two D2s_v5 processors).
Cells a size declaration admits (same vCPU, memory >= source, same ISA) carry
the number; others are faded. Usage: python3 fig_cross.py <out.png|pdf>"""
import json, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import TwoSlopeNorm
d = json.load(open(__file__.replace("fig_cross.py", "cross.json")))
M = [m["name"] for m in d["machines"]]
short = {n: n.replace("Standard_", "").replace("-standard-2", "-std").replace("-highcpu-2", "-hc").replace(".large", "") for n in M}
prov = {m["name"]: m["provider"] for m in d["machines"]}
WL = [("cpu_hpc", "CPU"), ("memory_bandwidth", "Memory"), ("video_compression_h265", "H.265"),
      ("apache_benchmark", "HTTP"), ("onnx_inference", "INT8"), ("llm_inference", "LLM")]
pairs = {(p["source"], p["target"]): p for p in d["pairs"]}
fig, axs = plt.subplots(2, 3, figsize=(19, 13))
norm = TwoSlopeNorm(vmin=-70, vcenter=0, vmax=150)
for ax, (b, lab) in zip(axs.flat, WL):
    n = len(M); Z = [[float("nan")] * n for _ in range(n)]
    for i, s in enumerate(M):
        for j, t in enumerate(M):
            p = pairs.get((s, t))
            if p: Z[i][j] = 100 * (p["cost_ratio"][b] - 1)
    im = ax.imshow(Z, cmap="RdYlGn_r", norm=norm, alpha=1)
    for i, s in enumerate(M):
        for j, t in enumerate(M):
            p = pairs.get((s, t))
            if not p: continue
            if p["admissible"] or p["same_type"]:
                ax.text(j, i, f"{Z[i][j]:+.0f}", ha="center", va="center", fontsize=6.5,
                        fontweight="bold")
                ax.add_patch(plt.Rectangle((j - .5, i - .5), 1, 1, fill=False, lw=1.1, ec="black"))
            else:
                ax.add_patch(plt.Rectangle((j - .5, i - .5), 1, 1, fc="white", alpha=.65, lw=0))
    ax.set_xticks(range(n)); ax.set_yticks(range(n))
    ax.set_xticklabels([short[x] for x in M], rotation=70, fontsize=7)
    ax.set_yticklabels([short[x] for x in M], fontsize=7)
    for k in range(1, n):
        if prov[M[k]] != prov[M[k - 1]]:
            ax.axhline(k - .5, color="k", lw=1.5); ax.axvline(k - .5, color="k", lw=1.5)
    ax.set_title(f"{lab}: % change in US$ per {d['units'][b]} (row = source, column = target)", fontsize=9)
cb = fig.colorbar(im, ax=axs, shrink=.6); cb.set_label("% change in cost per unit of work (green = cheaper)")
fig.savefig(sys.argv[1], dpi=110, bbox_inches="tight")
print("wrote", sys.argv[1])
