#!/usr/bin/env python3
"""HTTP with the client OFF the machine, in GCP, Azure and AWS (AINA 2027, Dec 2026).

Extends exp_nov/http_ext.py (AWS only) to the 4 borderline migrations of the
size rule (GCP n2-standard-2 / n2-highcpu-2 -> AWS m6a.large / c6a.large and
Azure Standard_D2as_v5). Plan: exp_dez/PLANO_HTTP_4MIGRACOES.html.

Per server type: one load client (8 vCPU, same zone), then fresh servers one
after the other. On each server, 60 s each, in this order:
  colo           : July's own function (nginx + ab in one container, default bridge) [amendment 05/12]
  colo_hostnet   : ab -c 100 on the server itself, separate containers on the host network (reference)
  ext1           : one ab -c 100 from the client
  ext4           : four ab -c 25 in parallel from the client
  ext1_keepalive : ab -k -c 100 from the client
Nginx config and the 50-byte page are the campaign's. Nginx and ab come from
the suite image (same digest as :latest of 2026-07-20, the one baked into the
July AMI). AWS boots the July AMI; GCP and Azure boot Ubuntu 24.04 and pull
the image by digest.

CPU: before the first ab, each server records vendor, family, model,
stepping, model name, microcode, flags and kernel, and is labelled
on_july_cpu (n2: Intel model 85 Cascade Lake without avx512vbmi; D2as_v5:
EPYC 7763; m6a/c6a: EPYC 7R13). Servers are added until N are on the July CPU
or MAX servers were used for that type. The next server boots while the
current one is measured (boot overlaps, measurement does not).

Safety: tag/label project=aina2027-exp on everything; servers shut down by
themselves after 60 min and clients after 240 (GCP: max-run-duration with
DELETE; Azure: auto-shutdown that deallocates, since a guest shutdown alone
keeps billing; AWS: shutdown with terminate behaviour). Every instance is
deleted in a finally block and a sweep per cloud runs at the end (Azure: the
whole resource group, which takes disks, NICs and public IPs with it).
Refuses GCP projects and Azure tenants on a local safety list (DENY_GCP_PROJECTS, DENY_AZ_TENANTS).
Never creates anything without --confirm-create.

Usage:
  python3 http_ext_multi.py --dry-run --clouds gcp,azure,aws ...
  python3 http_ext_multi.py --preflight --gcp-project P --gcp-account A --az-subscription S
  python3 http_ext_multi.py --smoke --confirm-create --gcp-project P --gcp-account A --az-subscription S
  python3 http_ext_multi.py --confirm-create --n 10 --max 20 --gcp-project P --gcp-account A --az-subscription S
"""
import argparse, json, os, re, shlex, subprocess, sys, tempfile, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGE_DIGEST = "brenoman/metricbox2026-x86@sha256:a3c5d007f2670815c9e7ddd1ed1e8e62805ec7ea83edcebfd5e84e4a62a48f7c"
IMAGE_TAG = "brenoman/metricbox2026-x86:latest"
# Host OS pinned to July: the latest Ubuntu image brings kernel 7.0, July ran 6.17 (smoke 05/12: GCP colo above the July max).
GCP_IMAGE = "ubuntu-2404-noble-amd64-v20260723"   # published 24/07, campaign 26/07 (kernel 6.17.0-1021-gcp in July)
AZ_IMAGE = "Canonical:ubuntu-24_04-lts:server:24.04.202607140"   # newest July build still published (0715-0723 gone); campaign 21-22/07 (kernel 6.17.0-1020-azure in July)
FIND_IMG = "$(sudo docker images --format '{{.Repository}}:{{.Tag}}' | grep -m1 metricbox2026)"
KEY_PATH = os.path.expanduser("~/.ssh/aina2027-exp.pem")
LABEL_K, LABEL_V = "project", "aina2027-exp"
SERVER_MIN, CLIENT_MIN = 60, 240

DEFAULT_TYPES = {"gcp": "n2-standard-2,n2-highcpu-2", "azure": "Standard_D2as_v5", "aws": "m6a.large,c6a.large"}
CLIENT_TYPE = {"gcp": "n2-standard-8", "azure": "Standard_D8as_v5", "aws": "c7i.2xlarge"}
# Azure client: D8as_v5 (same DASv5 family as the server) so one quota request covers both.

