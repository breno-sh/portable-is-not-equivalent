#!/usr/bin/env python3
"""
Baseline vs test-driven target selection for cross-cloud migration.

For every source type s and every other provider P, and for every workload
profile (each of the six workloads alone, and all six together), pick a
target type in P under three policies:

  nominal   : what a size-resolving broker does. Among P's types with the same
              vCPU count, the same instruction set (an x86 image does not run
              on ARM) and the smallest memory >= the source's, the cheapest.
  like      : like-for-like. Same vCPU, same memory, same ISA, same vendor;
              cheapest. May not exist.
  point     : the cheapest candidate whose POINT estimate (ratio of medians on
              the selection half) is >= 1/1.1 on every workload of the profile:
              selection from a measured table, without inference.
  tested    : among P's types with the same vCPU, the same instruction set and
              memory >= the source's, the cheapest one ACCEPTED by the test on
              that profile. (SEL_ANYISA=1 lets it cross instruction sets.)

Acceptance (non-inferiority, one-sided TOST at alpha = 0.05): the lower limit
of the 90% bootstrap CI of phi = median(target)/median(source) is >= 1/1.1, on
every workload of the profile. A faster target is acceptable; a slower one is
not. The two-sided equivalence variant is also reported.

Selection and evaluation use disjoint halves of the runs (stratified by type,
region and recorded processor), repeated over R random splits, so the tested policy is not graded
on the data it was chosen with. An in-sample pass on all runs is also printed.

Offline, stdlib only. Usage: python3 choose_target.py <runs.jsonl> <config.json>
"""
import json, os, random, statistics, sys
from collections import defaultdict

SEED = 20271210
B = int(os.environ.get("SEL_B", 2000))     # bootstrap reps per CI
R = int(os.environ.get("SEL_R", 20))       # random half/half splits
MARGIN = float(os.environ.get("SEL_MARGIN", 1.1))
M_LO, M_HI = 1 / MARGIN, MARGIN
NSEL = int(os.environ.get("SEL_NSEL", 0))   # runs per type used to choose (0 = half)
MODES = os.environ.get("SEL_MODES", "noninf,equiv").split(",")
WL = ["cpu_hpc", "memory_bandwidth", "video_compression_h265",
      "apache_benchmark", "onnx_inference", "llm_inference"]
SHORT = {"cpu_hpc": "CPU", "memory_bandwidth": "Mem", "video_compression_h265": "H.265",
         "apache_benchmark": "HTTP", "onnx_inference": "INT8", "llm_inference": "LLM"}


def vendor(m):
    m = m.lower()
    return ("Intel" if ("intel" in m or "xeon" in m) else "AMD" if ("amd" in m or "epyc" in m)
            else "Graviton3" if "neoverse-v1" in m else "Altra" if "neoverse-n1" in m else "?")


def ci90(a, b, rng, reps=B):
    """phi = median(a)/median(b); percentile 90% CI."""
    rs = []
    for _ in range(reps):
        ra = [a[rng.randrange(len(a))] for _ in a]
        rb = [b[rng.randrange(len(b))] for _ in b]
        rs.append(statistics.median(ra) / statistics.median(rb))
    rs.sort()
    return (statistics.median(a) / statistics.median(b),
            rs[int(0.05 * len(rs))], rs[int(0.95 * len(rs)) - 1])


def accept(tgt, src, prof, rng, mode, pr=1.0):
    """mode 'noninf': performance floor; 'equiv': two-sided; 'cost': cost per
    unit of work may rise by at most the margin, i.e. phi >= (price ratio)/1.1."""
    floor = M_LO * (pr if mode == "cost" else 1.0)
    for b in prof:
        _, lo, hi = ci90(tgt[b], src[b], rng)
        if lo < floor or (mode == "equiv" and hi > M_HI):
            return False
    return True


