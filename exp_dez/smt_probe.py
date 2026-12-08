#!/usr/bin/env python3
"""SMT probe (05/12/2026): July's n2 cpu_hpc (695) vs April/December (1157). If one sysbench thread today
gives ~695, July's two vCPUs behaved like one hardware thread. Same command as the suite's cpu_hpc
(sysbench cpu --cpu-max-prime=20000), run inside the July image, 1 and 2 threads alternated, 3 reps each.
Usage: python3 smt_probe.py --confirm-create --gcp-project P --gcp-account A"""
import argparse, importlib.util, json, os, re, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m", os.path.join(HERE, "http_ext_multi.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.SERVER_MIN = 45
SB = "sudo docker run --rm --entrypoint sysbench " + m.FIND_IMG + " cpu --threads=THREADS --cpu-max-prime=20000 --time=30 run"  # no .format: it would collapse docker's {{ }}

ap = argparse.ArgumentParser(); ap.add_argument("--confirm-create", action="store_true")
ap.add_argument("--gcp-project"); ap.add_argument("--gcp-account"); ap.add_argument("--gcp-zone", default="us-east1-b")
ap.add_argument("--type", default="n2-standard-2")
a = ap.parse_args()
if not a.confirm_create:
    sys.exit("refusing without --confirm-create")
a.dry_run = False
g = m.GCP(a)
h = g.launch(a.type, "server")
m.log(f"server {h['id']}")
rec = {"type": a.type, "server": h["id"], "runs": []}
try:
    sv = m.ssh(h["pub"], False)
    cpu = json.loads(m.sh(sv, m.CPU_CMD).strip())
    rec.update(cpu={k: v for k, v in cpu.items() if k != "flags"},
               topology=m.sh(sv, "lscpu -e=CPU,CORE,SOCKET; grep -E 'siblings|cpu cores' /proc/cpuinfo | sort -u").strip(),
               steal_before=m.sh(sv, "head -1 /proc/stat").strip())
    for rep in range(3):
        for t in (1, 2):
            o = m.sh(sv, SB.replace("THREADS", str(t)), t=120)
            rec.setdefault("raw", []).append(o[-600:])
            x = re.search(r"events per second:\s+([0-9.]+)", o)
            rec["runs"].append({"threads": t, "rep": rep, "eps": float(x.group(1)) if x else None})
            m.log(f"threads={t} rep={rep}: {rec['runs'][-1]['eps']}")
    rec["steal_after"] = m.sh(sv, "head -1 /proc/stat").strip()
finally:
    g.kill(h)
    m.log(f"SWEEP {json.dumps(g.sweep())}")
out = os.path.join(HERE, "smt_probe.json"); json.dump(rec, open(out, "w"), indent=1)
one = [r["eps"] for r in rec["runs"] if r["threads"] == 1 and r["eps"]]; two = [r["eps"] for r in rec["runs"] if r["threads"] == 2 and r["eps"]]
if one and two:
    import statistics as s
    m.log(f"1 thread median {s.median(one):.1f} | 2 threads median {s.median(two):.1f} | 2/1 = {s.median(two)/s.median(one):.2f} | July 2-thread 695, April 1157")
