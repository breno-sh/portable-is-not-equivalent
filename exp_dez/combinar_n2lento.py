"""Combined slow-source set (05/12): main campaign rows (GCP only in the slow host mode, sysbench 1t < 800)
+ the extra n2-standard-2 run rows that landed in the slow mode. Writes http_ext_n2lento_comb.jsonl."""
import json, os
H = os.path.dirname(os.path.abspath(__file__))
rows = [json.loads(l) for l in open(f"{H}/http_ext_multi.jsonl")]
rows = [r for r in rows if r["cloud"] != "gcp" or r["sysbench_1t_eps"] < 800]
extra = [json.loads(l) for f in ("http_ext_n2lento.jsonl", "hunt_smoke.jsonl", "http_ext_n2lento_hunt.jsonl")
         for l in open(f"{H}/{f}")]   # extra run + hunter (smoke and main); hunter rows: boot disk 30 GB (2) or 10 GB (1)
rows += [r for r in extra if r.get("n2_mode") == "slow"]
with open(f"{H}/http_ext_n2lento_comb.jsonl", "w") as f:
    for r in rows:
        f.write(json.dumps(r) + "\n")
print({t: sum(1 for r in rows if r["type"] == t) for t in sorted({r["type"] for r in rows})},
      "extra fast/slow:", sum(r.get("n2_mode") == "fast" for r in extra), sum(r.get("n2_mode") == "slow" for r in extra))
