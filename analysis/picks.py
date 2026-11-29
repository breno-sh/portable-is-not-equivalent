#!/usr/bin/env python3
"""In-sample picks (all runs): for each source type, target provider and
profile, the nominal pick and the cheapest accepted pick, with phi and the
lower limit of the 90% CI per workload. Same rules as choose_target.py.
Usage: python3 picks.py <runs.jsonl> <config.json>"""
import json, random, statistics, sys
from collections import defaultdict
SEED, B, M = 20271210, 4000, 1.1
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
SH = dict(zip(WL, ["CPU", "Mem", "H265", "HTTP", "INT8", "LLM"]))
def vendor(m):
    m = m.lower()
    return "Intel" if ("intel" in m or "xeon" in m) else "AMD" if ("amd" in m or "epyc" in m) else "Grav3" if "neoverse-v1" in m else "Altra"
runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
cfg = json.load(open(sys.argv[2]))
spec = {(p, n): dict(m) for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
runs = [r for r in runs if (r["provider"], r["instance_type"]) in spec]
sc = defaultdict(lambda: defaultdict(list))
for r in runs:
    k = (r["provider"], r["instance_type"]); spec[k]["vendor"] = vendor(r["cpu_model"])
    for b in WL:
        if r["scores"].get(b) is not None: sc[k][b].append(r["scores"][b])
rng = random.Random(SEED); memo = {}
def lo90(t, s, b):
    key = (t, s, b)
    if key not in memo:
        a, c = sc[t][b], sc[s][b]; rs = []
        for _ in range(B):
            rs.append(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]))
        rs.sort(); memo[key] = (statistics.median(a) / statistics.median(c), rs[int(.05 * B)], rs[int(.95 * B) - 1])
    return memo[key]
out = []
for s in spec:
    for P in ("aws", "azure", "gcp"):
        if P == s[0]: continue
        cand = sorted([t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]], key=lambda t: spec[t]["price_hr"])
        mr = min(spec[t]["ram_gb"] for t in cand); nom = min([t for t in cand if spec[t]["ram_gb"] == mr], key=lambda t: spec[t]["price_hr"])
        row = {"source": s[1], "src_vendor": spec[s]["vendor"], "src_price": spec[s]["price_hr"], "provider": P, "nominal": nom[1], "profiles": {}}
        for prof in [[b] for b in WL] + [WL]:
            name = SH[prof[0]] if len(prof) == 1 else "all6"
            acc = [t for t in cand if all(lo90(t, s, b)[1] >= 1 / M for b in prof)]
            pick = acc[0] if acc else None
            row["profiles"][name] = {"tested": pick[1] if pick else None, "tested_price": spec[pick]["price_hr"] if pick else None,
                "nominal_pass": all(lo90(nom, s, b)[1] >= 1 / M for b in prof),
                "nominal_phi": {SH[b]: round(lo90(nom, s, b)[0], 3) for b in prof},
                "tested_phi": {SH[b]: round(lo90(pick, s, b)[0], 3) for b in prof} if pick else None}
        out.append(row)
        print(f"{s[1]:17s}({spec[s]['vendor']:5s}) -> {P:5s} nominal {nom[1]:17s} | " + " ".join(f"{k}:{(v['tested'] or '-')[:10]}{'' if v['nominal_pass'] else '*'}" for k, v in row["profiles"].items()))
json.dump(out, open(__file__.replace("picks.py", "picks.json"), "w"), indent=1)
print("* = nominal pick fails the test on that profile")
