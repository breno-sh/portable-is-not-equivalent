#!/usr/bin/env python3
"""Third outcome at small budgets: with n runs per type (random, 20 draws),
all six workloads, how many of the 30 migrations end with an accepted target,
with every candidate rejected, or with no acceptance but some candidate
inconclusive ('measure more'). Usage: python3 verdicts_budget.py <runs> <cfg>"""
import json, random, statistics, sys
from collections import defaultdict, Counter
SEED, B, R, M = 20271210, 1000, 20, 1.1
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
cfg = json.load(open(sys.argv[2]))
spec = {(p, n): m for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
by = defaultdict(list)
for r in runs:
    k = (r["provider"], r["instance_type"])
    if k in spec: by[k].append(r)
def ci(a, c, rng):
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return rs[int(.05 * B)], rs[int(.95 * B) - 1]
out = {}
for n in (3, 5, 10):
    tally = Counter()
    for rep in range(R):
        rng = random.Random(SEED + rep)
        sample = {k: rng.sample(v, n) for k, v in by.items()}
        sc = {k: {b: [r["scores"][b] for r in v if r["scores"].get(b) is not None] for b in WL} for k, v in sample.items()}
        for s in spec:
            for P in ("aws", "azure", "gcp"):
                if P == s[0]: continue
                cand = [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]]
                v = []
                for t in cand:
                    lims = [ci(sc[t][b], sc[s][b], rng) for b in WL]
                    v.append("acc" if all(l[0] >= 1 / M for l in lims) else "rej" if any(l[1] < 1 / M for l in lims) else "inc")
                tally["accepted" if "acc" in v else "none, measure more" if "inc" in v else "none, all rejected"] += 1
    out[n] = {k: v / R for k, v in tally.items()}
    print(n, {k: round(v / R, 1) for k, v in tally.items()}, flush=True)
json.dump(out, open(__file__.replace("verdicts_budget.py", "verdicts_budget.json"), "w"), indent=1)
