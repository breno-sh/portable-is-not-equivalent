#!/usr/bin/env python3
"""Hunt for n2-standard-2 servers in the SLOW host mode (05/12/2026, Breno's idea).

The slow/fast host mode is visible at boot in /proc/cpuinfo: cpu MHz 2799.998 = fast, 2800.25-2800.29 = slow
(20/20 VMs of the main campaign; ACHADO_GCP_INTEL_JULHO.txt); the kernel prints it as 'tsc: Detected X MHz'
on the serial console seconds after boot. Boot disk 10 GB here (regional SSD quota). So:
  hunters  : boot many n2-standard-2 WITHOUT a public IP (quota is 8 addresses), startup script prints cpu MHz
             to the serial console; fast ones are deleted right away, slow ones go to a queue.
  measurers: each owns one n2-standard-8 client; takes a slow server, gives it a public IP, runs the same server
             setup as http_ext_multi.py (Docker, image by digest, nginx) over SSH, then the same measure()
             (sysbench 1t, July colo, colo_hostnet, ext1, ext4, keep-alive) and deletes it.
The measured rows still go through the sysbench check (n2_mode); only slow ones count toward --target.
Own label value aina2027-hunt; its sweep never touches other runs. Everything has max-run-duration with DELETE.
Usage: python3 hunt_n2lento.py --confirm-create --target 30 --gcp-project P --gcp-account A"""
import argparse, importlib.util, json, os, queue, re, subprocess, sys, tempfile, threading, time, uuid
from datetime import datetime, timezone
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m", os.path.join(HERE, "http_ext_multi.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.LABEL_V = "aina2027-hunt"
TYPE = "n2-standard-2"
HUNT_SCRIPT = """#!/bin/bash
shutdown -h +100
MHZ=$(grep -m1 'cpu MHz' /proc/cpuinfo | awk '{print $4}')
for i in 1 2 3 4 5 6; do echo "AINAMHZ $MHZ" > /dev/ttyS0; sleep 5; done
touch /tmp/READY
"""
SETUP = m.PULL_PART + m.NGINX_PART      # same server setup as the campaign, run over SSH after the IP is added

ap = argparse.ArgumentParser()
ap.add_argument("--confirm-create", action="store_true")
ap.add_argument("--gcp-project"); ap.add_argument("--gcp-account"); ap.add_argument("--gcp-zone", default="us-east1-b")
ap.add_argument("--target", type=int, default=30); ap.add_argument("--hunters", type=int, default=16)
ap.add_argument("--measurers", type=int, default=2); ap.add_argument("--max-boots", type=int, default=320)
ap.add_argument("--secs", type=int, default=60); ap.add_argument("--queue-max", type=int, default=3)
ap.add_argument("--out", default=os.path.join(HERE, "http_ext_n2lento_hunt.jsonl"))
a = ap.parse_args()
if not a.confirm_create:
    sys.exit("refusing without --confirm-create (Breno's OK in chat)")
a.dry_run = False; a.n2_mode = "slow"
g = m.GCP(a)
Q = queue.Queue(); LOCK = threading.Lock(); STOP = threading.Event()
st = {"boots": 0, "fast": 0, "slow_found": 0, "slow_measured": 0, "unknown": 0}
a.raw_dir = os.path.join(HERE, "raw_http_ext_n2lento_hunt"); os.makedirs(a.raw_dir, exist_ok=True)
out = open(a.out, "a")


def create_noaddr():
    name = f"aina-h-n2s2-{uuid.uuid4().hex[:6]}"
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
        f.write(HUNT_SCRIPT); ud = f.name
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(f"ubuntu:{m.pubkey()}\n"); kf = f.name
    cmd = g.g("compute", "instances", "create", name, f"--zone={g.zone}", f"--machine-type={TYPE}",
              f"--image={m.GCP_IMAGE}", "--image-project=ubuntu-os-cloud", "--boot-disk-size=10GB", "--boot-disk-type=pd-balanced",
              f"--labels={m.LABEL_K}={m.LABEL_V},role=server", f"--metadata-from-file=startup-script={ud},ssh-keys={kf}",
              "--max-run-duration=110m", "--instance-termination-action=DELETE", "--no-address",
              "--min-cpu-platform=Intel Cascade Lake", "--format=json")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        err = [l for l in r.stderr.strip().splitlines() if "ERROR" in l or "Quota" in l or "quota" in l]
        m.log(f"create failed: {(err[-1] if err else r.stderr.strip().splitlines()[-1])[:220]}"); time.sleep(15); return None
    d = json.loads(r.stdout)[0]
    h = {"id": name, "type": TYPE, "priv": d["networkInterfaces"][0]["networkIP"]}
    g.track(h); return h


def mhz(h):
    for _ in range(40):
        r = subprocess.run(g.g("compute", "instances", "get-serial-port-output", h["id"], f"--zone={g.zone}"), capture_output=True, text=True)
        x = re.search(r"tsc: Detected ([0-9.]+) MHz processor", r.stdout or "") or re.search(r"AINAMHZ ([0-9.]+)", r.stdout or "")
        if x:
            return float(x.group(1))
        time.sleep(5)
    return None


