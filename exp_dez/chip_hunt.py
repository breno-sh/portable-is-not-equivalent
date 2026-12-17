#!/usr/bin/env python3
"""Chip HUNT (15/12/2026): boots n2 until --target FAST-class servers (cpu MHz 2799.998 at boot) are probed; slow ones are deleted at once and only counted.
Chip probe (15/12/2026): is the n2 FAST host class an Ice Lake presented as a Cascade Lake?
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
m.SERVER_MIN = 40; m.LABEL_V = "aina2027-chiphunt"
m.NGINX_PART = "apt-get install -y -q gcc libc6-dev\n"     # no standing nginx; compiler for the probe
ap = argparse.ArgumentParser(); ap.add_argument("--confirm-create", action="store_true")
ap.add_argument("--gcp-project"); ap.add_argument("--gcp-account"); ap.add_argument("--gcp-zone", default="us-east1-b")
ap.add_argument("--zones", default="us-east1-b,us-east1-c,us-east1-d"); ap.add_argument("--type", default="n2-standard-2"); ap.add_argument("--max-boots", type=int, default=150); ap.add_argument("--target", type=int, default=5); ap.add_argument("--par", type=int, default=8)
ap.add_argument("--out", default=os.path.join(HERE, "chip_hunt.jsonl"))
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
CNT = {}; DONE = {"fast": 0}; BOOTS = open(a.out.replace(".jsonl", "_boots.jsonl"), "a")
def mhz(g, h):
    for _ in range(40):
        r = g.run(g.g("compute", "instances", "get-serial-port-output", h["id"], f"--zone={g.zone}"), check=False)
        x = re.search(r"tsc: Detected ([0-9.]+) MHz processor", r.stdout or "")
        if x: return float(x.group(1))
        time.sleep(4)
    return None
def one(arm, itype, plat, k, zone):
    if DONE["fast"] >= a.target: return
    g = G(a); g.plat = plat or None; g.zone = zone; h = None
    try:
        h = g.launch(itype, "server")
        f = mhz(g, h); fast = f is not None and abs(f - 2799.998) < 0.01
        with L:
            CNT[(zone, "fast" if fast else ("slow" if f else "unknown"))] = CNT.get((zone, "fast" if fast else ("slow" if f else "unknown")), 0) + 1
            BOOTS.write(json.dumps({"server": h["id"], "type": itype, "zone": zone, "mhz": f, "t": datetime.now(timezone.utc).isoformat()}) + "\n"); BOOTS.flush()
        m.log(f"boot {k} {zone} mhz={f} {'FAST' if fast else ''} {dict((z+'/'+c, n) for (z, c), n in CNT.items())}")
        if not fast: return
        DONE["fast"] += 1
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
Z = a.zones.split(",")
try:
    with ThreadPoolExecutor(a.par) as ex:
        for k in range(a.max_boots): ex.submit(one, "hunt", a.type, "Intel Cascade Lake", k, Z[k % len(Z)])
finally:
    m.log("SWEEP " + json.dumps(G(a).sweep()))
