#!/usr/bin/env python3
"""Splits the size rule's outcomes, with all runs, into: size accepted; size
failed although an accepted target existed (wrong choice); no accepted target
on that provider (no rule could succeed). Same test as choose_target.py.
Usage: python3 decompose.py <runs.jsonl> <config.json>"""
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
def lo(t, s, b):
    if (t, s, b) not in memo:
        a, c = sc[t][b], sc[s][b]
        rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
        memo[(t, s, b)] = rs[int(.05 * B)]
    return memo[(t, s, b)]
profiles = {"CPU": [WL[0]], "Mem": [WL[1]], "H.265": [WL[2]], "HTTP": [WL[3]], "INT8": [WL[4]], "LLM": [WL[5]],
            "all six": WL, "five, no HTTP": [b for b in WL if b != "apache_benchmark"]}
out = {}
for name, prof in profiles.items():
    c = Counter()
    for s in spec:
        for P in ("aws", "azure", "gcp"):
            if P == s[0]: continue
            cand = [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"] and spec[t]["ram_gb"] >= spec[s]["ram_gb"] and spec[t]["arch"] == spec[s]["arch"]]
            mr = min(spec[t]["ram_gb"] for t in cand)
            size = min((t for t in cand if spec[t]["ram_gb"] == mr), key=lambda t: spec[t]["price_hr"])
            ok = lambda t: all(lo(t, s, b) >= 1 / M for b in prof)
            c["size accepted" if ok(size) else "size wrong, target existed" if any(ok(t) for t in cand) else "no target existed"] += 1
    out[name] = dict(c); print(f"{name:14s}", dict(c))
json.dump(out, open(__file__.replace("decompose.py", "decompose.json"), "w"), indent=1)
