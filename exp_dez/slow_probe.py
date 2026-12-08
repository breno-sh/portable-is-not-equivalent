#!/usr/bin/env python3
"""Slow-host probe (05/12/2026): is the n2 "slow mode" (sysbench 1 thread ~444 vs ~1105) a noisy neighbour,
a lower clock, or a CPU cap? Boots n2-highcpu-2 (9/9 slow in today's campaign) until one lands in the slow
mode (max 4 VMs). On every VM: a quick sysbench + a chunk-timing test. On the slow VM, also:
  - sysbench cpu 1 and 2 threads, alternated, 5 rounds over ~4 min (a neighbour would make it drift)
  - /proc/stat steal per round
  - sysbench memory, same command as the suite (threads = nproc, 100G, 20 s instead of 60)
  - chunk timing: a fixed tiny Python loop timed 200k times with perf_counter_ns. A lower clock makes every
    chunk uniformly slower; a duty-cycle cap or preemption shows as a tail of long gaps (ms).
Own label value (aina2027-probe) so it never touches the running campaign's instances, and vice versa.
Usage: python3 slow_probe.py --confirm-create --gcp-project P --gcp-account A"""
import argparse, importlib.util, json, os, re, statistics as st, sys
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m", os.path.join(HERE, "http_ext_multi.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.SERVER_MIN = 40
m.LABEL_V = "aina2027-probe"
IMG = m.FIND_IMG
SB = "sudo docker run --rm --entrypoint sysbench " + IMG + " cpu --threads=THREADS --cpu-max-prime=20000 --time=SECS run"
MEM = "sudo docker run --rm --entrypoint sysbench " + IMG + " memory --threads=$(nproc) --memory-total-size=100G --time=20 run"
CHUNK = r"""python3 - <<'P'
import time, json
ns = time.perf_counter_ns
d = []
for _ in range(200000):
    t = ns()
    x = 0
    for i in range(200):
        x += i
    d.append(ns() - t)
d.sort(); n = len(d)
print('CHUNK ' + json.dumps({'p01_us': d[n//100]/1e3, 'p50_us': d[n//2]/1e3, 'p99_us': d[99*n//100]/1e3,
      'p999_us': d[999*n//1000]/1e3, 'max_us': d[-1]/1e3, 'over_1ms': sum(1 for v in d if v > 1e6),
      'total_s': sum(d)/1e9}))
P"""


def eps(o):
    x = re.search(r"events per second:\s+([0-9.]+)", o); return float(x.group(1)) if x else None


def chunk(sv):
    x = re.search(r"CHUNK (\{.*\})", m.sh(sv, CHUNK, t=300)); return json.loads(x.group(1)) if x else None


ap = argparse.ArgumentParser(); ap.add_argument("--confirm-create", action="store_true")
ap.add_argument("--gcp-project"); ap.add_argument("--gcp-account"); ap.add_argument("--gcp-zone", default="us-east1-b")
ap.add_argument("--type", default="n2-highcpu-2"); ap.add_argument("--max-vms", type=int, default=4)
a = ap.parse_args()
if not a.confirm_create:
    sys.exit("refusing without --confirm-create")
a.dry_run = False
g = m.GCP(a)
out = {"type": a.type, "vms": []}
try:
    for k in range(a.max_vms):
        h = g.launch(a.type, "server"); m.log(f"vm{k} {h['id']}")
        try:
            sv = m.ssh(h["pub"], False)
            cpu = json.loads(m.sh(sv, m.CPU_CMD).strip())
            q = eps(m.sh(sv, SB.replace("THREADS", "1").replace("SECS", "10"), t=120))
            rec = {"vm": h["id"], "cpu": {k2: v for k2, v in cpu.items() if k2 != "flags"}, "quick_1t": q,
                   "mode": "slow" if (q or 9999) < 800 else "fast", "chunk": chunk(sv)}
            m.log(f"vm{k}: quick 1t={q} mode={rec['mode']} chunk={rec['chunk']}")
            if rec["mode"] == "slow":
                rec["rounds"] = []
                for r in range(5):
                    s0 = m.sh(sv, "head -1 /proc/stat").strip()
                    e1 = eps(m.sh(sv, SB.replace("THREADS", "1").replace("SECS", "20"), t=120))
                    e2 = eps(m.sh(sv, SB.replace("THREADS", "2").replace("SECS", "20"), t=120))
                    s1 = m.sh(sv, "head -1 /proc/stat").strip()
                    (st0, t0), (st1, t1) = m.steal(s0), m.steal(s1)
                    rec["rounds"].append({"1t": e1, "2t": e2, "steal_pct": round(100 * (st1 - st0) / max(1, t1 - t0), 2)})
                    m.log(f"vm{k} round {r}: 1t={e1} 2t={e2} steal={rec['rounds'][-1]['steal_pct']}%")
                mo = m.sh(sv, MEM, t=120)
                x = re.search(r"\(([0-9.]+) MiB/sec\)", mo); rec["memory_mib_s"] = float(x.group(1)) if x else None
                rec["chunk_after"] = chunk(sv)
                m.log(f"vm{k}: memory={rec['memory_mib_s']} MiB/s chunk_after={rec['chunk_after']}")
            out["vms"].append(rec)
            sv.close()
            if rec["mode"] == "slow":
                break
        finally:
            g.kill(h)
finally:
    for h in list(g.live.values()):
        g.kill(h)
    out["sweep_probe_label"] = g.sweep()
    m.log(f"SWEEP(probe label) {json.dumps(out['sweep_probe_label'])}")
    json.dump(out, open(os.path.join(HERE, "slow_probe.json"), "w"), indent=1)
