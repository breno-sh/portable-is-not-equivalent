#!/usr/bin/env python3
"""Central figure: every migration a size declaration admits (source type ->
candidate type on another provider, same vCPU, memory >= source, same ISA).
x = change in list price, y = change in US$ per unit of work, one point per
migration, coloured by the cost-ceiling verdict of the test (all runs, 90%
bootstrap interval): accepted = cost per work shown not to rise by more than
10%; rejected = shown to rise by more; inconclusive otherwise. The quadrant
'cheaper by list price, dearer per unit of work' is shaded.
Usage: python3 fig_scatter.py <out.pdf> [pt]"""
import json, random, statistics, sys, os
from collections import defaultdict
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
PT = len(sys.argv) > 2 and sys.argv[2] == "pt"
SEED, B, M = 20271210, 4000, 1.1
WL = [("cpu_hpc", "CPU (primes)", "CPU (primos)"), ("apache_benchmark", "HTTP serving", "Servidor HTTP")]
ALL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
runs = [json.loads(l) for l in open(f"{ROOT}/data/runs.jsonl") if l.strip()]
cfg = json.load(open(f"{ROOT}/data/experiment_config.json"))
spec = {(p, n): m for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
sc = defaultdict(lambda: defaultdict(list))
for r in runs:
    k = (r["provider"], r["instance_type"])
    if k in spec:
        for b in ALL:
            if r["scores"].get(b) is not None: sc[k][b].append(r["scores"][b])
rng = random.Random(SEED)
def ci(t, s, b):
    a, c = sc[t][b], sc[s][b]
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return statistics.median(a) / statistics.median(c), rs[int(.05 * B)], rs[int(.95 * B) - 1]
pts = {b: [] for b, _, _ in WL}; summary = {}
for s in spec:
    for t in spec:
        if t[0] == s[0] or spec[t]["vcpus"] != spec[s]["vcpus"] or spec[t]["ram_gb"] < spec[s]["ram_gb"] or spec[t]["arch"] != spec[s]["arch"]:
            continue
        pr = spec[t]["price_hr"] / spec[s]["price_hr"]
        for b, _, _ in WL:
            phi, lo, hi = ci(t, s, b)
            v = "accepted" if lo >= pr / M else "rejected" if hi < pr / M else "inconclusive"
            pts[b].append((100 * (pr - 1), 100 * (pr / phi - 1), v, s[1], t[1]))
for b in pts:
    P = pts[b]
    summary[b] = {"n": len(P), "verdicts": {v: sum(1 for p in P if p[2] == v) for v in ("accepted", "rejected", "inconclusive")},
                  "cheaper_list_dearer_work": sum(1 for p in P if p[0] <= 0 and p[1] > 0),
                  "cheaper_list_dearer_work_10": sum(1 for p in P if p[0] <= 0 and p[1] > 10),
                  "cheaper_list": sum(1 for p in P if p[0] <= 0),
                  "cost_range": [min(p[1] for p in P), max(p[1] for p in P)]}
json.dump({"summary": summary, "points": pts}, open(f"{HERE}/scatter.json", "w"), indent=1)
print(json.dumps(summary, indent=1))
col = {"accepted": "#009E73", "rejected": "#D55E00", "inconclusive": "#4d4d4d"}
mk = {"accepted": "o", "rejected": "^", "inconclusive": "D"}
lab = {"accepted": ("accepted", "aceito"), "rejected": ("rejected", "rejeitado"), "inconclusive": ("inconclusive", "inconclusivo")}
INK, MUTED, GRID = "#262626", "#6b6b6b", "#e9e9e9"
plt.rcParams.update({"font.family": "Helvetica Neue", "pdf.fonttype": 42, "font.size": 7.5, "axes.titlesize": 8,
                     "axes.labelsize": 7.5, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
                     "axes.edgecolor": "#9a9a9a", "axes.linewidth": .6, "xtick.color": MUTED, "ytick.color": MUTED,
                     "axes.labelcolor": INK, "text.color": INK, "ytick.major.size": 0, "xtick.major.size": 2.5,
                     "xtick.major.width": .6, "axes.titleweight": "medium", "axes.titlelocation": "left"})
fig, axs = plt.subplots(1, 2, figsize=(3.46, 1.69), sharey=True)
allx = [p[0] for q in pts.values() for p in q]; ally = [p[1] for q in pts.values() for p in q]
xl = (min(allx) - 4, max(allx) + 4); yl = (min(ally) - 10, max(ally) + 30)
for ax, (b, en, pt) in zip(axs, WL):
    ax.set_xlim(*xl); ax.set_ylim(*yl)
    ax.fill_between([xl[0], 0], 0, yl[1], color="#D55E00", alpha=.07, zorder=0, lw=0)
    ax.grid(axis="y", color=GRID, lw=.6, zorder=0)
    ax.axhline(0, color="#9a9a9a", lw=.6, zorder=1); ax.axvline(0, color="#9a9a9a", lw=.6, zorder=1)
    ax.axhline(10, color="#555555", lw=.7, ls=(0, (3, 2)), zorder=1)
    for v in ("accepted", "inconclusive", "rejected"):
        X = [p[0] for p in pts[b] if p[2] == v]; Y = [p[1] for p in pts[b] if p[2] == v]
        if v == "inconclusive":
            ax.scatter(X, Y, s=16, facecolors="white", edgecolors=col[v], marker=mk[v], linewidths=.9,
                       label=lab[v][1 if PT else 0], zorder=4)
        else:
            ax.scatter(X, Y, s=15, c=col[v], marker=mk[v], label=lab[v][1 if PT else 0], zorder=3,
                       alpha=.9, edgecolors="white", linewidths=.35)
    ax.set_title(pt if PT else en, pad=4)
    ax.set_xlabel("variação do preço de tabela (%)" if PT else "change in list price (%)")
axs[0].set_ylabel("variação do US\\$ por trabalho (%)" if PT else "change in US\\$ per\nunit of work (%)")
axs[0].text(xl[0] + 1, yl[1] - 5, "preço de tabela menor,\ncusto por trabalho maior" if PT else "lower list price,\nhigher cost per unit of work",
            fontsize=6.3, va="top", color="#9c4100", zorder=4, linespacing=1.15,
            bbox=dict(fc="white", ec="none", alpha=.85, pad=.25))
axs[1].legend(loc="upper right", frameon=False, handletextpad=.15, borderaxespad=.1, labelspacing=.3)
axs[1].text(axs[1].get_xlim()[1] - 1, 14, "10%", fontsize=6.3, ha="right", va="bottom", color="#555555")
fig.tight_layout(pad=.3, w_pad=.8)
fig.savefig(sys.argv[1]); print("wrote", sys.argv[1])
