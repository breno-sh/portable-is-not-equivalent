#!/usr/bin/env python3
"""December 2026: HTTP with the client off the machine, 4 borderline migrations.

Decision rule declared before measuring (exp_dez/PLANO_HTTP_4MIGRACOES.html,
section 4): for each migration and each setup, ratio of medians target/source,
90% percentile bootstrap interval (B = 4000, seed 20271210, resampling each
side independently, as in nov_analysis.py), compared with the minimum
1/1.1 = 0.909: accepted if the lower bound >= 0.909, rejected if the upper
bound < 0.909, inconclusive otherwise. Only servers on the July processor
enter (on_july_cpu); the others are counted and reported apart.
Sanity check: colo per type vs the July campaign median in the same region.
Usage: python3 dez_http.py [runs.jsonl]  ->  dez_http.json"""
import json, os, random, statistics, sys
from collections import defaultdict
H = os.path.dirname(os.path.abspath(__file__)); R = os.path.dirname(H)
SEED, B, M = 20271210, 4000, 1.1
MIGR = [("n2-standard-2", "m6a.large"), ("n2-highcpu-2", "c6a.large"),
        ("n2-standard-2", "Standard_D2as_v5"), ("n2-highcpu-2", "Standard_D2as_v5")]
SETUPS = ["colo", "ext1", "ext4", "ext1_keepalive"]
JULY_REGION = {"n2-standard-2": "gcp_us_east1_n30", "n2-highcpu-2": "gcp_us_east1_n30",
               "Standard_D2as_v5": "azure_westus2", "m6a.large": "aws_us_east_1", "c6a.large": "aws_us_east_1"}
rng = random.Random(SEED)


def ci(a, c):
    rs = sorted(statistics.median([a[rng.randrange(len(a))] for _ in a]) / statistics.median([c[rng.randrange(len(c))] for _ in c]) for _ in range(B))
    return statistics.median(a) / statistics.median(c), rs[int(.05 * B)], rs[int(.95 * B) - 1]


def verdict(lo, hi):
    return "accepted" if lo >= 1 / M else "rejected" if hi < 1 / M else "inconclusive"


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else f"{R}/exp_dez/http_ext_multi.jsonl"
    runs = [json.loads(l) for l in open(src) if l.strip()]
    d = defaultdict(lambda: defaultdict(list)); off = defaultdict(int); cpus = defaultdict(set); zero = defaultdict(int)
    for r in runs:
        t = r["type"]; cpus[t].add((r.get("cpu"), r.get("on_july_cpu")))
        if not r.get("on_july_cpu"):
            off[t] += 1; continue
        for s in SETUPS:
            v = r.get(f"{s}_rps")
            if v and v > 0:
                d[t][s].append(v)
            else:
                zero[(t, s)] += 1
    jul = defaultdict(list)
    for l in open(f"{R}/data/runs.jsonl"):
        r = json.loads(l)
        if JULY_REGION.get(r["instance_type"]) == r["region"] and r["scores"].get("apache_benchmark") is not None:
            jul[r["instance_type"]].append(r["scores"]["apache_benchmark"])
    out = {"source": os.path.relpath(src, R), "seed": SEED, "B": B, "minimum": round(1 / M, 4),
           "n_on_july_cpu": {t: len(d[t]["colo"]) for t in d}, "n_off_july_cpu": dict(off),
           "cpus_seen": {t: sorted(map(str, v)) for t, v in cpus.items()},
           "failed_or_zero_setups": {f"{t}/{s}": n for (t, s), n in zero.items()}, "sanity_colo_vs_july": {}, "migrations": []}
    print(f"source {out['source']}; on July CPU {out['n_on_july_cpu']}; off {dict(off)}")
    print("\nsanity: colo now vs July campaign (same region), ratio of medians [90% CI]")
    for t in sorted(d):
        if d[t]["colo"] and jul[t]:
            r, lo, hi = ci(d[t]["colo"], jul[t])
            out["sanity_colo_vs_july"][t] = {"ratio": round(r, 3), "lo": round(lo, 3), "hi": round(hi, 3),
                                             "median_now": round(statistics.median(d[t]["colo"]), 1), "median_july": round(statistics.median(jul[t]), 1)}
            print(f"  {t:17s} now {statistics.median(d[t]['colo']):9.1f}  July {statistics.median(jul[t]):9.1f}  ratio {r:.3f} [{lo:.3f}, {hi:.3f}]")
    print("\nverdicts vs 0.909 (target/source, 90% CI)")
    for s_, t_ in MIGR:
        row = {"source": s_, "target": t_, "july_colo_ratio": round(statistics.median(jul[t_]) / statistics.median(jul[s_]), 3) if jul[s_] and jul[t_] else None, "setups": {}}
        for s in SETUPS:
            a, c = d[t_][s], d[s_][s]
            if len(a) < 2 or len(c) < 2:
                row["setups"][s] = None; continue
            r, lo, hi = ci(a, c)
            row["setups"][s] = {"ratio": round(r, 3), "lo": round(lo, 3), "hi": round(hi, 3), "verdict": verdict(lo, hi), "n_target": len(a), "n_source": len(c)}
        out["migrations"].append(row)
        print(f"  {s_} -> {t_} (July {row['july_colo_ratio']}): " + "  ".join(
            f"{s}={v['ratio']:.3f}[{v['lo']:.3f},{v['hi']:.3f}] {v['verdict']}" if v else f"{s}=n/a" for s, v in row["setups"].items()))
    k = sum(1 for m in out["migrations"] if m["setups"].get("ext4") and m["setups"]["ext4"]["verdict"] == "accepted")
    out["accepted_ext4"] = k
    dst = f"{H}/dez_http.json" if len(sys.argv) < 3 else sys.argv[2]
    json.dump(out, open(dst, "w"), indent=1)
    print(f"\n{k} of 4 accepted with the client off the machine (ext4); written {os.path.relpath(dst, R)}")


if __name__ == "__main__":
    main()
