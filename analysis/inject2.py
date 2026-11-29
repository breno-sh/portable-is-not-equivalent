#!/usr/bin/env python3
"""Injected-loss study, second form (reviewer request): (a) the margin boundary
itself, a loss of 1-1/1.1 = 9.09%; (b) targets with REAL shapes: the target is
another type's runs on the same workload, rescaled so that its median is
(1-L) times the source's median; this keeps differences in spread and shape,
including the mixed D2s_v5 pool. One workload per trial, cycling over the six.
Usage: python3 inject2.py <runs.jsonl> <config.json>"""
import json, random, statistics, sys
from collections import defaultdict
SEED, B, R, M = 20271210, 1000, 40, 1.1
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
cfg = json.load(open(sys.argv[2]))
spec = {(p, n) for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
by = defaultdict(list)
for r in runs:
    k = (r["provider"], r["instance_type"])
    if k in spec and all(r["scores"].get(b) is not None for b in WL): by[k].append(r)
K = sorted(by)
def lo90(a, c, rng):
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return rs[int(.05 * B)]
out = {}
for form in ("scaled copy", "other type"):
    for n in (3, 5, 10):
        for L in (0, 100 * (1 - 1 / 1.1), 10, 12):
            acc = {"point": 0, "test": 0}; tot = 0
            for rep in range(R):
                rng = random.Random(SEED + 11 * rep + n)
                for i, k in enumerate(K):
                    b = WL[(rep + i) % 6]
                    rs = by[k][:]; rng.shuffle(rs)
                    src = [r["scores"][b] for r in rs[:n]]
                    if form == "scaled copy":
                        tgt0 = [r["scores"][b] for r in rs[n:2 * n]]; base = statistics.median([r["scores"][b] for r in by[k]])
                        f = 1.0
                    else:
                        o = K[(i + 1 + rep) % len(K)]
                        if o == k: o = K[(i + 2 + rep) % len(K)]
                        ro = by[o][:]; rng.shuffle(ro); tgt0 = [r["scores"][b] for r in ro[:n]]
                        f = statistics.median([r["scores"][b] for r in by[k]]) / statistics.median([r["scores"][b] for r in by[o]])
                    tgt = [x * f * (1 - L / 100) for x in tgt0]
                    acc["point"] += statistics.median(tgt) / statistics.median(src) >= 1 / M
                    acc["test"] += lo90(tgt, src, rng) >= 1 / M
                    tot += 1
            key = f"{form}|n={n}|L={L:.2f}"
            out[key] = {"point": acc["point"] / tot, "test": acc["test"] / tot, "trials": tot}
            print(f"{form:12s} n={n:2d} loss={L:5.2f}%  point {acc['point']/tot:6.1%}  test {acc['test']/tot:6.1%}", flush=True)
json.dump(out, open(__file__.replace("inject2.py", "inject2.json"), "w"), indent=1)