def main():
    runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
    cfg = json.load(open(sys.argv[2]))
    spec = {}
    for p in ("aws", "azure", "gcp"):
        for n, m in cfg[p]["instances"].items():
            if m["family"] != "Burstable":
                spec[(p, n)] = dict(m)
    runs = [r for r in runs if (r["provider"], r["instance_type"]) in spec]
    for r in runs:
        spec[(r["provider"], r["instance_type"])]["vendor"] = vendor(r["cpu_model"])
    strata = defaultdict(list)
    for r in runs:
        strata[(r["provider"], r["instance_type"], r["region"], r["cpu_model"])].append(r)

    def scores(rs):
        d = defaultdict(lambda: defaultdict(list))
        for r in rs:
            for b in WL:
                if r["scores"].get(b) is not None:
                    d[(r["provider"], r["instance_type"])][b].append(r["scores"][b])
        return d

    NOHTTP = [b for b in WL if b != "apache_benchmark"]
    profiles = [[b] for b in WL] + [WL, NOHTTP]
    pname = lambda pr: SHORT[pr[0]] if len(pr) == 1 else ("all six" if len(pr) == 6 else "five, no HTTP")

    ANYISA = os.environ.get("SEL_ANYISA") == "1"

    def candidates(s, P, anyisa=False):
        return [t for t in spec if t[0] == P and spec[t]["vcpus"] == spec[s]["vcpus"]
                and spec[t]["ram_gb"] >= spec[s]["ram_gb"]
                and (anyisa or spec[t]["arch"] == spec[s]["arch"])]

    def pick_nominal(s, P):
        c = candidates(s, P)
        mr = min(spec[t]["ram_gb"] for t in c)
        return min((t for t in c if spec[t]["ram_gb"] == mr), key=lambda t: spec[t]["price_hr"])

    def pick_like(s, P):
        c = [t for t in candidates(s, P) if spec[t]["ram_gb"] == spec[s]["ram_gb"]
             and spec[t]["arch"] == spec[s]["arch"] and spec[t]["vendor"] == spec[s]["vendor"]]
        return min(c, key=lambda t: spec[t]["price_hr"]) if c else None

    PR = lambda t, s: spec[t]["price_hr"] / spec[s]["price_hr"]

    def pick_point(s, P, prof, sel, mode="noninf"):
        for t in sorted(candidates(s, P, ANYISA), key=lambda t: spec[t]["price_hr"]):
            fl = M_LO * (PR(t, s) if mode == "cost" else 1.0)
            if all(statistics.median(sel[t][b]) / statistics.median(sel[s][b]) >= fl for b in prof):
                return t
        return None

    def pick_tested(s, P, prof, sel, rng, mode):
        for t in sorted(candidates(s, P, ANYISA), key=lambda t: spec[t]["price_hr"]):
            if accept(sel[t], sel[s], prof, rng, mode, PR(t, s)):
                return t
        return None

    tasks = [(s, P) for s in spec for P in ("aws", "azure", "gcp") if P != s[0]]
    out = {"seed": SEED, "B": B, "R": R, "margin": [M_LO, M_HI], "n_tasks": len(tasks)}

    for mode in MODES:
        agg = {pname(pr): defaultdict(list) for pr in profiles}
        for rep in range(R):
            rng = random.Random(SEED + rep)
            sel_r, ev_r = [], []
            if NSEL:
                # small-budget variant: NSEL runs per type to choose, the rest to grade
                bytype = defaultdict(list)
                for r in runs:
                    bytype[(r["provider"], r["instance_type"])].append(r)
                for k, rs in bytype.items():
                    rs = rs[:]; rng.shuffle(rs)
                    sel_r += rs[:NSEL]; ev_r += rs[NSEL:]
            else:
                for k, rs in strata.items():
                    rs = rs[:]; rng.shuffle(rs); h = len(rs) // 2
                    sel_r += rs[:h]; ev_r += rs[h:]
            sel, ev = scores(sel_r), scores(ev_r)
            for pr in profiles:
                a = agg[pname(pr)]
                n0 = {pol: len(a[pol + "_pass"]) for pol in ("nominal", "like", "point", "tested")}
                for s, P in tasks:
                    picks = {}
                    for pol in ("nominal", "like", "point", "tested"):
                        t = (pick_nominal(s, P) if pol == "nominal" else
                             pick_like(s, P) if pol == "like" else
                             pick_point(s, P, pr, sel, mode) if pol == "point" else
                             pick_tested(s, P, pr, sel, rng, mode))
                        picks[pol] = t
                        if t is None:
                            a[pol + "_none"].append(1); continue
                        a[pol + "_none"].append(0)
                        a[pol + "_pass"].append(1 if accept(ev[t], ev[s], pr, rng, mode, PR(t, s)) else 0)
                        # lax criterion: point estimate on the held-out half
                        a[pol + "_passpt"].append(1 if all(statistics.median(ev[t][b]) / statistics.median(ev[s][b]) >= M_LO * (PR(t, s) if mode == "cost" else 1.0) for b in pr) else 0)
                        a[pol + "_price"].append(spec[t]["price_hr"] / spec[s]["price_hr"])
                        # cost per unit of work, geometric mean over the profile (eval half)
                        g = 1.0
                        for b in pr:
                            g *= (spec[t]["price_hr"] / statistics.median(ev[t][b])) / (
                                spec[s]["price_hr"] / statistics.median(ev[s][b]))
                        a[pol + "_cpw"].append(g ** (1 / len(pr)))
                        # worst workload of the profile on the held-out half
                        a[pol + "_worst"].append(min(statistics.median(ev[t][b]) / statistics.median(ev[s][b]) for b in pr))
                    if picks["tested"] is not None:
                        tn, tt = picks["nominal"], picks["tested"]
                        a["same_pick"].append(1 if tn == tt else 0)
                        cn = cw = 1.0
                        for b in pr:
                            cn *= spec[tn]["price_hr"] / statistics.median(ev[tn][b])
                            cw *= spec[tt]["price_hr"] / statistics.median(ev[tt][b])
                        a["paired_cpw_tested_over_nominal"].append((cw / cn) ** (1 / len(pr)))
                for pol in ("nominal", "like", "point", "tested"):
                    new = a[pol + "_pass"][n0[pol]:]
                    if new:
                        a[pol + "_split_rate"].append(sum(new) / len(new))
            print(f"[{mode}] split {rep+1}/{R} done", file=sys.stderr)
        res = {}
        print("=" * 92)
        print(f"MODE {mode}: {len(tasks)} (source, target-provider) tasks x {R} splits; "
              "pass = accepted on the held-out half")
        print(f"{'profile':9s} | {'policy':8s} | {'found':>6s} | {'pass(held-out)':>14s} | "
              f"{'price vs src':>12s} | {'cost/work vs src':>16s}")
        for pr in profiles:
            a = agg[pname(pr)]; res[pname(pr)] = {}
            for pol in ("nominal", "like", "point", "tested"):
                found = 1 - statistics.mean(a[pol + "_none"])
                pas = statistics.mean(a[pol + "_pass"]) if a[pol + "_pass"] else float("nan")
                pr_ = statistics.median(a[pol + "_price"]) if a[pol + "_price"] else float("nan")
                cw = statistics.median(a[pol + "_cpw"]) if a[pol + "_cpw"] else float("nan")
                wo = statistics.median(a[pol + "_worst"]) if a[pol + "_worst"] else float("nan")
                sr = sorted(a[pol + "_split_rate"]) or [float("nan")]
                spread = (sr[0], sr[-1])
                ppt = statistics.mean(a[pol + "_passpt"]) if a[pol + "_passpt"] else float("nan")
                res[pname(pr)][pol] = {"found": found, "pass": pas, "pass_point": ppt, "pass_split_min_max": spread, "n_eval": len(a[pol + "_pass"]), "price_med": pr_, "cpw_med": cw, "worst_med": wo}
                print(f"{pname(pr):9s} | {pol:8s} | {found:6.0%} | {pas:6.0%} pt {ppt:4.0%} | {pr_:12.3f} | {cw:16.3f} | worst wl {wo:.3f} | splits {spread[0]:.0%}-{spread[1]:.0%}")
            if a["paired_cpw_tested_over_nominal"]:
                pc = sorted(a["paired_cpw_tested_over_nominal"])
                res[pname(pr)]["paired"] = {"same_pick": statistics.mean(a["same_pick"]),
                    "cpw_tested_over_nominal_med": statistics.median(pc),
                    "p10": pc[int(0.1*len(pc))], "p90": pc[int(0.9*len(pc))]}
                print(f"{'':9s}   paired (tasks with a tested pick): same pick {statistics.mean(a['same_pick']):.0%}, "
                      f"cost/work tested/nominal median {statistics.median(pc):.3f} [p10 {pc[int(0.1*len(pc))]:.3f}, p90 {pc[int(0.9*len(pc))]:.3f}]")
        out[mode] = res

    if NSEL:
        json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"choose_m{MARGIN:g}_n{NSEL}.json"), "w"), indent=1)
        return
    # A/A check: a type against itself (two disjoint subsamples of n runs each,
    # stratified). The test should accept; the rate is its power at that n.
    print("=" * 92); print("A/A CHECK: each type vs itself, all six workloads, non-inferiority")
    aa = {}
    for n in (5, 10, 15):
        hits = []
        for rep in range(R):
            rng = random.Random(SEED + 1000 + rep)
            for k in spec:
                rs = [r for r in runs if (r["provider"], r["instance_type"]) == k]
                rng.shuffle(rs)
                if len(rs) < 2 * n:
                    continue
                x, y = scores(rs[:n])[k], scores(rs[n:2 * n])[k]
                hits.append(1 if accept(y, x, WL, rng, "noninf") else 0)
        aa[n] = statistics.mean(hits)
        print(f"  n = {n:2d} runs per side: accepted {aa[n]:.0%} of {len(hits)} type-splits")
    out["aa_check"] = aa

    # in-sample listing, non-inferiority, all six
    rng = random.Random(SEED); full = scores(runs)
    print("=" * 92); print("IN-SAMPLE picks (all runs), non-inferiority, profile = all six")
    rows = []
    for s, P in tasks:
        n = pick_nominal(s, P); t = pick_tested(s, P, WL, full, rng, "noninf")
        npass = accept(full[n], full[s], WL, rng, "noninf")
        rows.append({"source": s[1], "provider": P, "nominal": n[1], "nominal_pass": npass,
                     "tested": t[1] if t else None})
        print(f"  {s[1]:18s} -> {P:5s}  nominal {n[1]:18s} {'PASS' if npass else 'fail'}   "
              f"tested {t[1] if t else '(none)'}")
    out["in_sample_all_six"] = rows
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"choose_m{MARGIN:g}{'_anyisa' if ANYISA else ''}{'_n%d' % NSEL if NSEL else ''}{'_' + os.environ['SEL_TAG'] if os.environ.get('SEL_TAG') else ''}.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