DENY_GCP = tuple(filter(None, os.environ.get("DENY_GCP_PROJECTS", "").split(",")))  # local safety list
DENY_AZ_TENANTS = set(filter(None, os.environ.get("DENY_AZ_TENANTS", "").split(",")))  # local safety list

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
NGINX_PART = f"""mkdir -p /srv/www
printf '%s' '<html><body>MetricBox HTTP Benchmark</body></html>' > /srv/www/index.html
cat > /srv/nginx.conf <<'EOF'
{NGINX_CONF}EOF
IMG=$(docker images --format '{{{{.Repository}}}}:{{{{.Tag}}}}' | grep -m1 metricbox2026)
docker run -d --name web --network host -v /srv:/srv --entrypoint nginx "$IMG" -c /srv/nginx.conf
sleep 2
"""
PULL_PART = f"""export DEBIAN_FRONTEND=noninteractive
for i in 1 2 3 4 5; do apt-get update -q && apt-get install -y -q docker.io && break; sleep 15; done
systemctl start docker
for i in 1 2 3 4 5; do docker pull {IMAGE_DIGEST} && break; sleep 15; done
docker tag {IMAGE_DIGEST} {IMAGE_TAG}
"""


def user_data(role, cloud):
    mins = SERVER_MIN if role == "server" else CLIENT_MIN
    s = f"#!/bin/bash\nshutdown -h +{mins}\n"
    if cloud == "aws":
        s += "systemctl start docker\n"          # July AMI: docker and image already there
    else:
        s += PULL_PART
    if role == "server":
        s += NGINX_PART
    return s + "touch /tmp/READY\n"


CPU_CMD = r"""python3 - <<'P'
import json, platform
txt = open('/proc/cpuinfo').read()
d = {}
for l in txt.split('\n\n')[0].splitlines():
    if ':' in l:
        k, v = l.split(':', 1); d[k.strip()] = v.strip()
print(json.dumps({'vendor': d.get('vendor_id'), 'family': d.get('cpu family'), 'model': d.get('model'),
                  'stepping': d.get('stepping'), 'model_name': d.get('model name'), 'microcode': d.get('microcode'),
                  'mhz': d.get('cpu MHz'), 'flags': d.get('flags', '').split(),
                  'nproc': txt.count('processor\t:'), 'kernel': platform.release()}))
P"""


def on_july_cpu(itype, c):
    """July processor per type (data/runs.jsonl: 120/120 n2 Cascade Lake, 30/30 D2as_v5 EPYC 7763, 120/120 m6a/c6a EPYC 7R13)."""
    if not c:
        return False
    name = c.get("model_name") or ""
    if itype.startswith("n2-"):
        return c.get("vendor") == "GenuineIntel" and str(c.get("model")) == "85" and "avx512vbmi" not in c.get("flags", [])
    if itype == "Standard_D2as_v5":
        return "EPYC 7763" in name
    if itype in ("m6a.large", "c6a.large"):
        return "EPYC 7R13" in name
    return True   # client or other types: no July reference


LOCK = threading.Lock()
STOP = threading.Event()


def log(m):
    print(f"[{datetime.now():%d/%m %H:%M:%S}] {m}", flush=True)


def pubkey():
    if not os.path.exists(KEY_PATH):
        return "ssh-rsa DRYRUN"
    return subprocess.run(["ssh-keygen", "-y", "-f", KEY_PATH], capture_output=True, text=True, check=True).stdout.strip()