def hunter(i):
    while not STOP.is_set():
        with LOCK:
            if st["slow_found"] >= a.target + 2 or st["boots"] >= a.max_boots:   # +2 spare for failures
                return
        if Q.qsize() >= a.queue_max:          # enough slow ones waiting: do not hold instance quota
            time.sleep(10); continue
        h = create_noaddr()
        if not h:
            continue
        with LOCK: st["boots"] += 1
        f = mhz(h)
        h["mhz"] = f
        if f is not None and f > 2800.1:
            with LOCK: st["slow_found"] += 1
            m.log(f"hunter{i}: {h['id']} cpu MHz {f} -> SLOW, queued [{st['slow_found']} slow / {st['boots']} boots]")
            Q.put(h)
        else:
            with LOCK: st["fast" if f is not None else "unknown"] += 1
            threading.Thread(target=g.kill, args=(h,)).start()   # this gcloud has no --async on delete: delete in a thread
            m.log(f"hunter{i}: {h['id']} cpu MHz {f} -> fast, deleted [{st['slow_found']} slow / {st['boots']} boots]")


def add_ip(h):
    subprocess.run(g.g("compute", "instances", "add-access-config", h["id"], f"--zone={g.zone}", "--access-config-name=external-nat"),
                   capture_output=True, text=True)
    r = subprocess.run(g.g("compute", "instances", "describe", h["id"], f"--zone={g.zone}",
                           "--format=value(networkInterfaces[0].accessConfigs[0].natIP)"), capture_output=True, text=True)
    h["pub"] = r.stdout.strip()


def measurer(j):
    ch = g.launch(m.CLIENT_TYPE["gcp"], "client"); m.log(f"measurer{j}: client {ch['id']}")
    try:
        cl = m.ssh(ch["pub"], False)
        ccpu = m.sh(cl, m.CPU_CMD).strip()
        while True:
            with LOCK:
                done = st["slow_measured"] >= a.target
                hunting = st["slow_found"] < a.target + 2 and st["boots"] < a.max_boots
            if done or STOP.is_set() or (Q.empty() and not hunting and not any(t.is_alive() for t in HUNTERS)):
                return
            try:
                h = Q.get(timeout=20)
            except queue.Empty:
                continue
            try:
                add_ip(h)
                sv = m.ssh(h["pub"], False)
                m.sh(sv, "sudo bash -s <<'SETUPEOF'\n" + SETUP + "SETUPEOF", t=1200)
                rec, raw = m.measure(cl, sv, h, a)
                rec.update(cloud="gcp", type=TYPE, server=h["id"], client=m.CLIENT_TYPE["gcp"], zone=g.zone,
                           client_cpu=(json.loads(ccpu).get("model_name") if ccpu.startswith("{") else None),
                           boot_mhz=h["mhz"], via="hunt", t=datetime.now(timezone.utc).isoformat())
                e = rec.get("sysbench_1t_eps")
                rec["n2_mode"] = "slow" if (e or 9999) < 800 else "fast"
                rec["on_july_cpu"] = bool(rec["on_july_cpu"]) and rec["n2_mode"] == "slow"
                with LOCK:
                    if rec["on_july_cpu"]:
                        st["slow_measured"] += 1
                    out.write(json.dumps(rec) + "\n"); out.flush()
                    json.dump(raw, open(os.path.join(a.raw_dir, f"{h['id']}.json"), "w"))
                m.log(f"measurer{j}: {h['id']} mhz={h['mhz']} 1t={e} colo={rec['colo_rps']:.0f} ext1={rec['ext1_rps']:.0f} "
                      f"ext4={rec['ext4_rps']:.0f} ka={rec['ext1_keepalive_rps']:.0f} [{st['slow_measured']}/{a.target} slow measured]")
                sv.close()
            except Exception as ex:
                m.log(f"measurer{j}: {h['id']} failed: {str(ex)[:200]}")
            finally:
                g.kill(h)
    finally:
        g.kill(ch)


HUNTERS = [threading.Thread(target=hunter, args=(i,), name=f"h{i}") for i in range(a.hunters)]
MEAS = [threading.Thread(target=measurer, args=(j,), name=f"m{j}") for j in range(a.measurers)]
m.log(f"hunt: target {a.target} slow {TYPE}, {a.hunters} hunters, {a.measurers} measurers, max boots {a.max_boots}, out {a.out}")
try:
    for t in MEAS + HUNTERS:
        t.start(); time.sleep(1)
    for t in MEAS:
        t.join()
    STOP.set()
    for t in HUNTERS:
        t.join(timeout=600)
    for t in threading.enumerate():          # pending deletes
        if t is not threading.current_thread() and not t.daemon:
            t.join(timeout=300)
except KeyboardInterrupt:
    m.log("interrupted"); STOP.set()
finally:
    STOP.set()
    while not Q.empty():
        g.kill(Q.get())
    for h in list(g.live.values()):
        g.kill(h)
    sw = g.sweep()
    m.log(f"STATS {json.dumps(st)}")
    m.log(f"SWEEP(hunt label) {json.dumps(sw)}")
    json.dump({"stats": st, "sweep": sw, "t": datetime.now(timezone.utc).isoformat()},
              open(a.out.replace(".jsonl", "_sweep.json"), "w"), indent=1)
