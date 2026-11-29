#!/usr/bin/env python3
"""v3.5 variant: rejection also at alpha/6 per workload (Bonferroni over the six), and
the no-target count when candidates may have either instruction set.
Three-outcome verdict of every candidate (same vCPU, memory >= source, same
ISA) for every source type and target provider, profile = all six workloads
and five without HTTP, all runs. A candidate is ACCEPTED when the 90% CI lower
limit is >= 1/1.1 on every workload, REJECTED when the CI upper limit is
< 1/1.1 on some workload, INCONCLUSIVE otherwise. A migration with no accepted
candidate is 'none: all rejected' or 'none: some inconclusive'.
Usage: python3 verdicts.py <runs.jsonl> <config.json>"""
import json, random, statistics, sys
from collections import defaultdict, Counter
SEED, B, M = 20271210, 4000, 1.1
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
rng = random.Random(SEED); memo = {}
def ci(t, s, b):
    if (t, s, b) not in memo:
        a, c = sc[t][b], sc[s][b]
        rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
        memo[(t, s, b)] = (rs[int(.05 * B)], rs[int(.95 * B) - 1], rs[int((1 - .05 / 6) * B) - 1])
    return memo[(t, s, b)]
out = {}
for name, prof in (("all six", WL), ("five, no HTTP", [b for b in WL if b != "apache_benchmark"])):
    tally = Counter(); cand_tally = Counter()
    for s in spec:
        for P in ("aws", "azure", "gcp"):
            if P == s[0]: continue
            cand = [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]]
            v = []
            for t in cand:
                lims = [ci(t, s, b) for b in prof]
                v.append("accepted" if all(l[0] >= 1 / M for l in lims) else "rejected" if any(l[1] < 1 / M for l in lims) else "inconclusive")
                if v[-1] == "rejected" and any(l[2] < 1 / M for l in lims): cand_tally["rejected also at alpha/6"] += 1
            anyc = [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"]]
            if not any(all(ci(t, s, b)[0] >= 1 / M for b in prof) for t in anyc): tally["no target, either ISA"] += 1
            cand_tally.update(v)
            tally["accepted" if "accepted" in v else "none: some inconclusive" if "inconclusive" in v else "none: all rejected"] += 1
    out[name] = {"migrations": dict(tally), "candidates": dict(cand_tally)}
    print(name, dict(tally), dict(cand_tally))
json.dump(out, open("analysis/verdicts2.json", "w"), indent=1)
