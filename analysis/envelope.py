#!/usr/bin/env python3
"""
Performance variation among nominally equivalent instance types (Sections 3-5).

Offline, Python standard library only. Reads the runs and the frozen price/spec
config, leaves out the two burstable types (t3, e2), and for every declared size
builds the set of types each cloud admits (identical nominal vCPU and RAM). It
reports the max/min variation per set at matching levels L0 and L1 (Table 1) and
the directed cross-provider migration ratios under L1 and L2 (Fig. 2). Writes
results/envelope.json and results/envelope_strat.json.

Usage: python3 analysis/envelope.py data/runs.jsonl data/experiment_config.json
"""
import json
import os
import statistics
import sys
from collections import defaultdict
from itertools import combinations

# Disk-bound axes: medians come from each instance's DEFAULT disk, so
# cross-provider comparison on these two is not fair (prior work, Sec IV-C).
# Equivalence margin, symmetric on the log scale so that a migration and its
# reverse are classified alike (Schuirmann 1987): phi in [1/1.1, 1.1].
M_HI = 1.1
M_LO = 1 / M_HI

DISK_CONFOUNDED = {"io_rand_read_iops", "oltp_postgresql"}

BENCH_LABEL = {
    "cpu_hpc": "CPU (sieve)",
    "memory_bandwidth": "Memory bandwidth",
    "video_compression_h265": "H.265 encode",
    "apache_benchmark": "HTTP serving",
    "onnx_inference": "INT8 image classification",
    "llm_inference": "LLM decode",
    "oltp_postgresql": "PostgreSQL OLTP",
    "io_rand_read_iops": "Random-read I/O",
}

PROVIDER_LABEL = {"aws": "AWS", "azure": "Azure", "gcp": "GCP"}


EXCLUDED_FAMILY = "Burstable"   # CPU-credit tiers (t3, e2) are left out of every analysis


def load(runs_path, cfg_path):
    """Runs and catalogue of the dedicated types only: burstable types deliver
    whatever their CPU credits allow, so their runs are dropped here."""
    cfg = json.load(open(cfg_path))
    spec = {}
    for prov in ("aws", "azure", "gcp"):
        for name, meta in cfg[prov]["instances"].items():
            if meta["family"] == EXCLUDED_FAMILY:
                continue
            spec[(prov, name)] = {
                "vcpus": meta["vcpus"],
                "ram_gb": meta["ram_gb"],
                "family": meta["family"],
                "arch": meta["arch"],
                "price_hr": meta["price_hr"],
            }
    keep = {n for _, n in spec}
    runs = [r for r in (json.loads(l) for l in open(runs_path) if l.strip())
            if r["instance_type"] in keep]
    return runs, spec


def silicon_vendor(runs):
    """type -> silicon vendor, read from the cpu_model recorded on every run.

    Graviton3 (Arm Neoverse-V1, designed by AWS) and Ampere Altra (Arm
    Neoverse-N1) are different vendors and different cores; an earlier,
    unscripted count merged them as "ARM" (27/11/2026). Every type in the
    campaign ran on a single vendor; we assert that rather than assume it."""
    seen = defaultdict(set)
    for r in runs:
        m = r["cpu_model"].lower()
        if "intel" in m or "xeon" in m:
            v = "Intel"
        elif "amd" in m or "epyc" in m:
            v = "AMD"
        elif "neoverse-v1" in m:
            v = "AWS Graviton3"
        elif "neoverse-n1" in m:
            v = "Ampere Altra"
        else:
            raise ValueError(f"unmapped cpu_model: {r['cpu_model']}")
        seen[(r["provider"], r["instance_type"])].add(v)
    for k, vs in seen.items():
        assert len(vs) == 1, f"{k} ran on several vendors: {vs}"
    return {k: next(iter(vs)) for k, vs in seen.items()}


def medians(runs):
    """(provider, type) -> {bench: median}, pooling regions and CPU models,
    which is what a user who asks for a *type* actually gets."""
    acc = defaultdict(lambda: defaultdict(list))
    n = defaultdict(int)
    for r in runs:
        key = (r["provider"], r["instance_type"])
        n[key] += 1
        for b, v in r["scores"].items():
            if v is not None:
                acc[key][b].append(v)
    out = {}
    for key, per_bench in acc.items():
        out[key] = {b: statistics.median(vs) for b, vs in per_bench.items()}
    return out, dict(n)


