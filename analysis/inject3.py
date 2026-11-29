#!/usr/bin/env python3
"""Guard-band baseline (reviewer request): a median rule that accepts only when
the ratio of medians clears the floor by a band g, with g calibrated IN SAMPLE
so that it accepts 5% of targets at the margin (loss 9.09%), for each n. Same
trials as inject2.py (one workload per trial, cycling over the six; source and
target disjoint runs). Because the ratio and the bootstrap limits scale with
(1-L), one set of trials at L=0 serves every loss. Reports acceptance at
losses 0/3/6/9.09% and, at the margin, per workload.
Usage: python3 inject3.py <runs.jsonl> <config.json>"""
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
        T = []
        for rep in range(R):
            rng = random.Random(SEED + 11 * rep + n)
            for i, k in enumerate(K):
                b = WL[(rep + i) % 6]
                rs = by[k][:]; rng.shuffle(rs)
                src = [r["scores"][b] for r in rs[:n]]
                if form == "scaled copy":
                    tgt = [r["scores"][b] for r in rs[n:2 * n]]
                else:
                    o = K[(i + 1 + rep) % len(K)]
                    if o == k: o = K[(i + 2 + rep) % len(K)]
                    ro = by[o][:]; rng.shuffle(ro)
                    f = statistics.median([r["scores"][b] for r in by[k]]) / statistics.median([r["scores"][b] for r in by[o]])
                    tgt = [r["scores"][b] * f for r in ro[:n]]
                T.append((b, statistics.median(tgt) / statistics.median(src), lo90(tgt, src, rng)))
        r0 = sorted(t[1] for t in T); g = r0[int(.95 * len(r0))] - 1
        res = {"band": g, "trials": len(T), "loss": {}, "margin_by_workload": {}}
        for L in (0, 3, 6, 100 * (1 - 1 / M)):
            q = 1 - L / 100
            res["loss"][f"{L:.2f}"] = {"band": sum(t[1] * q >= (1 + g) / M for t in T) / len(T),
                                       "test": sum(t[2] * q >= 1 / M for t in T) / len(T)}
        for b in WL:
            S = [t for t in T if t[0] == b]
            res["margin_by_workload"][b] = {"band": sum(t[1] >= 1 + g for t in S) / len(S), "test": sum(t[2] >= 1 for t in S) / len(S), "n": len(S)}
        out[f"{form}|n={n}"] = res
        print(form, n, f"band {g:.3f}", {k: {a: round(v, 3) for a, v in x.items()} for k, x in res["loss"].items()}, flush=True)
        print("   margin by workload", {b[:6]: (round(v["band"], 2), round(v["test"], 2)) for b, v in res["margin_by_workload"].items()}, flush=True)
json.dump(out, open(__file__.replace("inject3.py", "inject3.json"), "w"), indent=1)
