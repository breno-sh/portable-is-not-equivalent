#!/usr/bin/env python3
"""The 3 wrong choices of the size rule that do not start on GCP, with the client off the machine.
Same rule as dez_http.py (ratio of medians target/source, 90% percentile bootstrap, B=4000,
seed 20271210, minimum 1/1.1). Sources: m6i/c6i from AWS runs (Nov 2026 exp_nov/http_ext.jsonl and,
when present, Dec 2026 exp_dez/http_ext_aws_intel_0612.jsonl), D2as_v5 and m6a from exp_dez/http_ext_multi.jsonl,
Standard_D2s_v5 from exp_dez/http_ext_d2s_ppg_0612.jsonl (Azure proximity placement group; the run
without it, http_ext_d2s_0612.jsonl, had 3.2 ms client RTT) when present. Only servers on the July CPU when the field exists.
Usage: python3 dez_http_naogcp.py [nov|dez]  ->  dez_http_naogcp_<which>.json"""
import json, os, random, statistics, sys
from collections import defaultdict
H = os.path.dirname(os.path.abspath(__file__)); R = os.path.dirname(H)
SEED, B, M = 20271210, 4000, 1.1
SETUPS = ["colo", "ext1", "ext4", "ext1_keepalive"]
MIGR = [("m6i.large", "Standard_D2as_v5"), ("c6i.large", "Standard_D2as_v5"), ("Standard_D2s_v5", "m6a.large")]
which = sys.argv[1] if len(sys.argv) > 1 else "nov"
FILES = {"nov": ["exp_dez/http_ext_multi.jsonl", "exp_nov/http_ext.jsonl", "exp_dez/http_ext_d2s_0612.jsonl"],
         "dez": ["exp_dez/http_ext_aws_intel_0612.jsonl", "exp_dez/http_ext_multi.jsonl", "exp_dez/http_ext_d2s_ppg_0612.jsonl"]}[which]
WANT = {"m6i.large", "c6i.large", "Standard_D2as_v5", "m6a.large", "Standard_D2s_v5"}
rng = random.Random(SEED)


def ci(a, c):
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return statistics.median(a) / statistics.median(c), rs[int(.05 * B)], rs[int(.95 * B) - 1]


d = defaultdict(lambda: defaultdict(list)); src = {}
for f in FILES:
    p = f"{R}/{f}"
    if not os.path.exists(p):
        continue
    for l in open(p):
        if not l.strip():
            continue
        r = json.loads(l); t = r["type"]
        if t not in WANT or r.get("on_july_cpu") is False:
            continue
        if t in src and src[t] != f:
            continue                      # one file per type
        src[t] = f
        for s in SETUPS:
            v = r.get(f"{s}_rps")
            if v and v > 0:
                d[t][s].append(v)
out = {"which": which, "source_per_type": src, "seed": SEED, "B": B, "minimum": round(1 / M, 4), "migrations": []}
for s_, t_ in MIGR:
    row = {"source": s_, "target": t_, "setups": {}}
    for s in SETUPS:
        a, c = d[t_][s], d[s_][s]
        if len(a) < 2 or len(c) < 2:
            row["setups"][s] = None; continue
        r, lo, hi = ci(a, c)
        v = "accepted" if lo >= 1 / M else "rejected" if hi < 1 / M else "inconclusive"
        row["setups"][s] = {"ratio": round(r, 3), "lo": round(lo, 3), "hi": round(hi, 3), "verdict": v, "n_target": len(a), "n_source": len(c)}
    out["migrations"].append(row)
    print(f"{s_} -> {t_}: " + "  ".join(f"{s}={v['ratio']:.3f}[{v['lo']:.3f},{v['hi']:.3f}] {v['verdict']} (n={v['n_source']}/{v['n_target']})" if v else f"{s}=n/a" for s, v in row["setups"].items()))
print("sources:", src)
json.dump(out, open(f"{H}/dez_http_naogcp_{which}.json", "w"), indent=1)
