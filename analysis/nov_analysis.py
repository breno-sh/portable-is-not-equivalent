#!/usr/bin/env python3
"""November 2026 analyses (AWS us-east-1, same AMI as July).
 (1) Temporal: each July AWS type, November runs vs July us-east-1 runs, ratio
     of medians with 90% CI per workload; does the type still pass a 10%
     non-inferiority test against its own July self, and a 5%/10% two-sided
     equivalence? Did the processor change?
 (2) July decisions regraded: for the 9 migrations into AWS (Azure/GCP
     sources), the size pick and the test pick chosen on July data, graded on
     November target runs against the July source runs (all six workloads).
 (3) Catalogue: the same 9 migrations with the newer AWS types added as
     candidates (November runs); how many 'no target' become 'target', and at
     what list price and cost per work. Different months: reported apart.
 (4) HTTP with the client off the machine (exp_nov/http_ext.jsonl).
Usage: python3 nov_analysis.py"""
import json, random, statistics, os
from collections import defaultdict
H = os.path.dirname(os.path.abspath(__file__)); R = os.path.dirname(H)
SEED, B, M = 20271210, 4000, 1.1
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
SH = dict(zip(WL, ["CPU", "Mem", "H.265", "HTTP", "INT8", "LLM"]))
jul = [json.loads(l) for l in open(f"{R}/data/runs.jsonl") if l.strip()]
nov = [json.loads(l) for l in open(f"{R}/data/runs_nov.jsonl") if l.strip()]
cfg = json.load(open(f"{R}/data/experiment_config.json"))
ncfg = json.load(open(f"{R}/exp_nov/experiment_config.json"))["aws"]["instances"]
spec = {(p, n): m for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
newspec = {("aws", n): m for n, m in ncfg.items() if ("aws", n) not in spec}
rng = random.Random(SEED)
def S(rs):
    d = defaultdict(lambda: defaultdict(list)); cpu = defaultdict(set)
    for r in rs:
        k = (r["provider"], r["instance_type"]); cpu[k].add(r["cpu_model"])
        for b in WL:
            if r["scores"].get(b) is not None: d[k][b].append(r["scores"][b])
    return d, cpu
J, Jcpu = S([r for r in jul if (r["provider"], r["instance_type"]) in spec])
Jus, _ = S([r for r in jul if r["region"] == "aws_us_east_1"])
N, Ncpu = S(nov)
def ci(a, c):
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return statistics.median(a) / statistics.median(c), rs[int(.05 * B)], rs[int(.95 * B) - 1]
out = {}
# (1)
t1 = {}
print("(1) November vs July (us-east-1), ratio of medians [90% CI]")
for k in sorted(k for k in spec if k[0] == "aws"):
    if not N[k]: continue
    row = {}
    for b in WL:
        if N[k][b] and Jus[k][b]:
            r, lo, hi = ci(N[k][b], Jus[k][b]); row[SH[b]] = [round(r, 3), round(lo, 3), round(hi, 3)]
    noninf = all(v[1] >= 1 / M for v in row.values())
    eq10 = all(v[1] >= 1 / M and v[2] <= M for v in row.values())
    eq5 = all(v[1] >= 1 / 1.05 and v[2] <= 1.05 for v in row.values())
    t1[k[1]] = {"ratios": row, "noninf10": noninf, "equiv10": eq10, "equiv5": eq5, "n_nov": len(N[k]["cpu_hpc"]),
                "cpu_jul": sorted(Jcpu[k]), "cpu_nov": sorted(Ncpu[k])}
    print(f"  {k[1]:11s} n={len(N[k]['cpu_hpc']):2d} noninf10={noninf} eq10={eq10} eq5={eq5} cpu_same={sorted(Jcpu[k])==sorted(Ncpu[k])}  " +
          " ".join(f"{b}:{v[0]:.3f}" for b, v in row.items()))
out["temporal"] = t1
# (2),(3)
def accept(T, Ssrc, pr=None):
    for b in WL:
        _, lo, hi = ci(T[b], Ssrc[b])
        if lo < 1 / M: return False
    return True
def verdict(T, Ssrc):
    lims = [ci(T[b], Ssrc[b]) for b in WL]
    return "accepted" if all(l[1] >= 1 / M for l in lims) else "rejected" if any(l[2] < 1 / M for l in lims) else "inconclusive"
t2 = []; t3 = []
print("(2)/(3) migrations into AWS")
for s in sorted(k for k in spec if k[0] != "aws"):
    cand = sorted([t for t in spec if t[0] == "aws" and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]], key=lambda t: spec[t]["price_hr"])
    mr = min(spec[t]["ram_gb"] for t in cand); size = min([t for t in cand if spec[t]["ram_gb"] == mr], key=lambda t: spec[t]["price_hr"])
    test = next((t for t in cand if accept(J[t], J[s])), None)
    rec = {"source": s[1], "size_pick": size[1], "test_pick": test[1] if test else None,
           "size_jul": accept(J[size], J[s]), "size_nov": accept(N[size], J[s]) if N[size] else None,
           "test_nov": (accept(N[test], J[s]) if test and N[test] else None)}
    t2.append(rec)
    newc = sorted([t for t in newspec if newspec[t]["vcpus"] == spec[s]["vcpus"] and newspec[t]["ram_gb"] >= spec[s]["ram_gb"] and newspec[t]["arch"] == spec[s]["arch"] and N[t]["cpu_hpc"]],
                  key=lambda t: newspec[t]["price_hr"])
    vs = {t[1]: verdict(N[t], J[s]) for t in newc}
    best = next((t for t in newc if vs[t[1]] == "accepted"), None)
    t3.append({"source": s[1], "had_target_july": test is not None, "new_verdicts": vs,
               "new_pick": best[1] if best else None,
               "new_pick_price_ratio": round(newspec[best]["price_hr"] / spec[s]["price_hr"], 3) if best else None})
    print(f"  {s[1]:17s} size={size[1]} jul={rec['size_jul']} nov={rec['size_nov']} | test={rec['test_pick']} nov={rec['test_nov']} | new: {vs}")
out["july_decisions_regraded"] = t2; out["catalogue"] = t3
# (4)
hp = f"{R}/exp_nov/http_ext.jsonl"
if os.path.exists(hp):
    hx = defaultdict(lambda: defaultdict(list))
    for l in open(hp):
        r = json.loads(l)
        for m in ("colo_rps", "ext1_rps", "ext4_rps", "ext1_keepalive_rps"):
            if r.get(m): hx[r["type"]][m].append(r[m])
    t4 = {t: {m: {"median": statistics.median(v), "n": len(v)} for m, v in d.items()} for t, d in hx.items()}
    print("(4) HTTP medians"); [print(" ", t, {m: round(v["median"]) for m, v in d.items()}) for t, d in t4.items()]
    pairs = [("m6a.large", "m6i.large"), ("c6a.large", "c6i.large"), ("m7g.large", "m6i.large")]
    t4r = {}
    for a, b in pairs:
        if a in hx and b in hx:
            t4r[f"{a}/{b}"] = {m: [round(x, 3) for x in ci(hx[a][m], hx[b][m])] for m in ("colo_rps", "ext1_rps", "ext4_rps", "ext1_keepalive_rps") if hx[a][m] and hx[b][m]}
            print(" ", a, "/", b, t4r[f"{a}/{b}"])
    out["http_ext"] = {"medians": t4, "ratios": t4r}
json.dump(out, open(f"{H}/nov_analysis.json", "w"), indent=1)
