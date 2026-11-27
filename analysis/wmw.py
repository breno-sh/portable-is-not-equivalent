#!/usr/bin/env python3
"""Exact two-sided Wilcoxon-Mann-Whitney test between the two processor models
of a mixed pool (Table 2, column p). Standard library only.

Enumerates every way of assigning the minority model's runs to positions in the
pooled ranking (ties get mid-ranks), so the p-value is exact, not asymptotic.

Usage: python3 analysis/wmw.py data/runs.jsonl [instance_type]
       (default instance type: Standard_D2s_v5)
"""
import itertools
import json
import os
import sys
from collections import defaultdict


def exact_wmw(a, b):
    """Two-sided exact p for the rank-sum of b among a+b."""
    pooled = sorted(a + b)
    rank = {}
    i = 0
    while i < len(pooled):
        j = i
        while j + 1 < len(pooled) and pooled[j + 1] == pooled[i]:
            j += 1
        rank[pooled[i]] = (i + j) / 2 + 1
        i = j + 1
    ranks = [rank[v] for v in a + b]
    k, n = len(b), len(a) + len(b)
    mean = k * (n + 1) / 2
    obs = abs(sum(rank[v] for v in b) - mean)
    hit = tot = 0
    for comb in itertools.combinations(range(n), k):
        tot += 1
        hit += abs(sum(ranks[c] for c in comb) - mean) >= obs - 1e-9
    return hit / tot


def main():
    runs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
    itype = sys.argv[2] if len(sys.argv) > 2 else "Standard_D2s_v5"
    by = defaultdict(lambda: defaultdict(list))
    for r in runs:
        if r["instance_type"] == itype:
            for b, v in r["scores"].items():
                if v is not None:
                    by[b][r["cpu_model"]].append(v)
    out = {}
    for b in sorted(by):
        models = sorted(by[b], key=lambda m: len(by[b][m]), reverse=True)
        major, minor = by[b][models[0]], by[b][models[1]]
        p = exact_wmw(major, minor)
        out[b] = {"n": [len(major), len(minor)], "p": p}
        print(f"{b:24s} n={len(major)}/{len(minor)}  p={p:.5f}")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "wmw.json")
    json.dump({"instance_type": itype, "models": models, "per_benchmark": out}, open(path, "w"), indent=1)


if __name__ == "__main__":
    main()
