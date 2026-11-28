#!/usr/bin/env python3
"""
Bootstrap intervals, reproducibility baseline and acceptance check (Sections 4-6).
Burstable types (t3, e2) are left out.

 (a) cross-region spread of the same type on the same processor model: the
     baseline the 10% equivalence margin is set against;
 (b) 95% bootstrap intervals on the worst L2 migrations (Section 5.2);
 (c) intra-type heterogeneity H on mixed processor pools (Table 2);
 (d) acceptance check: 90% interval inside / outside / across the
     log-symmetric margin [1/1.1, 1.1] (Section 6).

Percentile bootstrap, 10,000 resamples, fixed seed; each group of runs is
resampled independently. Offline, standard library only. Writes results/ci.json.

Usage: python3 analysis/ci.py data/runs.jsonl data/experiment_config.json
"""
import json
import os
import random
import statistics
import sys
from collections import defaultdict

random.seed(20271210)          # AINA 2027 submission date; fixed, reported
B = 10000                      # bootstrap resamples, as in prior work

# Equivalence margin, log-symmetric (a migration and its reverse agree).
M_HI = 1.1
M_LO = 1 / M_HI

DISK = {"io_rand_read_iops", "oltp_postgresql"}
LABEL = {
    "cpu_hpc": "CPU (sieve)", "memory_bandwidth": "Memory bandwidth",
    "video_compression_h265": "H.265 encode", "apache_benchmark": "HTTP serving",
    "onnx_inference": "INT8 classification", "llm_inference": "LLM decode",
    "oltp_postgresql": "PostgreSQL OLTP", "io_rand_read_iops": "Random-read I/O",
}


def silicon_vendor(runs):
    """type -> silicon vendor from the recorded cpu_model (same rule as
    envelope.py). Graviton3 (Neoverse-V1) and Ampere Altra (Neoverse-N1) are
    distinct vendors and cores."""
    seen = defaultdict(set)
    for r in runs:
        m = r["cpu_model"].lower()
        v = ("Intel" if ("intel" in m or "xeon" in m) else
             "AMD" if ("amd" in m or "epyc" in m) else
             "AWS Graviton3" if "neoverse-v1" in m else
             "Ampere Altra" if "neoverse-n1" in m else None)
        if v is None:
            raise ValueError(f"unmapped cpu_model: {r['cpu_model']}")
        seen[(r["provider"], r["instance_type"])].add(v)
    for k, vs in seen.items():
        assert len(vs) == 1, f"{k} ran on several vendors: {vs}"
    return {k: next(iter(vs)) for k, vs in seen.items()}


def boot_ratio_ci(a, b, reps=B, alpha=0.05):
    """Percentile CI on median(a)/median(b), ORDER FIXED by the caller.

    Each replicate resamples the runs of a and of b independently (a run is one
    freshly provisioned machine) and recomputes the ratio of medians. The order
    is not re-chosen per replicate, so a lower limit below 1.0 means the two
    groups are not separated; it is not an error. The CI does not account for
    the caller having SELECTED the pair (e.g. the worst move): it describes
    run-to-run uncertainty of that pair only."""
    if not a or not b:
        return None
    rs = []
    for _ in range(reps):
        ra = [a[random.randrange(len(a))] for _ in range(len(a))]
        rb = [b[random.randrange(len(b))] for _ in range(len(b))]
        mb = statistics.median(rb)
        if mb:
            rs.append(statistics.median(ra) / mb)
    rs.sort()
    lo = rs[int((alpha / 2) * len(rs))]
    hi = rs[int((1 - alpha / 2) * len(rs)) - 1]
    return (statistics.median(a) / statistics.median(b), lo, hi)


