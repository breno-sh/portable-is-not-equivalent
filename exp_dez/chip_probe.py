#!/usr/bin/env python3
"""Chip probe (15/12/2026): is the n2 FAST host class an Ice Lake presented as a Cascade Lake?
Predictions written before the run:
  fast class = Ice Lake  -> sha_ni/gfni/avx512_vbmi/vpopcntdq EXECUTE although CPUID hides them; L1D knee above 48 KB; div64 as in forced Ice Lake
  slow class = Cascade Lake -> the same instructions raise SIGILL; L1D knee above 32 KB; div64 as in c2 (Cascade Lake only family)
  If the fast class raises SIGILL, the hypothesis is rejected.
Controls: n2-standard-2 with min platform Ice Lake (known Ice Lake); c2-standard-4 (Cascade Lake only).
Usage: chip_probe.py --confirm-create --gcp-project P --gcp-account A --arms name:type:minplatform:n,..."""
import argparse, importlib.util, json, os, re, threading, sys, time, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m", os.path.join(HERE, "http_ext_multi.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.SERVER_MIN = 40; m.LABEL_V = "aina2027-chip"
m.NGINX_PART = "apt-get install -y -q gcc libc6-dev\n"     # no standing nginx; compiler for the probe
ap = argparse.ArgumentParser(); ap.add_argument("--confirm-create", action="store_true")
ap.add_argument("--gcp-project"); ap.add_argument("--gcp-account"); ap.add_argument("--gcp-zone", default="us-east1-b")
ap.add_argument("--arms", required=True); ap.add_argument("--par", type=int, default=6)
ap.add_argument("--out", default=os.path.join(HERE, "chip_probe.jsonl"))
a = ap.parse_args()
if not a.confirm_create: sys.exit("refusing without --confirm-create")
a.dry_run = False
SRC = open(os.path.join(HERE, "chip_probe.c")).read()
SB = "sudo docker run --rm --entrypoint sysbench " + m.FIND_IMG + " cpu --threads=THREADS --cpu-max-prime=20000 --time=20 run"
MEM = "sudo docker run --rm --entrypoint sysbench " + m.FIND_IMG + " memory --threads=$(nproc) --memory-total-size=100G --time=20 run"
class G(m.GCP):
    plat = None
    def run(self, cmd, **k):
        if "create" in cmd and "instances" in cmd:
            cmd = [c for c in cmd if not c.startswith("--min-cpu-platform")]
            if self.plat: cmd.append(f"--min-cpu-platform={self.plat}")
        return super().run(cmd, **k)
L = threading.Lock(); out = open(a.out, "a")
def eps(o):
    x = re.search(r"events per second:\s+([0-9.]+)", o); return float(x.group(1)) if x else None
def one(arm, itype, plat, k):
    g = G(a); g.plat = plat or None; h = None
    try:
        h = g.launch(itype, "server")
        api = g.run(g.g("compute", "instances", "describe", h["id"], f"--zone={g.zone}", "--format=value(cpuPlatform)"), check=False).stdout.strip()
        sv = m.ssh(h["pub"], False); cpu = json.loads(m.sh(sv, m.CPU_CMD).strip())
        m.sh(sv, "cat > /tmp/p.c <<'EOF_C'\n" + SRC + "\nEOF_C\n")
        po = m.sh(sv, "gcc -O2 -o /tmp/p /tmp/p.c && /tmp/p", t=300)
        x = re.search(r"\{.*\}", po); probe = json.loads(x.group(0)) if x else {"err": po[-400:]}
        s0 = m.sh(sv, m.STAT_CMD).strip()
        r = {"arm": arm, "type": itype, "min_platform": plat, "rep": k, "server": h["id"], "zone": g.zone, "api_cpuPlatform": api, "cpu_info": cpu, "probe": probe,
             "eps_1t": eps(m.sh(sv, SB.replace("THREADS", "1"), t=120)), "eps_2t": eps(m.sh(sv, SB.replace("THREADS", "2"), t=120))}
        y = re.search(r"\(([0-9.]+) MiB/sec\)", m.sh(sv, MEM, t=120)); r["mem_mib_s"] = float(y.group(1)) if y else None
        o = m.sh(sv, m.JULY_COLO_CMD, t=260); j = re.search(r"JULYCOLO (\{.*\})", o)
        r["colo_rps"] = m.rps(o) or (json.loads(j.group(1)).get("score") if j else None)
        (b0, t0), (b1, t1) = m.steal(s0), m.steal(m.sh(sv, m.STAT_CMD).strip()); r["steal_pct"] = round(100*(b1-b0)/max(1, t1-t0), 3)
        r["t"] = datetime.now(timezone.utc).isoformat(); sv.close()
        with L: out.write(json.dumps(r) + "\n"); out.flush()
        p = probe; c = p.get("chase_cycles", {})
        m.log(f"{arm}#{k} api={api!r} model={cpu['model']} mhz={cpu['mhz']} 1t={r['eps_1t']} 2t={r['eps_2t']} mem={r['mem_mib_s']} http={r['colo_rps']} "
              f"sha={p.get('sha_ni')} gfni={p.get('gfni')} vbmi={p.get('avx512_vbmi')} ghz={p.get('ghz')} div={p.get('div64_cycles')} L1@40K={c.get('40')} {p.get('err','')}")
    except Exception as e:
        m.log(f"{arm}#{k} failed: {str(e)[:300]}")
    finally:
        if h: g.kill(h)
jobs = []
for s in a.arms.split(","):
    n, t, p, c = s.split(":"); jobs += [(n, t, p, k) for k in range(int(c))]
try:
    with ThreadPoolExecutor(a.par) as ex:
        for j in jobs: ex.submit(one, *j); time.sleep(3)
finally:
    m.log("SWEEP " + json.dumps(G(a).sweep()))
