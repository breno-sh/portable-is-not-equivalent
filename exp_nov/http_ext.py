#!/usr/bin/env python3
"""HTTP serving with the client OFF the machine under test (AINA 2027, Nov 2026).

The campaign's HTTP workload runs ApacheBench and Nginx on the same 2-vCPU
machine. Here each server type is provisioned fresh N times; on each server we
measure, one after the other, 60 s each:
  colo  : ab -c 100 on the server itself (the campaign's setup)
  ext1  : one ab -c 100 from a separate 8-vCPU client in the same AZ
  ext4  : four ab -c 25 in parallel from that client (client not the limit)
Nginx config and page are the campaign's (worker_processes auto, access_log
off, keepalive_timeout 65, 50-byte page, no -k on ab), run from the image
baked into the 2026-07-21 AMI. One client per server type, reused.

Safety: every instance is tagged Project=aina2027-exp, shuts itself down after
90 min (InstanceInitiatedShutdownBehavior=terminate), and is terminated in a
finally block; a final sweep terminates anything left with the tag.
Usage: python3 http_ext.py --types m6i.large,m6a.large --n 8
"""
import argparse, json, os, re, threading, time, sys
from datetime import datetime
import boto3, paramiko

REGION, AZ = "us-east-1", "us-east-1b"
AMI_X86 = "ami-02b7b3fe2905c3a67"          # metricbox2026-x86-us-east-1-20260721
AMI_ARM = "ami-07a6eee153a514190"          # metricbox2026-arm64-us-east-1-20260721
FIND_IMG = "$(sudo docker images --format '{{.Repository}}:{{.Tag}}' | grep -m1 metricbox2026)"
IMAGE = "brenoman/metricbox2026-x86:latest"   # image baked into the AMI
KEY_NAME, KEY_PATH = "aina2027-exp", os.path.expanduser("~/.ssh/aina2027-exp.pem")
CLIENT_TYPE = "c7i.2xlarge"
TAG = [{"Key": "Project", "Value": "aina2027-exp"}]
ec2 = boto3.client("ec2", region_name=REGION)
LOCK = threading.Lock()
LIVE = set()

NGINX_CONF = """worker_processes auto;
pid /tmp/nginx.pid;
error_log /dev/null;
daemon off;
events { worker_connections 4096; }
http {
    access_log off;
    keepalive_timeout 65;
    server { listen 8080; root /srv/www; index index.html; }
}
"""
SERVER_UD = f"""#!/bin/bash
shutdown -h +90
systemctl start docker
mkdir -p /srv/www
printf '%s' '<html><body>MetricBox HTTP Benchmark</body></html>' > /srv/www/index.html
cat > /srv/nginx.conf <<'EOF'
{NGINX_CONF}EOF
IMG=$(docker images --format '{{{{.Repository}}}}:{{{{.Tag}}}}' | grep -m1 metricbox2026)
docker run -d --name web --network host -v /srv:/srv --entrypoint nginx "$IMG" -c /srv/nginx.conf
sleep 2
touch /tmp/READY
"""
CLIENT_UD = """#!/bin/bash
shutdown -h +120
systemctl start docker
touch /tmp/READY
"""


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}", flush=True)


def sg_id():
    name = "aina2027-http"
    r = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [name]}])["SecurityGroups"]
    if r:
        return r[0]["GroupId"]
    g = ec2.create_security_group(GroupName=name, Description="AINA 2027 HTTP external-client experiment")["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=g, IpPermissions=[
        {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
        {"IpProtocol": "-1", "UserIdGroupPairs": [{"GroupId": g}]}])
    return g


def launch(itype, ud, sg):
    ami = AMI_ARM if itype.split(".")[0].endswith("g") else AMI_X86
    for attempt in range(20):
        try:
            r = ec2.run_instances(ImageId=ami, InstanceType=itype, KeyName=KEY_NAME, MinCount=1, MaxCount=1,
                                  SecurityGroupIds=[sg], UserData=ud, Placement={"AvailabilityZone": AZ},
                                  InstanceInitiatedShutdownBehavior="terminate",
                                  TagSpecifications=[{"ResourceType": "instance", "Tags": TAG}])
            iid = r["Instances"][0]["InstanceId"]
            with LOCK:
                LIVE.add(iid)
            ec2.get_waiter("instance_running").wait(InstanceIds=[iid])
            d = ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]
            return iid, d["PublicIpAddress"], d["PrivateIpAddress"]
        except Exception as e:
            log(f"launch {itype} failed ({e}); retry"); time.sleep(15)
    raise RuntimeError(f"could not launch {itype}")