def cpu_model_medians(runs):
    """(provider, type, cpu_model) -> ({bench: median}, n). For the floor."""
    acc = defaultdict(lambda: defaultdict(list))
    n = defaultdict(int)
    for r in runs:
        key = (r["provider"], r["instance_type"], r["cpu_model"])
        n[key] += 1
        for b, v in r["scores"].items():
            if v is not None:
                acc[key][b].append(v)
    return ({k: {b: statistics.median(vs) for b, vs in d.items()}
             for k, d in acc.items()}, dict(n))


def admissible(spec):
    """source -> {target cloud: [types that the same declaration admits]}"""
    out = defaultdict(lambda: defaultdict(list))
    for src in spec:
        for tgt in spec:
            if src[0] == tgt[0]:
                continue
            if (spec[src]["vcpus"] == spec[tgt]["vcpus"]
                    and spec[src]["ram_gb"] == spec[tgt]["ram_gb"]):
                out[src][tgt[0]].append(tgt)
    return out


def main():
    runs_path, cfg_path = sys.argv[1], sys.argv[2]
    runs, spec = load(runs_path, cfg_path)
    med, nruns = medians(runs)
    adm = admissible(spec)
    cross = [b for b in BENCH_LABEL if b not in DISK_CONFOUNDED]

    report = {"meta": {"runs": len(runs), "types": len(med),
                       "cross_provider_benchmarks": cross,
                       "excluded_disk_bound": sorted(DISK_CONFOUNDED)}}

    # ---------- 1. how wide is the class a declaration admits? ----------
    print("=" * 78)
    print("1. THE DECLARATION-ADMISSIBLE SET  (same nominal vCPU and RAM)")
    print("=" * 78)
    widths = []
    rows = []
    for src in sorted(spec):
        if src not in med:
            continue
        for cloud, tgts in sorted(adm[src].items()):
            tgts = [t for t in tgts if t in med]
            if not tgts:
                continue
            widths.append(len(tgts))
            rows.append((src, cloud, tgts))
            print(f"  {PROVIDER_LABEL[src[0]]:5s} {src[1]:20s} "
                  f"({spec[src]['vcpus']}vCPU/{spec[src]['ram_gb']}GB) "
                  f"-> {PROVIDER_LABEL[cloud]:5s}: {len(tgts)} admissible "
                  f"[{', '.join(t[1] for t in tgts)}]")
    print(f"\n  source->cloud pairs: {len(rows)}; "
          f"admissible-set size min {min(widths)}, median "
          f"{statistics.median(widths):.1f}, max {max(widths)}")
    report["admissible"] = {
        "source_cloud_pairs": len(rows),
        "set_size_min": min(widths),
        "set_size_median": statistics.median(widths),
        "set_size_max": max(widths),
        "sets_with_choice": sum(1 for w in widths if w > 1),
    }

    # ---------- 2. spread INSIDE the admissible set (the exposure) ----------
    print()
    print("=" * 78)
    print("2. EXPOSURE: best vs worst instance the SAME declaration admits")
    print("=" * 78)
    print(f"  {'benchmark':26s} {'n':>4s} {'median':>8s} {'min':>8s} {'max':>8s}"
          f" {'>1.25x':>7s}")
    env = {}
    for b in cross:
        ratios = []
        detail = []
        for src, cloud, tgts in rows:
            vals = [(med[t].get(b), t) for t in tgts if med[t].get(b)]
            if len(vals) < 2:
                continue
            hi = max(vals)
            lo = min(vals)
            ratios.append(hi[0] / lo[0])
            detail.append({"source": f"{src[0]}:{src[1]}", "cloud": cloud,
                           "best": f"{hi[1][1]}", "worst": f"{lo[1][1]}",
                           "ratio": round(hi[0] / lo[0], 3)})
        if not ratios:
            continue
        over = sum(1 for r in ratios if r > 1.25) / len(ratios)
        env[b] = {"n": len(ratios), "median": statistics.median(ratios),
                  "min": min(ratios), "max": max(ratios),
                  "frac_over_1_25": over, "detail": detail}
        print(f"  {BENCH_LABEL[b]:26s} {len(ratios):4d} "
              f"{statistics.median(ratios):7.2f}x {min(ratios):7.2f}x "
              f"{max(ratios):7.2f}x {over*100:6.0f}%")
    report["performance_exposure"] = env

    # ---------- 3. same thing in cost per unit of work ----------
    print()
    print("=" * 78)
    print("3. COST EXPOSURE: $ per unit of work, best vs worst admissible")
    print("=" * 78)
    print(f"  {'benchmark':26s} {'n':>4s} {'median':>8s} {'min':>8s} {'max':>8s}"
          f" {'>1.25x':>7s}")
    cenv = {}
    for b in cross:
        ratios = []
        detail = []
        for src, cloud, tgts in rows:
            vals = []
            for t in tgts:
                s = med[t].get(b)
                if s:
                    vals.append((spec[t]["price_hr"] / s, t))
            if len(vals) < 2:
                continue
            worst = max(vals)   # most expensive per unit of work
            best = min(vals)
            ratios.append(worst[0] / best[0])
            detail.append({"source": f"{src[0]}:{src[1]}", "cloud": cloud,
                           "cheapest": best[1][1], "dearest": worst[1][1],
                           "ratio": round(worst[0] / best[0], 3)})
        if not ratios:
            continue
        over = sum(1 for r in ratios if r > 1.25) / len(ratios)
        cenv[b] = {"n": len(ratios), "median": statistics.median(ratios),
                   "min": min(ratios), "max": max(ratios),
                   "frac_over_1_25": over, "detail": detail}
        print(f"  {BENCH_LABEL[b]:26s} {len(ratios):4d} "
              f"{statistics.median(ratios):7.2f}x {min(ratios):7.2f}x "
              f"{max(ratios):7.2f}x {over*100:6.0f}%")
    report["cost_exposure"] = cenv

    # ---------- 4. the floor: one provider, one type, one price ----------
    print()
    print("=" * 78)
    print("4. FLOOR: same provider, same type, same price, different silicon")
    print("=" * 78)
    cm, cmn = cpu_model_medians(runs)
    by_type = defaultdict(list)
    for (prov, typ, cpu), scores in cm.items():
        by_type[(prov, typ)].append((cpu, scores, cmn[(prov, typ, cpu)]))
    floor = {}
    for key, entries in sorted(by_type.items()):
        if len(entries) < 2:
            continue
        print(f"\n  {PROVIDER_LABEL[key[0]]} {key[1]}  "
              f"(${spec[key]['price_hr']}/hr, {len(entries)} CPU models)")
        per_bench = {}
        for cpu, scores, n in entries:
            print(f"    n={n:3d}  {cpu}")
        for b in BENCH_LABEL:
            vals = [(s.get(b), cpu) for cpu, s, _ in entries if s.get(b)]
            if len(vals) < 2:
                continue
            hi, lo = max(vals), min(vals)
            per_bench[b] = round(hi[0] / lo[0], 4)
        if per_bench:
            worst = max(per_bench.items(), key=lambda kv: kv[1])
            print(f"    widest gap: {BENCH_LABEL[worst[0]]} "
                  f"{worst[1]:.2f}x; all axes: "
                  + ", ".join(f"{BENCH_LABEL[b]} {v:.2f}x"
                              for b, v in sorted(per_bench.items(),
                                                 key=lambda kv: -kv[1])))
        floor[f"{key[0]}:{key[1]}"] = {
            "price_hr": spec[key]["price_hr"],
            "cpu_models": [{"cpu": c, "n": n} for c, _, n in entries],
            "ratios": per_bench,
        }
    report["floor"] = floor

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "envelope.json")
    with open(out, "w") as f:
        json.dump(report, f, indent=1, sort_keys=False)
    print(f"\nwrote {out}")




