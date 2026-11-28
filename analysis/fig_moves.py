#!/usr/bin/env python3
"""Figure 2 of the AINA paper: what a declaration-preserving move delivers.

Reads envelope_strat.json (written by envelope.py). One horizontal stacked bar
per workload: of the 16 directed L2 moves, how many deliver more than 10% less
than the source, within +/-10%, or more than 10% more. The number at the right
is the throughput the worst move delivers, as a percentage of the source.
Okabe-Ito colours (safe for colour-blind readers). Usage:
python3 fig_moves.py <out.pdf>
"""
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = [("cpu_hpc", "CPU (sieve)"), ("memory_bandwidth", "Memory bandwidth"),
         ("video_compression_h265", "H.265 encode"),
         ("apache_benchmark", "HTTP serving"),
         ("onnx_inference", "INT8 classification"), ("llm_inference", "LLM decode")]
SLOWER, EQUIV, FASTER = "#D55E00", "#CFE8D4", "#0072B2"
PT = len(sys.argv) > 2 and sys.argv[2] == "pt"
if PT:
    ORDER = [("cpu_hpc", "CPU (crivo)"), ("memory_bandwidth", "Banda de memória"),
             ("video_compression_h265", "Codificação H.265"),
             ("apache_benchmark", "Servidor HTTP"),
             ("onnx_inference", "Classificação INT8"),
             ("llm_inference", "Decodificação LLM")]
L = ({"worst": "pior", "x": "número das 16 migrações (dirigidas)",
      "leg": [">10% mais lenta", "dentro de ±10% (equivalente)", ">10% mais rápida"]}
     if PT else
     {"worst": "worst", "x": "number of the 16 directed moves",
      "leg": [">10% slower", "within ±10% (equivalent)", ">10% faster"]})

per = json.load(open(os.path.join(HERE, "..", "results", "envelope_strat.json")))[
    "delivered_vs_source_L2"]["per_benchmark"]

plt.rcParams.update({"font.family": ["Helvetica Neue", "Arial Unicode MS"],
                     "font.size": 7.5, "pdf.fonttype": 42})
fig, ax = plt.subplots(figsize=(4.8, 1.5))

rows = list(reversed(ORDER))
for y, (key, label) in enumerate(rows):
    phi = [m["phi"] for m in per[key]["moves"]]
    n = len(phi)
    lo = sum(p < 1 / 1.1 for p in phi)
    hi = sum(p > 1.1 for p in phi)
    mid = n - lo - hi
    left = 0
    for count, colour, txt in ((lo, SLOWER, "white"), (mid, EQUIV, "#1F4D2B"),
                               (hi, FASTER, "white")):
        if count:
            ax.barh(y, count, left=left, height=0.66, color=colour,
                    edgecolor="white", lw=0.8)
            ax.text(left + count / 2, y, str(count), ha="center", va="center",
                    color=txt, fontsize=7, fontweight="bold")
        left += count
    ax.text(n + 0.4, y, f"{100 * min(phi):.0f}%", ha="left", va="center",
            fontsize=7.5)

ax.text(n + 0.4, len(rows) - 0.4, L["worst"], ha="left", va="bottom",
        fontsize=6.5, color="#444444")
ax.set_xlim(0, 16)
ax.set_xticks([0, 4, 8, 12, 16])
ax.set_xlabel(L["x"])
ax.set_yticks(range(len(rows)))
ax.set_yticklabels([lab for _, lab in rows])
ax.set_ylim(-0.55, len(rows) - 0.45)
ax.tick_params(axis="y", length=0)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#888888")

handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (SLOWER, EQUIV, FASTER)]
ax.legend(handles, L["leg"],
          loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3, frameon=False,
          fontsize=6.8, handlelength=1.1, columnspacing=1.2, borderaxespad=0.2)

fig.subplots_adjust(left=0.22, right=0.9, top=0.84, bottom=0.27)
out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "results", "fig_moves.pdf")
fig.savefig(out_path)
print("wrote", out_path)
