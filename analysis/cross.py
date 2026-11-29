#!/usr/bin/env python3
"""Every machine against every other: median throughput and US$ per unit of
work, per workload. Machines are the 15 types, with Azure D2s_v5 split by the
processor recorded (8370C, 8573C). For each ordered pair (source -> target)
we report the performance ratio (target/source) and the cost-per-work ratio
(target/source); 'admissible' marks pairs a size declaration would allow
(different provider, same vCPU, memory >= source, same ISA).
Usage: python3 cross.py <runs.jsonl> <config.json>"""
import json, statistics, sys
from collections import defaultdict
WL = {"cpu_hpc": ("CPU", "100M events", 1e8), "memory_bandwidth": ("Mem", "PiB", 1024**3),
      "video_compression_h265": ("H.265", "1M frames", 1e6), "apache_benchmark": ("HTTP", "10M requests", 1e7),
      "onnx_inference": ("INT8", "100k inferences", 1e5), "llm_inference": ("LLM", "1M tokens", 1e6)}
runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
cfg = json.load(open(sys.argv[2]))
spec = {(p, n): m for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
sc = defaultdict(lambda: defaultdict(list)); meta = {}
for r in runs:
    k = (r["provider"], r["instance_type"])
    if k not in spec: continue
    name = r["instance_type"]
    if name == "Standard_D2s_v5":
        name += " (8573C)" if "8573C" in r["cpu_model"].upper() else " (8370C)"
    meta[name] = {"provider": k[0], **spec[k]}
    for b in WL:
        if r["scores"].get(b) is not None: sc[name][b].append(r["scores"][b])
M = sorted(meta, key=lambda n: (meta[n]["provider"], meta[n]["arch"], n))
med = {n: {b: statistics.median(sc[n][b]) for b in WL} for n in M}
cpw = {n: {b: meta[n]["price_hr"] / (med[n][b] * 3600) * WL[b][2] for b in WL} for n in M}  # US$ per unit
out = {"machines": [{"name": n, "provider": meta[n]["provider"], "arch": meta[n]["arch"], "ram_gb": meta[n]["ram_gb"],
                     "price_hr": meta[n]["price_hr"], "runs": len(sc[n]["cpu_hpc"]),
                     "median": med[n], "usd_per_unit": cpw[n]} for n in M],
       "units": {b: WL[b][1] for b in WL}, "pairs": []}
for s in M:
    for t in M:
        both_d2s = s.startswith("Standard_D2s_v5") and t.startswith("Standard_D2s_v5")
        if s == t or (meta[s]["provider"] == meta[t]["provider"] and not both_d2s):
            continue
        adm = (meta[s]["provider"] != meta[t]["provider"] and meta[t]["vcpus"] == meta[s]["vcpus"]
               and meta[t]["ram_gb"] >= meta[s]["ram_gb"] and meta[t]["arch"] == meta[s]["arch"])
        out["pairs"].append({"source": s, "target": t, "admissible": adm, "same_type": s.split(" ")[0] == t.split(" ")[0],
                             "perf_ratio": {b: med[t][b] / med[s][b] for b in WL},
                             "cost_ratio": {b: cpw[t][b] / cpw[s][b] for b in WL}})
json.dump(out, open(__file__.replace("cross.py", "cross.json"), "w"), indent=1)
print(f"{'machine':28s}" + "".join(f"{WL[b][0]+' $/'+WL[b][1]:>22s}" for b in WL))
for n in M:
    print(f"{n:28s}" + "".join(f"{cpw[n][b]:22.4f}" for b in WL))
adm = [p for p in out["pairs"] if p["admissible"]]
print(f"\n{len(out['pairs'])} ordered pairs; {len(adm)} admissible by size+ISA")
for b in WL:
    cr = sorted(p["cost_ratio"][b] for p in adm); pr = sorted(p["perf_ratio"][b] for p in adm)
    sav = sum(c < 1 / 1.1 for c in cr); loss = sum(c > 1.1 for c in cr)
    print(f"{WL[b][0]:6s} cost/work change: min {100*(cr[0]-1):+.0f}%  median {100*(statistics.median(cr)-1):+.0f}%  max {100*(cr[-1]-1):+.0f}% | >10% cheaper {sav}/{len(cr)}, >10% dearer {loss}/{len(cr)} | perf min {100*(pr[0]-1):+.0f}% max {100*(pr[-1]-1):+.0f}%")
d = [p for p in out["pairs"] if p["same_type"]]
for p in d: print("intra-type", p["source"], "->", p["target"], {WL[b][0]: f"{100*(p['cost_ratio'][b]-1):+.1f}%" for b in WL})
