#!/usr/bin/env python3
"""Injected-loss study: how often do the point rule and the test accept a
target whose true loss is known? For each type t and workload profile (all
six), a synthetic target is t's own runs scaled by (1 - L) on every workload,
L in {0, 3, 6, 8, 10, 12, 15, 20}%. Source and target samples are disjoint
draws of n runs from t. 'Accept' under point = ratio of medians >= 1/1.1 on
every workload; under test = 90% bootstrap lower limit >= 1/1.1 on every
workload. A true loss above 9.1% (1 - 1/1.1) should be refused.
Usage: python3 inject.py <runs.jsonl> <config.json>"""
import json, random, statistics, sys
from collections import defaultdict
SEED, B, R, M = 20271210, 1000, 40, 1.1
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265", "apache_benchmark", "onnx_inference", "llm_inference"]
runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
cfg = json.load(open(sys.argv[2]))
spec = {(p, n) for p in ("aws", "azure", "gcp") for n, m in cfg[p]["instances"].items() if m["family"] != "Burstable"}
bytype = defaultdict(list)
for r in runs:
    k = (r["provider"], r["instance_type"])
    if k in spec and all(r["scores"].get(b) is not None for b in WL): bytype[k].append(r)
def lo90(a, c, rng):
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return rs[int(.05 * B)]
out = {}
for prof_name, prof in (("all six", WL), ("one workload", None)):
    for n in (3, 5, 10):
        for L in (0, 3, 6, 8, 10, 12, 15, 20):
            acc = {"point": 0, "test": 0}; tot = 0
            for rep in range(R):
                rng = random.Random(SEED + 7 * rep + n)
                for k, rs in bytype.items():
                    rs = rs[:]; rng.shuffle(rs)
                    if len(rs) < 2 * n: continue
                    src, tgt = rs[:n], rs[n:2 * n]
                    ws = prof if prof else [WL[(rep + len(k[1])) % 6]]
                    pt = all(statistics.median([r["scores"][b] * (1 - L / 100) for r in tgt]) / statistics.median([r["scores"][b] for r in src]) >= 1 / M for b in ws)
                    ts = all(lo90([r["scores"][b] * (1 - L / 100) for r in tgt], [r["scores"][b] for r in src], rng) >= 1 / M for b in ws)
                    acc["point"] += pt; acc["test"] += ts; tot += 1
            out[f"{prof_name}|n={n}|L={L}"] = {"point": acc["point"] / tot, "test": acc["test"] / tot, "trials": tot}
            print(f"{prof_name:12s} n={n:2d} loss={L:2d}%  point accepts {acc['point']/tot:6.1%}  test accepts {acc['test']/tot:6.1%}  ({tot})", flush=True)
json.dump(out, open(__file__.replace("inject.py", "inject.json"), "w"), indent=1)
