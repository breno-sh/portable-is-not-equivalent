#!/usr/bin/env python3
"""Converts the November per-run JSONs (exp_nov/nov/<type>/...) to the
runs.jsonl record format of data/runs.jsonl. Region label aws_us_east_1_nov.
Usage: python3 nov_to_jsonl.py > ../data/runs_nov.jsonl"""
import glob, json, os
H = os.path.dirname(os.path.abspath(__file__))
for f in sorted(glob.glob(f"{H}/nov/**/*.json", recursive=True) + glob.glob(f"{H}/nov2/**/*.json", recursive=True)):
    if "metadata" in os.path.basename(f): continue
    try:
        d = json.load(open(f))
    except Exception:
        continue
    if "benchmark_results" not in d: continue
    si = d.get("system_info", {})
    it = os.path.basename(f).split("-run")[0]
    rec = {"provider": "aws", "region": "aws_us_east_1_nov", "instance_type": it,
           "cpu_model": si.get("cpu_model", ""), "isa_flags": si.get("cpu_isa_flags", []),
           "kernel": si.get("kernel_version", ""), "start_time": d["metadata"].get("start_time"),
           "suite_manifest_sha256": None,
           "scores": {b["test"]: (b["score"] if b.get("status") == "success" else None) for b in d["benchmark_results"]}}
    print(json.dumps(rec))