class Cloud:
    name = "?"
    def __init__(self, a):
        self.a, self.dry, self.live = a, a.dry_run, {}
    def run(self, cmd, check=True, show=True, readonly=False):
        """Run a CLI command; in dry-run, print it (read-only ones still print, never run)."""
        if self.dry:
            if show:
                print(f"  DRY {self.name}: " + " ".join(shlex.quote(x) for x in cmd))
            return None
        r = subprocess.run(cmd, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise RuntimeError(f"{cmd[:4]} rc={r.returncode}: {r.stderr.strip()[:500]}")
        return r
    def track(self, h):
        with LOCK: self.live[h["id"]] = h
    def untrack(self, h):
        with LOCK: self.live.pop(h["id"], None)


class GCP(Cloud):
    name = "gcp"
    def __init__(self, a):
        super().__init__(a)
        self.project, self.account, self.zone = a.gcp_project, a.gcp_account, a.gcp_zone
        if not self.project or not self.account:
            sys.exit("gcp: --gcp-project and --gcp-account are required (the gcloud default project is not used)")
        bad = [d for d in DENY_GCP if d in self.project.lower() or d in self.account.lower()]
        if bad:
            sys.exit(f"gcp: refused, project/account matches {bad}")
    def g(self, *args):
        return ["gcloud", *args, f"--project={self.project}", f"--account={self.account}", "--quiet"]
    def preflight(self):
        out = {}
        r = subprocess.run(self.g("compute", "regions", "describe", self.zone.rsplit("-", 1)[0], "--format=json"), capture_output=True, text=True)
        if r.returncode:
            return {"ok": False, "err": r.stderr.strip()[:300]}
        q = {x["metric"]: (x["usage"], x["limit"]) for x in json.loads(r.stdout)["quotas"]}
        out["N2_CPUS"], out["CPUS"], out["IN_USE_ADDRESSES"] = q.get("N2_CPUS"), q.get("CPUS"), q.get("IN_USE_ADDRESSES")
        r = subprocess.run(self.g("compute", "firewall-rules", "list", "--format=json"), capture_output=True, text=True)
        fw = json.loads(r.stdout) if r.returncode == 0 else []
        out["fw_internal"] = any(f.get("network", "").endswith("/default") and "10.128.0.0/9" in f.get("sourceRanges", []) for f in fw)
        out["fw_ssh"] = any(any(p.get("ports") == ["22"] for p in f.get("allowed", [])) for f in fw)
        r = subprocess.run(["gcloud", "compute", "images", "describe", GCP_IMAGE, "--project=ubuntu-os-cloud",
                            f"--account={self.account}", "--format=value(name)"], capture_output=True, text=True)
        out["image"] = r.stdout.strip() or r.stderr.strip()[:200]
        need = 2 * 8 + 2 * 2 * 2   # two clients + up to two servers per stream (prefetch)
        out["ok"] = bool(out["N2_CPUS"] and out["N2_CPUS"][1] - out["N2_CPUS"][0] >= need and out["fw_internal"] and out["fw_ssh"])
        return out
    def launch(self, itype, role):
        name = f"aina-{role[0]}-{itype.replace('_', '-').lower()}-{uuid.uuid4().hex[:6]}"
        mins = SERVER_MIN if role == "server" else CLIENT_MIN
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write(user_data(role, "gcp")); ud = f.name
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write(f"ubuntu:{pubkey()}\n"); kf = f.name
        cmd = self.g("compute", "instances", "create", name, f"--zone={self.zone}", f"--machine-type={itype}",
                     f"--image={GCP_IMAGE}", "--image-project=ubuntu-os-cloud",
                     "--boot-disk-size=30GB", "--boot-disk-type=pd-balanced",
                     f"--labels={LABEL_K}={LABEL_V},role={role}",
                     f"--metadata-from-file=startup-script={ud},ssh-keys={kf}",
                     f"--max-run-duration={mins + 15}m", "--instance-termination-action=DELETE",
                     "--format=json")
        if itype.startswith("n2-") and role == "server":
            cmd.insert(cmd.index("--format=json"), "--min-cpu-platform=Intel Cascade Lake")
        h = {"id": name, "type": itype}
        if self.dry:
            self.run(cmd); return {**h, "pub": "203.0.113.1", "priv": "10.128.0.2"}
        for attempt in range(10):
            r = self.run(cmd, check=False)
            if r.returncode == 0:
                d = json.loads(r.stdout)[0]; ni = d["networkInterfaces"][0]
                h.update(pub=ni["accessConfigs"][0]["natIP"], priv=ni["networkIP"]); self.track(h)
                return h
            log(f"gcp create {itype} failed: {r.stderr.strip()[:300]}; retry")
            time.sleep(20)
        raise RuntimeError(f"gcp: could not create {itype}")
    def kill(self, h):
        try:
            self.run(self.g("compute", "instances", "delete", h["id"], f"--zone={self.zone}", "--delete-disks=all"), check=False)
        finally:
            self.untrack(h)
    def sweep(self):
        flt = f"labels.{LABEL_K}={LABEL_V}"
        if self.dry:
            self.run(self.g("compute", "instances", "list", f"--filter={flt}", "--format=value(name,zone)")); return {}
        r = self.run(self.g("compute", "instances", "list", f"--filter={flt}", "--format=value(name,zone.basename())"), check=False)
        for line in r.stdout.split("\n"):
            if line.strip():
                n, z = line.split()[:2]
                self.run(self.g("compute", "instances", "delete", n, f"--zone={z}", "--delete-disks=all"), check=False)
        left = {}
        for what, f in (("instances", flt), ("disks", "name~^aina-"), ("addresses", "name~^aina-")):
            r = self.run(self.g("compute", what, "list", f"--filter={f}", "--format=value(name)"), check=False)
            left[what] = [x for x in r.stdout.split() if x]
        return left


class Azure(Cloud):
    name = "azure"
    def __init__(self, a):
        super().__init__(a)
        self.sub, self.loc = a.az_subscription, a.az_location
        self.ppg = a.az_ppg          # proximity placement group: client and servers in one datacenter
        if not self.sub:
            sys.exit("azure: --az-subscription is required")
        self.rg = a.az_rg or f"aina2027-exp-{datetime.now():%Y%m%d%H%M}"
        if not self.dry:
            r = subprocess.run(["az", "account", "show", "--subscription", self.sub, "-o", "json"], capture_output=True, text=True)
            if r.returncode:
                sys.exit(f"azure: cannot read subscription: {r.stderr.strip()[:300]}")
            acc = json.loads(r.stdout)
            if acc["tenantId"] in DENY_AZ_TENANTS:
                sys.exit("azure: refused, tenant on the safety list")
    def z(self, *args):
        return ["az", *args, "--subscription", self.sub, "--only-show-errors"]
    def preflight(self):
        r = subprocess.run(self.z("vm", "list-usage", "-l", self.loc, "-o", "json"), capture_output=True, text=True)
        if r.returncode:
            return {"ok": False, "err": r.stderr.strip()[:300]}
        u = {x["name"]["value"]: (int(x["currentValue"]), int(x["limit"])) for x in json.loads(r.stdout)}
        out = {"standardDASv5Family": u.get("standardDASv5Family"), "cores": u.get("cores")}
        need = 8 + 2 * 2
        das = out["standardDASv5Family"] or (0, 0)
        out["ok"] = das[1] - das[0] >= need and out["cores"][1] - out["cores"][0] >= need
        out["need_DASv5_vcpus"] = need
        return out
    def setup(self):
        tag = f"{LABEL_K}={LABEL_V}"
        self.run(self.z("group", "create", "-n", self.rg, "-l", self.loc, "--tags", tag, "-o", "none"))
        self.run(self.z("network", "vnet", "create", "-g", self.rg, "-n", "vnet", "--address-prefix", "10.20.0.0/16",
                        "--subnet-name", "s", "--subnet-prefix", "10.20.0.0/24", "--tags", tag, "-o", "none"))
        self.run(self.z("network", "nsg", "create", "-g", self.rg, "-n", "nsg", "--tags", tag, "-o", "none"))
        self.run(self.z("network", "nsg", "rule", "create", "-g", self.rg, "--nsg-name", "nsg", "-n", "ssh", "--priority", "100",
                        "--access", "Allow", "--protocol", "Tcp", "--destination-port-ranges", "22", "-o", "none"))
        if self.ppg:
            self.run(self.z("ppg", "create", "-g", self.rg, "-n", "ppg", "-l", self.loc, "-t", "Standard",
                            "--tags", tag, "-o", "none"))
    def launch(self, itype, role):
        name = f"aina-{role[0]}-{uuid.uuid4().hex[:6]}"
        mins = SERVER_MIN if role == "server" else CLIENT_MIN
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write(user_data(role, "azure")); ud = f.name
        with tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False) as f:
            f.write(pubkey() + "\n"); kf = f.name
        cmd = self.z("vm", "create", "-g", self.rg, "-n", name, "--image", AZ_IMAGE,
                     "--size", itype, "--admin-username", "ubuntu", "--ssh-key-values", kf,
                     "--vnet-name", "vnet", "--subnet", "s", "--nsg", "nsg", "--public-ip-sku", "Standard",
                     "--custom-data", ud, "--storage-sku", "StandardSSD_LRS", "--os-disk-size-gb", "30",
                     "--os-disk-delete-option", "Delete", "--nic-delete-option", "Delete",
                     "--tags", f"{LABEL_K}={LABEL_V}", f"role={role}", "-o", "json")
        if self.ppg:
            cmd[cmd.index("--tags"):cmd.index("--tags")] = ["--ppg", "ppg"]
        h = {"id": name, "type": itype}
        off = (datetime.now(timezone.utc) + timedelta(minutes=mins + 15)).strftime("%H%M")
        auto = self.z("vm", "auto-shutdown", "-g", self.rg, "-n", name, "--time", off, "-o", "none")
        if self.dry:
            self.run(cmd); self.run(auto); return {**h, "pub": "203.0.113.2", "priv": "10.20.0.4"}
        for attempt in range(6):
            r = self.run(cmd, check=False)
            if r.returncode == 0:
                d = json.loads(r.stdout)
                h.update(pub=d["publicIpAddress"], priv=d["privateIpAddress"]); self.track(h)
                self.run(auto, check=False)
                return h
            log(f"azure create {itype} failed: {r.stderr.strip()[:300]}; retry")
            self.run(self.z("vm", "delete", "-g", self.rg, "-n", name, "--yes"), check=False)
            time.sleep(30)
        raise RuntimeError(f"azure: could not create {itype}")
    def kill(self, h):
        try:
            self.run(self.z("vm", "delete", "-g", self.rg, "-n", h["id"], "--yes"), check=False)
            self.run(self.z("network", "public-ip", "delete", "-g", self.rg, "-n", f"{h['id']}PublicIP"), check=False)
        finally:
            self.untrack(h)
    def sweep(self):
        self.run(self.z("group", "delete", "-n", self.rg, "--yes"), check=False)
        if self.dry:
            return {}
        r = self.run(self.z("group", "exists", "-n", self.rg), check=False)
        q = f"[?tags.{LABEL_K}=='{LABEL_V}'].id"
        r2 = self.run(self.z("resource", "list", "--query", q, "-o", "json"), check=False)
        return {"rg_exists": r.stdout.strip(), "tagged_resources": json.loads(r2.stdout or "[]")}