# ===========================================================================
# Stratified envelope: the spread above mixes ARM with x86 and burstable with
# dedicated tiers. A reviewer will say no engineer would confuse those. So we
# narrow the admissible set step by step and report what survives.
# ===========================================================================
def stratified(runs_path, cfg_path):
    runs, spec = load(runs_path, cfg_path)
    med, _ = medians(runs)
    cross = [b for b in BENCH_LABEL if b not in DISK_CONFOUNDED]
    BURST = {"Burstable"}

    strata = {
        "L0 label only (vCPU+RAM)":
            lambda s, t: True,
        "L1 + same ISA":
            lambda s, t: spec[t]["arch"] == spec[s]["arch"],
    }

    print()
    print("=" * 78)
    print("5. STRATIFIED EXPOSURE (performance; best/worst inside the set)")
    print("=" * 78)
    out = {}
    for label, pred in strata.items():
        sets = []
        for src in spec:
            if src not in med or spec[src]["family"] in BURST and "dedicated" in label:
                pass
            if src not in med:
                continue
            for cloud in ("aws", "azure", "gcp"):
                if cloud == src[0]:
                    continue
                tgts = [t for t in spec
                        if t[0] == cloud and t in med
                        and spec[t]["vcpus"] == spec[src]["vcpus"]
                        and spec[t]["ram_gb"] == spec[src]["ram_gb"]
                        and pred(src, t)]
                if len(tgts) >= 2:
                    sets.append((src, cloud, tgts))
        # one entry per DISTINCT target set: the envelope is a property of the
        # set, and several sources of the same shape resolve to the same set
        uniq = {}
        for src, cloud, tgts in sets:
            uniq.setdefault((cloud, frozenset(tgts)), (src, cloud, tgts))
        n_src = len(sets)
        sets = list(uniq.values())
        print(f"\n  {label}  -- {len(sets)} distinct target sets with >1 option "
              f"(reached from {n_src} source->cloud resolutions)")
        per = {}
        for b in cross:
            rs = []
            for src, cloud, tgts in sets:
                vals = [med[t][b] for t in tgts if med[t].get(b)]
                if len(vals) >= 2:
                    rs.append(max(vals) / min(vals))
            if rs:
                per[b] = {"n": len(rs), "median": statistics.median(rs),
                          "min": min(rs), "max": max(rs)}
                print(f"    {BENCH_LABEL[b]:26s} n={len(rs):3d} "
                      f"median {statistics.median(rs):5.2f}x  "
                      f"range {min(rs):5.2f}-{max(rs):5.2f}x")
        out[label] = {"distinct_sets": len(sets), "source_resolutions": n_src,
                      "set_sizes": sorted(len(t) for _, _, t in sets),
                      "per_benchmark": per}
    return out