def kill(iid):
    try:
        ec2.terminate_instances(InstanceIds=[iid])
    finally:
        with LOCK:
            LIVE.discard(iid)


def ssh(ip):
    for _ in range(40):
        try:
            c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            c.connect(ip, username="ubuntu", key_filename=KEY_PATH, timeout=15)
            _, o, _ = c.exec_command("test -f /tmp/READY && echo ok")
            if o.read().decode().strip() == "ok":
                return c
            c.close()
        except Exception:
            pass
        time.sleep(10)
    raise RuntimeError(f"ssh {ip} not ready")


def sh(c, cmd, t=200):
    _, o, e = c.exec_command(cmd, timeout=t)
    return o.read().decode() + e.read().decode()


def rps(out):
    return sum(float(x) for x in re.findall(r"Requests per second:\s+([0-9.]+)", out))


def ab(n, conc, url, k=False):
    one = f"sudo docker run --rm --network host --entrypoint ab {FIND_IMG} {'-k ' if k else ''}-t 60 -c {conc} -r {url}"
    return " & ".join([one] * n) + " & wait" if n > 1 else one


def stream(stype, n, sg, out):
    cid, cip, _ = launch(CLIENT_TYPE, CLIENT_UD, sg)
    log(f"{stype}: client {cid}")
    try:
        cl = ssh(cip)
        log(f"{stype}: client image " + sh(cl, f"echo {FIND_IMG}").strip())
        for k in range(n):
            sid, sip, spriv = launch(stype, SERVER_UD, sg)
            try:
                sv = ssh(sip)
                cpu = sh(sv, "grep -m1 'model name' /proc/cpuinfo | cut -d: -f2").strip()
                url_local, url = "http://localhost:8080/index.html", f"http://{spriv}:8080/index.html"
                colo = rps(sh(sv, ab(1, 100, url_local)))
                ext1 = rps(sh(cl, ab(1, 100, url)))
                ext4 = rps(sh(cl, ab(4, 25, url)))
                ext1k = rps(sh(cl, ab(1, 100, url, k=True)))
                workers = sh(sv, "ps -C nginx --no-headers | wc -l").strip()
                vuln = sh(sv, "grep -r . /sys/devices/system/cpu/vulnerabilities/ | sed 's|.*/||'").strip().splitlines()
                rec = {"type": stype, "rep": k, "server": sid, "cpu": cpu, "client": CLIENT_TYPE,
                       "colo_rps": colo, "ext1_rps": ext1, "ext4_rps": ext4, "ext1_keepalive_rps": ext1k,
                       "nginx_procs": workers, "vulnerabilities": vuln, "t": datetime.now().isoformat()}
                log(json.dumps(rec))
                with LOCK:
                    out.write(json.dumps(rec) + "\n"); out.flush()
                sv.close()
            except Exception as e:
                log(f"{stype} rep {k} failed: {e}")
            finally:
                kill(sid)
    finally:
        kill(cid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="m6i.large,m6a.large,m7g.large,c6i.large,c6a.large")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "http_ext.jsonl"))
    a = ap.parse_args()
    sg = sg_id()
    out = open(a.out, "a")
    ths = [threading.Thread(target=stream, args=(t, a.n, sg, out)) for t in a.types.split(",")]
    try:
        for t in ths: t.start(); time.sleep(5)
        for t in ths: t.join()
    finally:
        with LOCK:
            left = list(LIVE)
        if left:
            ec2.terminate_instances(InstanceIds=left)
        r = ec2.describe_instances(Filters=[{"Name": "tag:Project", "Values": ["aina2027-exp"]},
                                            {"Name": "instance-state-name", "Values": ["pending", "running"]}])
        ids = [i["InstanceId"] for x in r["Reservations"] for i in x["Instances"]]
        log(f"sweep: still running with tag = {ids}")


if __name__ == "__main__":
    main()