class AWS(Cloud):
    name = "aws"
    AMI_X86 = "ami-02b7b3fe2905c3a67"          # metricbox2026-x86-us-east-1-20260721
    def __init__(self, a):
        super().__init__(a)
        self.region, self.az = "us-east-1", a.aws_az
        self.ec2 = None
        if not self.dry:
            import boto3
            self.ec2 = boto3.client("ec2", region_name=self.region)
    def preflight(self):
        import boto3
        sq = boto3.client("service-quotas", region_name=self.region)
        lim = sq.get_service_quota(ServiceCode="ec2", QuotaCode="L-1216C47A")["Quota"]["Value"]
        e = boto3.client("ec2", region_name=self.region)
        key = bool(e.describe_key_pairs(KeyNames=["aina2027-exp"])["KeyPairs"])
        ami = e.describe_images(ImageIds=[self.AMI_X86])["Images"][0]["State"]
        acct = boto3.client("sts").get_caller_identity()["Account"]
        return {"ok": lim >= 40 and key and ami == "available", "std_vcpu_quota": lim, "key": key, "ami": ami, "account": acct}
    def setup(self):
        if self.dry:
            print("  DRY aws: describe/create security group aina2027-http (ssh + all traffic within the group)"); self.sg = "sg-DRY"; return
        name = "aina2027-http"
        r = self.ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [name]}])["SecurityGroups"]
        if r:
            self.sg = r[0]["GroupId"]; return
        g = self.ec2.create_security_group(GroupName=name, Description="AINA 2027 HTTP external-client experiment")["GroupId"]
        self.ec2.authorize_security_group_ingress(GroupId=g, IpPermissions=[
            {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
            {"IpProtocol": "-1", "UserIdGroupPairs": [{"GroupId": g}]}])
        self.sg = g
    def launch(self, itype, role):
        kw = dict(ImageId=self.AMI_X86, InstanceType=itype, KeyName="aina2027-exp", MinCount=1, MaxCount=1,
                  SecurityGroupIds=[self.sg], UserData=user_data(role, "aws"), Placement={"AvailabilityZone": self.az},
                  InstanceInitiatedShutdownBehavior="terminate",
                  BlockDeviceMappings=[{"DeviceName": "/dev/sda1",   # July: 30 GB gp3 root (exp_nov/smart_experiment.py); AMI default 20 GB fills up in the suite
                                        "Ebs": {"VolumeSize": 30, "VolumeType": "gp3", "DeleteOnTermination": True}}],
                  TagSpecifications=[{"ResourceType": t, "Tags": [{"Key": "Project", "Value": LABEL_V}, {"Key": "role", "Value": role}]}
                                     for t in ("instance", "volume")])
        if self.dry:
            print(f"  DRY aws: run_instances {itype} {role} ami={self.AMI_X86} az={self.az} shutdown=terminate tag Project={LABEL_V}")
            return {"id": f"i-dry{uuid.uuid4().hex[:6]}", "type": itype, "pub": "203.0.113.3", "priv": "172.31.0.5"}
        for attempt in range(20):
            try:
                iid = self.ec2.run_instances(**kw)["Instances"][0]["InstanceId"]
                h = {"id": iid, "type": itype}; self.track(h)
                self.ec2.get_waiter("instance_running").wait(InstanceIds=[iid])
                d = self.ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]
                h.update(pub=d["PublicIpAddress"], priv=d["PrivateIpAddress"])
                return h
            except Exception as e:
                log(f"aws launch {itype} failed ({e}); retry"); time.sleep(15)
        raise RuntimeError(f"aws: could not launch {itype}")
    def kill(self, h):
        try:
            if not self.dry:
                self.ec2.terminate_instances(InstanceIds=[h["id"]])
        finally:
            self.untrack(h)
    def sweep(self):
        if self.dry:
            print(f"  DRY aws: terminate everything tagged Project={LABEL_V}; list leftover volumes"); return {}
        f = [{"Name": "tag:Project", "Values": [LABEL_V]}]
        r = self.ec2.describe_instances(Filters=f + [{"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}])
        ids = [i["InstanceId"] for x in r["Reservations"] for i in x["Instances"]]
        if ids:
            self.ec2.terminate_instances(InstanceIds=ids)
        vols = self.ec2.describe_volumes(Filters=f + [{"Name": "status", "Values": ["available"]}])["Volumes"]
        return {"instances_terminated_now": ids, "available_tagged_volumes": [v["VolumeId"] for v in vols]}


# ---------------------------------------------------------------- measuring
def ssh(ip, dry):
    if dry:
        return None
    import paramiko
    for _ in range(90):                   # up to ~15 min: GCP/Azure install docker and pull 1.1 GB
        if STOP.is_set():
            raise RuntimeError("stopped")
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
    if c is None:
        print(f"  DRY ssh: {cmd[:160]}"); return ""
    _, o, e = c.exec_command(cmd, timeout=t)
    return o.read().decode() + e.read().decode()


def rps(out):
    return sum(float(x) for x in re.findall(r"Requests per second:\s+([0-9.]+)", out))


def failed(out):
    return sum(int(x) for x in re.findall(r"Failed requests:\s+(\d+)", out))


def ab(n, conc, url, k=False, secs=60):
    one = f"sudo docker run --rm --network host --entrypoint ab {FIND_IMG} {'-k ' if k else ''}-t {secs} -c {conc} -r {url}"
    return " & ".join([one] * n) + " & wait" if n > 1 else one


SETUPS = [("colo_hostnet", 1, 100, False, "server"), ("ext1", 1, 100, False, "client"),
          ("ext4", 4, 25, False, "client"), ("ext1_keepalive", 1, 100, True, "client")]

# Amendment 05/12/2026 (PLANO §9): colo = July's own function, nginx + ab in ONE container on Docker's default
# bridge (demo_local.test_apache_benchmark). run_command is wrapped only to keep ab's raw output.
JULY_COLO = """import sys, json; sys.path.insert(0, '/app')
from demo_local import LocalBenchmarkDemo as D
d = D(); keep = {}
orig = d.run_command
def rc(cmd, *a, **k):
    r = orig(cmd, *a, **k)
    if cmd.startswith('ab '):
        keep['out'] = r[1]
    return r
d.run_command = rc
r = d.test_apache_benchmark()
print(keep.get('out', ''))
print('JULYCOLO ' + json.dumps({'score': r.get('score'), 'status': r.get('status'), 'duration': r.get('duration')}))
"""
JULY_COLO_CMD = ("sudo docker stop web >/dev/null 2>&1; sudo docker run -i --rm --entrypoint python3 " + FIND_IMG
                 + " - <<'PYEOF'\n" + JULY_COLO + "PYEOF\nsudo docker start web >/dev/null; sleep 2")
STAT_CMD = "head -1 /proc/stat"
SPEED_CMD = ("sudo docker run --rm --entrypoint sysbench " + FIND_IMG
             + " cpu --threads=1 --cpu-max-prime=20000 --time=10 run | grep 'events per second'")


def steal(stat_line):
    """(steal, total) jiffies from the 'cpu' line of /proc/stat."""
    v = [int(x) for x in stat_line.split()[1:]]
    return (v[7] if len(v) > 7 else 0), sum(v)


def measure(cl, sv, h, a):
    cpu_raw = sh(sv, CPU_CMD).strip()
    cpu = json.loads(cpu_raw) if cpu_raw.startswith("{") else {}
    rec = {"cpu": cpu.get("model_name"), "cpu_info": cpu, "on_july_cpu": on_july_cpu(h["type"], cpu) if not a.dry_run else None,
           "kernel": cpu.get("kernel"),
           "image_id": sh(sv, f"sudo docker inspect --format '{{{{.Id}}}}' {FIND_IMG}").strip()}
    rtt = re.search(r"= [0-9.]+/([0-9.]+)/", sh(cl, f"ping -c 5 -q {h['priv']}"))
    rec["rtt_ms"] = float(rtt.group(1)) if rtt else None
    raw = {"cpuinfo": sh(sv, "cat /proc/cpuinfo"), "lscpu": sh(sv, "lscpu")}
    sp = re.search(r"events per second:\s+([0-9.]+)", sh(sv, SPEED_CMD, t=120))
    rec["sysbench_1t_eps"] = float(sp.group(1)) if sp else None
    def run(name, cmd, where):
        s0 = sh(sv, STAT_CMD).strip(); t0 = time.time()
        out = sh(sv if where == "server" else cl, cmd, t=a.secs + 180)
        rec[f"{name}_wall_s"] = round(time.time() - t0, 1)
        st0, tot0 = steal(s0) if s0.startswith("cpu") else (0, 0)
        s1 = sh(sv, STAT_CMD).strip(); st1, tot1 = steal(s1) if s1.startswith("cpu") else (0, 0)
        rec[f"{name}_steal_pct"] = round(100 * (st1 - st0) / (tot1 - tot0), 2) if tot1 > tot0 else None
        rec[f"{name}_rps"], rec[f"{name}_failed"], raw[name] = rps(out), failed(out), out
        return out
    o = run("colo", JULY_COLO_CMD, "server")
    j = re.search(r"JULYCOLO (\{.*\})", o)
    rec["colo_status"] = json.loads(j.group(1)).get("status") if j else None
    if j and not rec["colo_rps"]:
        rec["colo_rps"] = json.loads(j.group(1)).get("score") or 0
    for name, n, conc, k, where in SETUPS:
        url = "http://localhost:8080/index.html" if where == "server" else f"http://{h['priv']}:8080/index.html"
        run(name, ab(n, conc, url, k, a.secs), where)
    rec["nginx_procs"] = sh(sv, "ps -C nginx --no-headers | wc -l").strip()
    rec["vulnerabilities"] = sh(sv, "grep -r . /sys/devices/system/cpu/vulnerabilities/ | sed 's|.*/||'").strip().splitlines()
    return rec, raw


def stream(cloud, stype, a, out):
    """One client for this server type; servers one after the other, next one booting during the measurement."""
    ctype = CLIENT_TYPE[cloud.name]
    ch = cloud.launch(ctype, "client")
    log(f"{cloud.name}/{stype}: client {ch['id']} ({ctype})")
    pool = ThreadPoolExecutor(1)
    nxt = None
    try:
        cl = ssh(ch["pub"], a.dry_run)
        ccpu = sh(cl, CPU_CMD).strip()
        ok = used = 0
        nxt = pool.submit(cloud.launch, stype, "server")
        while ok < a.n and used < a.max and not STOP.is_set():
            if nxt is None:                         # previous server off the July CPU or failed, none prefetched
                nxt = pool.submit(cloud.launch, stype, "server")
            h = nxt.result(); nxt = None; used += 1
            if ok + 1 < a.n and used < a.max:      # boot the next one now; dropped if not needed
                nxt = pool.submit(cloud.launch, stype, "server")
            try:
                sv = ssh(h["pub"], a.dry_run)
                rec, raw = measure(cl, sv, h, a)
                rec = {"cloud": cloud.name, "type": stype, "rep": used - 1, "server": h["id"], "client": ctype,
                       "client_cpu": (json.loads(ccpu).get("model_name") if ccpu.startswith("{") else None),
                       "zone": getattr(cloud, "zone", None) or getattr(cloud, "az", None) or getattr(cloud, "loc", None), "ppg": bool(getattr(cloud, "ppg", False)),
                       **rec, "t": datetime.now(timezone.utc).isoformat()}
                if a.n2_mode and stype.startswith("n2-") and rec.get("sysbench_1t_eps") is not None:
                    slow = rec["sysbench_1t_eps"] < 800      # host lottery (C0 Table III): slow ~444, fast ~1105
                    rec["n2_mode"] = "slow" if slow else "fast"
                    rec["on_july_cpu"] = bool(rec["on_july_cpu"]) and rec["n2_mode"] == a.n2_mode
                if rec["on_july_cpu"] or a.dry_run:
                    ok += 1
                log(f"{cloud.name}/{stype} rep {used - 1}: july_cpu={rec['on_july_cpu']} cpu={rec['cpu']} "
                    f"1t={rec.get('sysbench_1t_eps')} colo={rec['colo_rps']:.0f} hostnet={rec['colo_hostnet_rps']:.0f} ext1={rec['ext1_rps']:.0f} ext4={rec['ext4_rps']:.0f} ka={rec['ext1_keepalive_rps']:.0f} "
                    f"[{ok}/{a.n} on July CPU, {used}/{a.max} used]")
                if not a.dry_run:
                    with LOCK:
                        out.write(json.dumps(rec) + "\n"); out.flush()
                        rd = os.path.join(a.raw_dir, f"{cloud.name}_{stype}_{used - 1}_{h['id']}.json")
                        json.dump(raw, open(rd, "w"))
                if sv is not None:
                    sv.close()
            except Exception as e:
                log(f"{cloud.name}/{stype} rep {used - 1} failed: {e}")
            finally:
                cloud.kill(h)
        if ok < a.n:
            log(f"{cloud.name}/{stype}: only {ok} servers on the July CPU after {used} (max {a.max})")
    finally:
        if nxt is not None:
            try:
                cloud.kill(nxt.result())
            except Exception as e:
                log(f"{cloud.name}/{stype}: prefetched server failed: {e}")
        pool.shutdown(wait=True)
        cloud.kill(ch)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clouds", default="gcp,azure,aws")
    ap.add_argument("--types", default="", help="override, e.g. gcp=n2-standard-2;aws=m6a.large")
    ap.add_argument("--n", type=int, default=10, help="servers on the July CPU per type")
    ap.add_argument("--max", type=int, default=20, help="max servers per type")
    ap.add_argument("--secs", type=int, default=60, help="seconds per ab setup")
    ap.add_argument("--smoke", action="store_true", help="1 server, first type of each cloud")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--preflight", action="store_true", help="read-only: logins, quotas, network, images")
    ap.add_argument("--confirm-create", action="store_true", help="required to create anything (Breno's OK in chat)")
    ap.add_argument("--gcp-project"); ap.add_argument("--gcp-account"); ap.add_argument("--gcp-zone", default="us-east1-b")
    ap.add_argument("--az-subscription"); ap.add_argument("--az-location", default="westus2"); ap.add_argument("--az-rg")
    ap.add_argument("--az-ppg", action="store_true", help="Azure: put client and servers in one proximity placement group")
    ap.add_argument("--aws-az", default="us-east-1b")
    ap.add_argument("--out", default=os.path.join(HERE, "http_ext_multi.jsonl"))
    ap.add_argument("--n2-mode", choices=["slow", "fast"], help="n2 counts toward --n only in this host mode (July = slow)")
    a = ap.parse_args()
    if not (a.dry_run or a.preflight or a.confirm_create):
        sys.exit("refusing: pass --dry-run, --preflight, or --confirm-create (only with Breno's OK)")
    if a.smoke:
        a.n, a.max = 1, 2
        if a.out == os.path.join(HERE, "http_ext_multi.jsonl"):
            a.out = os.path.join(HERE, "http_smoke.jsonl")
    types = dict(DEFAULT_TYPES)
    for kv in filter(None, a.types.split(";")):
        k, v = kv.split("="); types[k.strip()] = v.strip()
    clouds = [{"gcp": GCP, "azure": Azure, "aws": AWS}[c](a) for c in a.clouds.split(",")]

    if a.preflight:
        a.dry_run = False
        allok = True
        for c in clouds:
            try:
                r = c.preflight()
            except Exception as e:
                r = {"ok": False, "err": str(e)[:300]}
            allok &= bool(r.get("ok")); log(f"preflight {c.name}: {json.dumps(r)}")
        log(f"key {KEY_PATH}: {'ok' if os.path.exists(KEY_PATH) else 'MISSING'}")
        log("PREFLIGHT " + ("OK" if allok else "NOT READY"))
        sys.exit(0 if allok else 1)

    a.raw_dir = os.path.join(os.path.dirname(a.out), "raw_" + os.path.basename(a.out).replace(".jsonl", ""))
    if not a.dry_run:
        os.makedirs(a.raw_dir, exist_ok=True)
    out = open(a.out, "a") if not a.dry_run else open(os.devnull, "w")
    for c in clouds:
        if hasattr(c, "setup"):
            c.setup()
    jobs = [(c, t) for c in clouds for t in (types[c.name].split(",")[:1] if a.smoke else types[c.name].split(","))]
    log(f"plan: {[(c.name, t) for c, t in jobs]} n={a.n} max={a.max} secs={a.secs} out={a.out}")
    ths = [threading.Thread(target=stream, args=(c, t, a, out), name=f"{c.name}/{t}") for c, t in jobs]
    try:
        for t in ths:
            t.start(); time.sleep(0 if a.dry_run else 5)
        while any(t.is_alive() for t in ths):
            for t in ths:
                t.join(timeout=1)
    except KeyboardInterrupt:
        log("interrupted: stopping streams, then sweeping"); STOP.set()
        for t in ths:
            t.join(timeout=600)
    finally:
        sweep = {}
        for c in clouds:
            with LOCK:
                left = list(c.live.values())
            for h in left:
                c.kill(h)
            try:
                sweep[c.name] = c.sweep()
            except Exception as e:
                sweep[c.name] = {"error": str(e)[:300]}
        log(f"SWEEP {json.dumps(sweep)}")
        if not a.dry_run:
            json.dump({"t": datetime.now(timezone.utc).isoformat(), "sweep": sweep},
                      open(a.out.replace(".jsonl", "_sweep.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
