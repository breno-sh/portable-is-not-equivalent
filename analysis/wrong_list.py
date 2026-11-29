#!/usr/bin/env python3
"""Lists the size rule's wrong choices on all six workloads (all runs): source,
target provider, size pick, HTTP median ratio; plus counts used in v3.3:
candidates near the floor and equal-memory cost ranges."""
import json, random, statistics, sys
from collections import defaultdict
exec(open("analysis/decompose.py").read().split("profiles =")[0].replace("sys.argv[1]", "'data/runs.jsonl'").replace("sys.argv[2]", "'data/experiment_config.json'"))
med = lambda t, b: statistics.median(sc[t][b])
out = {"wrong": [], "near": 0, "pairs": 0}
for s in spec:
    for P in ("aws", "azure", "gcp"):
        if P == s[0]: continue
        cand = [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]]
        mr = min(spec[t]["ram_gb"] for t in cand)
        size = min((t for t in cand if spec[t]["ram_gb"] == mr), key=lambda t: spec[t]["price_hr"])
        ok = lambda t: all(lo(t, s, b) >= 1 / M for b in WL)
        for t in cand:
            out["pairs"] += 1
            w = min(med(t, b) / med(s, b) for b in WL)
            if abs(w - 1 / M) <= 0.05: out["near"] += 1
        if not ok(size) and any(ok(t) for t in cand):
            out["wrong"].append([s[1], P, size[1], round(med(size, "apache_benchmark") / med(s, "apache_benchmark"), 3),
                                 [b for b in WL if lo(size, s, b) < 1 / M]])
for w in out["wrong"]: print(w)
print("pairs", out["pairs"], "worst workload within 5 points of the floor:", out["near"])
json.dump(out, open("analysis/wrong_list.json", "w"), indent=1)
# cost per unit of work change, kappa-1, on CPU and HTTP: equal-memory pairs and size picks
kap = lambda t, s, b: (spec[t]["price_hr"] / spec[s]["price_hr"]) / (med(t, b) / med(s, b)) - 1
eq, pk = defaultdict(list), defaultdict(list)
for s in spec:
    for P in ("aws", "azure", "gcp"):
        if P == s[0]: continue
        cand = [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]]
        mr = min(spec[t]["ram_gb"] for t in cand)
        size = min((t for t in cand if spec[t]["ram_gb"] == mr), key=lambda t: spec[t]["price_hr"])
        for b in ("cpu_hpc", "apache_benchmark"):
            pk[b].append(kap(size, s, b))
            for t in cand:
                if spec[t]["ram_gb"] == spec[s]["ram_gb"]: eq[b].append(kap(t, s, b))
for b in eq:
    print(b, "equal-mem pairs", len(eq[b]), f"{100*min(eq[b]):.1f} to {100*max(eq[b]):.1f}",
          "| size picks", len(pk[b]), f"{100*min(pk[b]):.1f} to {100*max(pk[b]):.1f}", "dearer>10%:", sum(k > .1 for k in pk[b]))
out["eqmem"] = {b: [len(eq[b]), min(eq[b]), max(eq[b])] for b in eq}; out["picks_dearer10"] = {b: sum(k > .1 for k in pk[b]) for b in pk}
json.dump(out, open("analysis/wrong_list.json", "w"), indent=1)