def delivered_vs_source(runs_path, cfg_path, same_vendor=False):
    """Strictest reading: same ISA, dedicated tier, same RAM/vCPU. If you keep
    the label and cross the cloud, what fraction of the source's throughput
    does the target deliver?"""
    runs, spec = load(runs_path, cfg_path)
    med, _ = medians(runs)
    vend = silicon_vendor(runs)
    cross = [b for b in BENCH_LABEL if b not in DISK_CONFOUNDED]
    print()
    print("=" * 78)
    print("6. DELIVERED / SOURCE under the strictest equivalence"
          + ("  [L2: + same silicon vendor]" if same_vendor else "  [L1]"))
    print("   (same vCPU, same RAM, same ISA; dedicated types only)")
    print("=" * 78)
    pairs = []
    for s in spec:
        for t in spec:
            if s[0] == t[0] or s not in med or t not in med:
                continue
            if (spec[s]["vcpus"] == spec[t]["vcpus"]
                    and spec[s]["ram_gb"] == spec[t]["ram_gb"]
                    and spec[s]["arch"] == spec[t]["arch"]
                    and spec[s]["family"] != "Burstable"
                    and spec[t]["family"] != "Burstable"
                    and (not same_vendor or vend[s] == vend[t])):
                pairs.append((s, t))
    print(f"  {len(pairs)} ordered pairs "
          f"({len({frozenset(p) for p in pairs})} unordered)")
    res = {}
    for b in cross:
        rs = [(med[t][b] / med[s][b], s, t)
              for s, t in pairs if med[s].get(b) and med[t].get(b)]
        if not rs:
            continue
        vals = [r[0] for r in rs]
        outside = sum(1 for v in vals if v < M_LO or v > M_HI) / len(vals)
        worst = min(rs, key=lambda r: r[0])
        res[b] = {"moves": [{"phi": r[0], "source": f"{r[1][0]}:{r[1][1]}",
                             "target": f"{r[2][0]}:{r[2][1]}"} for r in rs],
                  "n": len(vals), "n_outside": sum(1 for v in vals if v < M_LO or v > M_HI),
                  "median": statistics.median(vals),
                  "min": min(vals), "max": max(vals),
                  "frac_outside_10pct": outside,
                  "worst_pair": f"{worst[1][1]} -> {worst[2][1]}"}
        print(f"  {BENCH_LABEL[b]:26s} n={len(vals):3d} median "
              f"{statistics.median(vals):5.2f}  range {min(vals):5.2f}-"
              f"{max(vals):5.2f}  outside +/-10%: {outside*100:3.0f}%  "
              f"worst {worst[1][1]}->{worst[2][1]} ({worst[0]:.2f})")
    return {"pairs": len(pairs), "same_vendor": same_vendor,
            "vendors": {f"{k[0]}:{k[1]}": v for k, v in sorted(vend.items())},
            "per_benchmark": res}


