#!/usr/bin/env python3
"""Type-level cost per unit of work over the 60 candidate pairs a two-vCPU size
declaration admits (same vCPU, memory >= source, same ISA, other provider):
kappa-1 = (p_j/p_i)/(s_j/s_i) - 1 from all-run medians. Counts use the literal
10% threshold (|kappa-1| > 0.10). Writes analysis/costwork_typelevel.json.
Usage: python3 analysis/costwork.py data/runs.jsonl data/experiment_config.json"""
import json, statistics, sys
from collections import defaultdict
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
cfg = json.load(open(sys.argv[2]))
spec = {(p, n): m for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
sc = defaultdict(lambda: defaultdict(list))
for r in runs:
    k = (r["provider"], r["instance_type"])
    if k in spec:
        for b in WL:
            if r["scores"].get(b) is not None: sc[k][b].append(r["scores"][b])
med = lambda t, b: statistics.median(sc[t][b])
pairs = [(s, t) for s in spec for t in spec if t[0] != s[0] and spec[t]["vcpus"] == spec[s]["vcpus"]
         and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]]
out = {}
for b in WL:
    k = [(spec[t]["price_hr"] / spec[s]["price_hr"]) / (med(t, b) / med(s, b)) - 1 for s, t in pairs]
    out[b] = {"pairs": len(k), "min": round(100 * min(k)), "max": round(100 * max(k)), "med": round(100 * statistics.median(k), 1),
              "dearer10": sum(x > .1 for x in k), "cheaper10": sum(x < -.1 for x in k), "changed10": sum(abs(x) > .1 for x in k)}
    print(b, out[b])
json.dump(out, open("analysis/costwork_typelevel.json", "w"))