def main():
    runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
    cfg = json.load(open(sys.argv[2]))
    spec = {}
    for p in ("aws", "azure", "gcp"):
        for n, m in cfg[p]["instances"].items():
            if m["family"] != "Burstable":      # burstable tiers (t3, e2) are left out
                spec[(p, n)] = m
    keep = {n for _, n in spec}
    runs = [r for r in runs if r["instance_type"] in keep]

    # raw score lists
    by_type = defaultdict(lambda: defaultdict(list))
    by_type_region = defaultdict(lambda: defaultdict(list))
    by_type_cpu = defaultdict(lambda: defaultdict(list))
    for r in runs:
        k = (r["provider"], r["instance_type"])
        for b, v in r["scores"].items():
            if v is None:
                continue
            by_type[k][b].append(v)
            by_type_region[(k, r["region"], r["cpu_model"])][b].append(v)
            by_type_cpu[(k, r["cpu_model"])][b].append(v)

    out = {"bootstrap_reps": B, "seed": 20271210}

    # ---- (a) cross-region spread at identical type AND identical silicon ----
    print("=" * 74)
    print("(a) NOISE FLOOR: same type, same CPU model, two regions")
    print("=" * 74)
    groups = defaultdict(list)
    for (k, region, cpu), scores in by_type_region.items():
        groups[(k, cpu)].append((region, scores))
    noise = []
    for (k, cpu), entries in sorted(groups.items()):
        if len(entries) < 2:
            continue
        for b in LABEL:
            if b in DISK:
                continue
            vals = [(statistics.median(s[b]), r) for r, s in entries if s.get(b)]
            if len(vals) < 2:
                continue
            ratio = max(vals)[0] / min(vals)[0]
            noise.append((ratio, k[1], cpu.split("@")[0].strip(), b))
    noise.sort(reverse=True)
    pct = [n[0] for n in noise]
    print(f"  {len(pct)} type x CPU x benchmark comparisons across two regions")
    print(f"  median {statistics.median(pct):.3f}x   p90 "
          f"{sorted(pct)[int(0.9*len(pct))]:.3f}x   max {max(pct):.3f}x")
    for r, t, c, b in noise[:5]:
        print(f"    worst: {t:20s} {LABEL[b]:22s} {r:.3f}x  ({c})")
    ded = sorted(n[0] for n in noise
                 if spec[next(k for k in spec if k[1] == n[1])]["family"] != "Burstable")
    print(f"  dedicated tiers only: n={len(ded)}  median "
          f"{statistics.median(ded):.3f}x   p90 {ded[int(0.9*len(ded))]:.3f}x   "
          f"max {max(ded):.3f}x")
    out["noise_floor_dedicated"] = {"n": len(ded), "median": statistics.median(ded),
                                    "p90": ded[int(0.9 * len(ded))], "max": max(ded)}
    out["noise_floor"] = {"n": len(pct), "median": statistics.median(pct),
                          "p90": sorted(pct)[int(0.9 * len(pct))],
                          "max": max(pct),
                          "worst": [{"ratio": r, "type": t, "bench": b}
                                    for r, t, _, b in noise[:5]]}

    # ---- (b) CI on the headline delivered/source ratios ----
    print()
    print("=" * 74)
    print("(b) WORST declaration-equivalent moves, with 95% bootstrap CI")
    print("    (same vCPU, same RAM, same ISA, both dedicated tiers)")
    print("=" * 74)
    vend = silicon_vendor(runs)
    pairs = []
    for s in spec:
        for t in spec:
            if s[0] == t[0] or s not in by_type or t not in by_type:
                continue
            if (spec[s]["vcpus"] == spec[t]["vcpus"]
                    and spec[s]["ram_gb"] == spec[t]["ram_gb"]
                    and spec[s]["arch"] == spec[t]["arch"]
                    and spec[s]["family"] != "Burstable"
                    and spec[t]["family"] != "Burstable"
                    and vend[s] == vend[t]):          # L2: same silicon vendor
                pairs.append((s, t))
    print(f"  L2 pairs: {len(pairs)} ordered, "
          f"{len({frozenset(p) for p in pairs})} unordered")
    out["L2_pairs"] = [f"{s[0]}:{s[1]} -> {t[0]}:{t[1]} ({vend[s]})" for s, t in pairs]
    head = {}
    for b in LABEL:
        if b in DISK:
            continue
        scored = []
        for s, t in pairs:
            if by_type[s].get(b) and by_type[t].get(b):
                scored.append((statistics.median(by_type[t][b])
                               / statistics.median(by_type[s][b]), s, t))
        if not scored:
            continue
        scored.sort()
        worst = scored[0]
        ci = boot_ratio_ci(by_type[worst[2]][b], by_type[worst[1]][b])
        sep = "disjoint from 1.0" if ci[2] < 1.0 or ci[1] > 1.0 else "spans 1.0"
        print(f"  {LABEL[b]:22s} {worst[1][1]:18s} -> {worst[2][1]:18s} "
              f"{ci[0]:.3f} [{ci[1]:.3f}, {ci[2]:.3f}]  {sep}")
        head[b] = {"source": worst[1][1], "target": worst[2][1],
                   "ratio": ci[0], "ci95": [ci[1], ci[2]],
                   "disjoint_from_unity": ci[2] < 1.0 or ci[1] > 1.0,
                   "n_pairs": len(scored),
                   "n_outside": sum(1 for r, _, _ in scored if r < M_LO or r > M_HI),
                   "range": [scored[0][0], scored[-1][0]],
                   "frac_outside_10pct": sum(
                       1 for r, _, _ in scored if r < M_LO or r > M_HI) / len(scored)}
    out["worst_moves"] = head

    # ---- (c) CI on the intra-type silicon split (the floor) ----
    print()
    print("=" * 74)
    print("(c) FLOOR with 95% bootstrap CI: one provider, one type, one price")
    print("=" * 74)
    per_type = defaultdict(list)
    for (k, cpu), scores in by_type_cpu.items():
        per_type[k].append((cpu, scores))
    floor = {}
    for k, entries in sorted(per_type.items()):
        if len(entries) < 2:
            continue
        print(f"\n  {k[0]} {k[1]}  (${spec[k]['price_hr']}/hr, "
              f"{spec[k]['family']})")
        rows = {}
        for b in LABEL:
            vals = [(statistics.median(s[b]), cpu) for cpu, s in entries
                    if s.get(b)]
            if len(vals) < 2:
                continue
            hi, lo = max(vals), min(vals)
            ci = boot_ratio_ci(by_type_cpu[(k, hi[1])][b],
                               by_type_cpu[(k, lo[1])][b])
            flag = "*" if ci[1] > 1.0 else " "
            rows[b] = {"ratio": ci[0], "ci95": [ci[1], ci[2]],
                       "ci_excludes_unity": ci[1] > 1.0,
                       "disk_bound": b in DISK}
            print(f"   {flag} {LABEL[b]:22s} {ci[0]:.3f} "
                  f"[{ci[1]:.3f}, {ci[2]:.3f}]"
                  + ("   (disk-bound)" if b in DISK else ""))
        floor[f"{k[0]}:{k[1]}"] = {"price_hr": spec[k]["price_hr"],
                                   "family": spec[k]["family"],
                                   "cpu_models": [c for c, _ in entries],
                                   "n": {c: len(s[list(s)[0]])
                                         for c, s in entries},
                                   "per_benchmark": rows}
    out["floor"] = floor
    print("\n  * = 95% CI excludes 1.0")

    # ---- (d) ACCEPTANCE CHECK: equivalence test (TOST, Schuirmann 1987) ----
    # A directed migration i -> j on workload b is CERTIFIED EQUIVALENT when the
    # 90% bootstrap interval of phi = median(j)/median(i) lies inside the margin
    # [1/1.1, 1.1] (TOST at alpha = 0.05 <=> 90% CI inside the margin); NOT
    # EQUIVALENT when the interval lies entirely outside; INCONCLUSIVE otherwise.
    # Runs after (a)-(c) so the published numbers above are unchanged.
    LO, HI = M_LO, M_HI
    print()
    print("=" * 74)
    print("(d) ACCEPTANCE CHECK (TOST, 90% CI vs +/-10% margin), L2 migrations")
    print("=" * 74)
    tost = {}
    tot = {"equivalent": 0, "not_equivalent": 0, "inconclusive": 0}
    for b in LABEL:
        if b in DISK:
            continue
        cnt = {"equivalent": 0, "not_equivalent": 0, "inconclusive": 0}
        rows = []
        for s_, t_ in pairs:
            if not (by_type[s_].get(b) and by_type[t_].get(b)):
                continue
            r, lo, hi = boot_ratio_ci(by_type[t_][b], by_type[s_][b], alpha=0.10)
            if LO <= lo and hi <= HI:
                v = "equivalent"
            elif hi < LO or lo > HI:
                v = "not_equivalent"
            else:
                v = "inconclusive"
            cnt[v] += 1
            tot[v] += 1
            rows.append({"move": f"{s_[1]} -> {t_[1]}", "phi": r,
                         "ci90": [lo, hi], "verdict": v})
        tost[b] = {"counts": cnt, "moves": rows}
        print(f"  {LABEL[b]:22s} equivalent {cnt['equivalent']:2d}  "
              f"not equivalent {cnt['not_equivalent']:2d}  "
              f"inconclusive {cnt['inconclusive']:2d}")
    print(f"  TOTAL ({sum(tot.values())} migrations): " + ", ".join(f"{k} {v}" for k, v in tot.items()))
    out["acceptance_check"] = {"margin": [LO, HI], "ci": 0.90, "per_benchmark": tost,
                               "total": tot}

    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "ci.json")
    json.dump(out, open(p, "w"), indent=1)
    print(f"\nwrote {p}")


if __name__ == "__main__":
    main()