def per_set(runs_path, cfg_path):
    """Table 2: every DISTINCT admissible set reachable from another cloud,
    with its L0 members and its L1 members (same ISA as the source). At L1
    each set reduces to the x86 types of that shape."""
    runs, spec = load(runs_path, cfg_path)
    med, _ = medians(runs)
    cross = [b for b in BENCH_LABEL if b not in DISK_CONFOUNDED]
    reach = {(t[0], spec[t]["vcpus"], spec[t]["ram_gb"]) for t in spec
             if any(s[0] != t[0] and spec[s]["vcpus"] == spec[t]["vcpus"]
                    and spec[s]["ram_gb"] == spec[t]["ram_gb"] for s in spec)}
    rows = []
    print()
    print("=" * 78)
    print("7. PER-SET VARIATION (Table 1): L0 -> L1")
    print("=" * 78)
    for cloud, v, m in sorted(reach):
        l0 = [t for t in spec if t in med and (t[0], spec[t]["vcpus"], spec[t]["ram_gb"]) == (cloud, v, m)]
        if len(l0) < 2:
            continue
        l3 = [t for t in l0 if spec[t]["arch"] == "x86_64"]
        cell = {}
        for b in cross:
            r0 = [med[t][b] for t in l0 if med[t].get(b)]
            r3 = [med[t][b] for t in l3 if med[t].get(b)]
            cell[b] = {"L0": max(r0) / min(r0),
                       "L1": (max(r3) / min(r3)) if len(r3) >= 2 else None}
        rows.append({"cloud": cloud, "vcpus": v, "ram_gb": m,
                     "L0_members": [t[1] for t in l0], "L1_members": [t[1] for t in l3],
                     "ratios": cell})
        print(f"  {cloud} {v}v/{m}G  L0 {[t[1] for t in l0]}  L1 {[t[1] for t in l3]}")
        print("    " + "  ".join(f"{BENCH_LABEL[b][:6]} {c['L0']:.2f}->{c['L1']:.2f}"
                                for b, c in cell.items()))
    return rows


def strat_main(runs_path, cfg_path):
    out = {"per_set": per_set(runs_path, cfg_path),
           "stratified": stratified(runs_path, cfg_path),
           "delivered_vs_source_L1": delivered_vs_source(runs_path, cfg_path, False),
           "delivered_vs_source_L2": delivered_vs_source(runs_path, cfg_path, True)}
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "envelope_strat.json")
    json.dump(out, open(p, "w"), indent=1)
    print(f"\nwrote {p}")


if __name__ == "__main__":
    main()
    strat_main(sys.argv[1], sys.argv[2])
