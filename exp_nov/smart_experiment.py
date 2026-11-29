#!/usr/bin/env python3
"""
MetricBox Smart Experiment Runner
=================================
Provisiona instâncias EC2, roda benchmarks via container Docker,
e agrupa resultados por CPU model. Quando um grupo (instance_type, cpu_model)
atinge 30 runs, para de provisionar para aquela CPU.

Uso:
    python3 smart_experiment.py --key-name metricbox-key --runs 30
    python3 smart_experiment.py --key-name metricbox-key --instance-type m6a.large --runs 5  # teste rápido
"""

import boto3
import paramiko
import json
import re
import os
import sys
import time
import argparse
import statistics
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from collections import defaultdict
from pathlib import Path

# ==============================================================================
# Configuração
# ==============================================================================

CONFIG_FILE = Path(__file__).parent / "experiment_config.json"
with open(CONFIG_FILE) as _f:
    _FULL_CONFIG = json.load(_f)

AWS_CONFIG = _FULL_CONFIG["aws"]
DOCKER_IMAGES = _FULL_CONFIG["docker_images"]
# Experimento de disco controlado (artigo/PLANO_EXPERIMENTO_DISCO.md). Ver §4.3.
DISK_TIERS = _FULL_CONFIG.get("disk_tiers", {})

# AMIs customizadas (geradas por create_ami.py)
AMI_CONFIG_FILE = Path(__file__).parent / "ami_config.json"
_custom_amis = {}
if AMI_CONFIG_FILE.exists():
    with open(AMI_CONFIG_FILE) as _f:
        _custom_amis = json.load(_f)


def build_instance_configs(region):
    """Constrói INSTANCE_CONFIGS para uma região específica."""
    region_config = AWS_CONFIG["regions"].get(region, {})

    # Determinar AMIs (customizada > base)
    ami_x86 = (_custom_amis.get(f"ami_x86_{region}") or
               region_config.get("custom_ami_x86") or
               region_config.get("base_ami_x86", ""))
    ami_arm = (_custom_amis.get(f"ami_arm64_{region}") or
               region_config.get("custom_ami_arm") or
               region_config.get("base_ami_arm", ""))
    using_custom = bool(_custom_amis.get(f"ami_x86_{region}") or region_config.get("custom_ami_x86"))

    configs = {}
    for inst_type, inst_data in AWS_CONFIG["instances"].items():
        ami = ami_arm if inst_data["arch"] == "arm64" else ami_x86
        configs[inst_type] = {
            "arch": inst_data["arch"],
            "ami": ami,
            "vcpus": inst_data["vcpus"],
            "ram": f"{inst_data['ram_gb']} GiB",
        }

    return configs, using_custom, ami_x86, ami_arm

MAX_PROVISION_ATTEMPTS = 50  # máx tentativas antes de desistir de uma instância
SSH_TIMEOUT = 120             # segundos esperando SSH ficar disponível
BENCHMARK_TIMEOUT = 1800      # segundos esperando benchmark completar (I/O 16G + OLTP 1M rows)


def log(msg, level="INFO"):
    icons = {"INFO": "ℹ️", "OK": "✅", "WARN": "⚠️", "ERR": "❌", "RUN": "🚀"}
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {icons.get(level, 'ℹ️')}  {msg}", flush=True)


class SmartExperimentRunner:
    def __init__(self, key_name, key_path, region="us-east-1", security_group=None,
                 target_runs=30, results_dir=None, blast=1, data_disk=None,
                 disk_tests="io_rand_read_iops,oltp_postgresql", disk_image=None,
                 docker_image=None, container_env=None):
        self.region = region
        self.az = f"{region}a"
        self.ec2 = boto3.client("ec2", region_name=region)
        self.key_name = key_name
        self.key_path = key_path
        self.security_group = security_group
        (self.instance_configs, self.using_custom_ami,
         self.ami_x86, self.ami_arm) = build_instance_configs(region)
        self.target_runs = target_runs
        self.blast = blast
        # Tier de disco de dados dedicado ("hdd"|"ssd3000"|"ssd6000") ou None
        # (default = comportamento atual, sem disco extra). Ver DISK_TIERS acima
        # e PLANO_EXPERIMENTO_DISCO.md §4.3.
        self.data_disk = data_disk
        self.disk_tests = disk_tests
        self.disk_image = disk_image or "metricbox2026/metricbox2026-x86:disk"
        self.docker_image_override = docker_image
        # Envs extras para o container (ex.: MBX_TESTS, MBX_HTTP_CLIENTS,
        # MBX_COMPOSITE_MODE) em runs SEM --data-disk.
        self.container_env = container_env or ""
        self._lock = threading.Lock()

        if results_dir is None:
            results_dir = f"experiment_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.results_dir = Path(results_dir)
        self.results_dir.mkdir(parents=True, exist_ok=True)

        # Tracking: {(instance_type, cpu_model): [json_paths]}
        self.completed = defaultdict(list)
        # Tracking: {instance_type: {cpu_model: count}}
        self.cpu_distribution = defaultdict(lambda: defaultdict(int))
        # Total attempts per instance type
        self.attempts = defaultdict(int)

    def setup_security_group(self):
        """Cria security group se não fornecido."""
        if self.security_group:
            log(f"Usando security group: {self.security_group}")
            return

        sg_name = f"metricbox-audit-{int(time.time())}"
        resp = self.ec2.create_security_group(
            GroupName=sg_name,
            Description="MetricBox benchmark audit - auto-created"
        )
        self.security_group = resp["GroupId"]
        self.ec2.authorize_security_group_ingress(
            GroupId=self.security_group,
            IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                "IpRanges": [{"CidrIp": "0.0.0.0/0"}]
            }]
        )
        log(f"Security group criado: {self.security_group}", "OK")

    def get_docker_image(self, arch):
        # --docker-image sobrescreve a imagem para runs SEM disco (usado pela
        # carga composta, que exige o demo_local.py com test_composite_mix).
        if getattr(self, "docker_image_override", None) and not self.data_disk:
            return self.docker_image_override
        # Experimento de disco (--data-disk): usa a imagem :disk (x86, Intel-only)
        # que tem o suporte MBX_DISK_PATH/MBX_TESTS. A :latest NÃO tem esse código.
        if self.data_disk:
            return self.disk_image
        return DOCKER_IMAGES.get(arch, DOCKER_IMAGES["x86_64"])

    def _arch_for(self, instance_type):
        """Arch de instance_type, com fallback x86_64 para tipos fora do
        catálogo principal (instâncias dedicadas de disk_tiers, sempre Intel)."""
        cfg = self.instance_configs.get(instance_type)
        if cfg:
            return cfg["arch"]
        # Tipo fora do catálogo (variantes de scaling: m7g.2xlarge, c6i.xlarge...).
        # Convenção AWS: a letra após o dígito de geração indica o processador --
        # 'g' = Graviton (arm64); 'a'=AMD, 'i'=Intel, sem-letra=Intel (todos x86_64).
        import re as _re
        _m = _re.match(r"^[a-z]+\d+([a-z]*)", instance_type.split(".")[0])
        return "arm64" if (_m and "g" in _m.group(1)) else "x86_64"

    def _disk_spec(self):
        """Spec do disco de dados dedicado (AWS) para self.data_disk, ou None
        se nenhum tier foi pedido (default — comportamento atual)."""
        if not self.data_disk:
            return None
        return DISK_TIERS.get(self.data_disk, {}).get("aws")

    def _disk_userdata_block(self):
        """Bloco de userdata (format+mount) + flags extras do `docker run` para
        o disco de dados dedicado. Retorna ("", "") se --data-disk não foi usado
        (comportamento idêntico ao atual). Ver PLANO_EXPERIMENTO_DISCO.md §4.2/§4.3."""
        disk_spec = self._disk_spec()
        if not disk_spec:
            return "", ""

        device_name = disk_spec.get("device_name", "/dev/sdf")
        # Em instâncias Nitro o device nomeado (/dev/sdf) raramente existe; a
        # descoberta real acontece no bloco abaixo (NVMe que não contém a raiz),
        # com guarda que aborta se o mount não cair no volume anexado.
        mount_block = f"""
# --- Disco de dados dedicado (tier={self.data_disk}) — PLANO_EXPERIMENTO_DISCO.md §4.3 ---
# Descoberta robusta: o nome /dev/sdf raramente existe em Nitro, e assumir
# /dev/nvme1n1 falhou em Graviton (o mount caiu na RAIZ e o benchmark mediu o
# disco root sem avisar). Procuramos o NVMe que NÃO contém a raiz.
ROOTDEV=$(findmnt -no SOURCE / | sed 's/\\[.*//')
DEV=$(readlink -f {device_name} 2>/dev/null)
if [ -z "$DEV" ] || [ ! -b "$DEV" ]; then
  DEV=""
  for i in $(seq 1 60); do
    for cand in /dev/nvme*n1; do
      [ -b "$cand" ] || continue
      case "$ROOTDEV" in "$cand"*) continue;; esac
      DEV="$cand"; break
    done
    [ -n "$DEV" ] && break
    sleep 2
  done
fi
if [ -z "$DEV" ] || [ ! -b "$DEV" ]; then echo "MBX_FATAL: data disk not found"; exit 1; fi
mkfs.ext4 -F "$DEV" || {{ echo "MBX_FATAL: mkfs failed on $DEV"; exit 1; }}
mkdir -p /mnt/diskbench
mount -o noatime "$DEV" /mnt/diskbench || {{ echo "MBX_FATAL: mount failed"; exit 1; }}
# Guarda: sem esta checagem o experimento produz dado INVÁLIDO em silêncio,
# medindo o disco root como se fosse o tier anexado.
MNTDEV=$(findmnt -no SOURCE /mnt/diskbench | sed 's/\\[.*//')
if [ "$MNTDEV" != "$DEV" ]; then echo "MBX_FATAL: /mnt/diskbench on $MNTDEV, expected $DEV"; exit 1; fi
chmod 1777 /mnt/diskbench

# --- Pré-estágio dos inputs + purga de page cache ---
# Os inputs que os benchmarks "não disk-bound" leem (vídeo 2MB, ONNX 26MB,
# GGUF 429MB) cabem folgados na RAM da m6i.large (8GiB). Se o container os
# copiasse para o disco de dados e em seguida os lesse, a leitura viria da RAM
# e o resultado seria um NULO FABRICADO. Então copiamos aqui, ANTES, e
# derrubamos o cache — o container detecta que já estão lá (mesmo tamanho) e
# não recopia (demo_local.py:stage_disk_inputs), forçando leitura fria do disco.
mkdir -p /mnt/diskbench/scratch
docker pull {self.disk_image}
docker run --rm -v /mnt/diskbench:/mnt/diskbench --entrypoint sh {self.disk_image} -c \\
  'cp -f /app/video.mp4 /app/models/resnet50-int8.onnx /app/models/llm.gguf /mnt/diskbench/scratch/ 2>/dev/null; ls -la /mnt/diskbench/scratch/'
sync
if echo 3 > /proc/sys/vm/drop_caches; then CACHE_STATE=dropped; else CACHE_STATE=drop_failed; fi
echo "DROP_CACHES=$CACHE_STATE"
# Marcador lido pelo container e gravado no JSON: sem ele o nulo dos benchmarks
# sem I/O na região cronometrada não teria controle de validade (leitura fria).
echo "$CACHE_STATE" > /mnt/diskbench/scratch/.drop_caches
"""
        docker_flags = (
            " -v /mnt/diskbench:/mnt/diskbench -e MBX_DISK_PATH=/mnt/diskbench "
            f"-e MBX_TESTS={self.disk_tests} -e MBX_DISK_TIER={self.data_disk}"
        )
        return mount_block, docker_flags

    def _extra_env_flags(self):
        """`-e K=V` para cada par de --container-env (separados por vírgula)."""
        if not self.container_env:
            return ""
        # separa só nas vírgulas seguidas de CHAVE= (o valor de MBX_TESTS tem vírgulas)
        pairs = [p.strip() for p in re.split(r",(?=[A-Za-z_][A-Za-z0-9_]*=)", self.container_env) if p.strip()]
        return "".join(f" -e {p}" for p in pairs)

    def generate_userdata(self, instance_type, arch):
        """Script que roda na instância EC2 ao iniciar.
        Com AMI customizada: Docker e imagem já estão instalados.
        Com AMI base: instala Docker e puxa imagem primeiro.

        Se self.data_disk estiver setado, injeta format+mount do disco de dados
        ANTES do `docker run` e acrescenta -v/-e para o container (MBX_DISK_PATH,
        MBX_TESTS restrito a io+oltp, MBX_DISK_TIER). Sem --data-disk (default),
        disk_block/disk_docker_flags são strings vazias — comportamento idêntico
        ao atual.
        """
        docker_image = self.get_docker_image(arch)
        disk_block, disk_docker_flags = self._disk_userdata_block()
        disk_docker_flags += self._extra_env_flags()

        # Variáveis de ambiente para identificar a instância dentro do container
        # (o metadata service do EC2 não é acessível de dentro do Docker por padrão)
        aws_env = (
            f"-e AWS_INSTANCE_TYPE={instance_type} "
            f"-e AWS_REGION={self.region} "
            f"-e AWS_ZONE={self.az} "
            f"-e AWS_PROVIDER=aws "
            f"-e AWS_INSTANCE_ID=$(TOKEN=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 21600' 2>/dev/null) && curl -s -H \"X-aws-ec2-metadata-token: $TOKEN\" http://169.254.169.254/latest/meta-data/instance-id 2>/dev/null || echo unknown)"
        )

        if self.using_custom_ami:
            return f"""#!/bin/bash
set -x
exec > /var/log/metricbox.log 2>&1
echo "=== MetricBox Benchmark (Custom AMI) ==="
echo "Instance: {instance_type}"
echo "Date: $(date -Iseconds)"

sudo systemctl start docker
sleep 2
{disk_block}
# AINA 2027 Nov rerun: use the image baked into the 2026-07-21 AMI (no pull),
# so the suite is the one of the July campaign.
mkdir -p /tmp/results
IMG=$(sudo docker images --format '{{{{.Repository}}}}:{{{{.Tag}}}}' | grep -m1 metricbox2026)
echo "IMAGE_USED=$IMG"
sudo docker image inspect "$IMG" --format '{{{{.Id}}}}' > /tmp/results/IMAGE_ID.txt
sudo docker run --rm -v /tmp/results:/app/output {aws_env}{disk_docker_flags} "$IMG"
touch /tmp/results/DONE
"""
        else:
            return f"""#!/bin/bash
set -x
exec > /var/log/metricbox.log 2>&1
echo "=== MetricBox Benchmark (Base AMI) ==="
echo "Instance: {instance_type}"
echo "Date: $(date -Iseconds)"

apt-get update -y
apt-get install -y docker.io
systemctl start docker
sleep 3
{disk_block}
docker pull {docker_image}
mkdir -p /tmp/results
docker run --rm -v /tmp/results:/app/output {aws_env}{disk_docker_flags} {docker_image}
touch /tmp/results/DONE
"""

    def launch_instance(self, instance_type):
        """Lança uma EC2 e retorna (instance_id, public_ip) ou (None, None)."""
        cfg = self.instance_configs.get(instance_type)
        if cfg is None:
            # Tipo fora do catálogo do sweep principal (variantes de scaling
            # 4/8-vCPU). Detecta a arquitetura pela família (_arch_for: Graviton
            # 'g' => arm64) e escolhe a AMI correspondente já resolvida p/ a região.
            arch = self._arch_for(instance_type)
            cfg = {"arch": arch, "ami": self.ami_arm if arch == "arm64" else self.ami_x86}

        block_devices = [{
            "DeviceName": "/dev/sda1",
            "Ebs": {"VolumeSize": 30, "VolumeType": "gp3", "DeleteOnTermination": True}
        }]
        disk_spec = self._disk_spec()
        if disk_spec:
            ebs_data = {
                "VolumeSize": disk_spec["size_gb"],
                "VolumeType": disk_spec["volume_type"],
                "DeleteOnTermination": True,
            }
            if disk_spec["volume_type"] == "gp3":
                # Iops/Throughput só são aceitos pela API para gp3 (st1 não aceita)
                if "iops" in disk_spec:
                    ebs_data["Iops"] = disk_spec["iops"]
                if "throughput_mbps" in disk_spec:
                    ebs_data["Throughput"] = disk_spec["throughput_mbps"]
            block_devices.append({
                "DeviceName": disk_spec.get("device_name", "/dev/sdf"),
                "Ebs": ebs_data,
            })

        try:
            import base64
            userdata = self.generate_userdata(instance_type, cfg["arch"])

            resp = self.ec2.run_instances(
                ImageId=cfg["ami"],
                InstanceType=instance_type,
                KeyName=self.key_name,
                SecurityGroupIds=[self.security_group],
                Placement={"AvailabilityZone": self.az},
                UserData=userdata,
                MinCount=1, MaxCount=1,
                InstanceInitiatedShutdownBehavior="terminate",
                BlockDeviceMappings=block_devices,
                TagSpecifications=[{
                    "ResourceType": "instance",
                    "Tags": [{"Key": "Name", "Value": f"MetricBox-{instance_type}"}]
                }]
            )
            iid = resp["Instances"][0]["InstanceId"]

            # Esperar running
            waiter = self.ec2.get_waiter("instance_running")
            waiter.wait(InstanceIds=[iid])

            desc = self.ec2.describe_instances(InstanceIds=[iid])
            ip = desc["Reservations"][0]["Instances"][0].get("PublicIpAddress")

            return iid, ip

        except Exception as e:
            log(f"Falha ao lançar {instance_type}: {e}", "ERR")
            return None, None

    def build_and_run_arm64(self, ip):
        """Para ARM64: envia arquivos, builda e roda o container na instância."""
        container_dir = Path(__file__).parent.parent / "CONTAINER"

        files_to_send = [
            "Dockerfile.arm64", "demo_local.py", "container_entrypoint.sh",
            "custom_benchmarks.sh", "run_specific_tests.sh", "video.mp4",
            "test_output_format.py", "test_postgres_setup.py",
            "test_postgresql_ready.py", "test_video_download.py"
        ]

        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            ssh.connect(ip, username="ubuntu", key_filename=self.key_path, timeout=30)

            # Esperar Docker estar pronto (instalado via UserData)
            log(f"  ARM64: Esperando Docker ficar pronto...")
            for _ in range(30):
                _, stdout, _ = ssh.exec_command("test -f /tmp/docker_ready && echo YES")
                if stdout.read().decode().strip() == "YES":
                    break
                time.sleep(10)
            else:
                log(f"  ARM64: Docker não ficou pronto a tempo", "WARN")
                ssh.close()
                return False

            # Criar diretório de build
            ssh.exec_command("mkdir -p /tmp/metricbox_build")
            time.sleep(1)

            # Enviar arquivos
            sftp = ssh.open_sftp()
            for fname in files_to_send:
                local_path = container_dir / fname
                if local_path.exists():
                    remote_path = f"/tmp/metricbox_build/{fname}"
                    log(f"  ARM64: Enviando {fname}...")
                    sftp.put(str(local_path), remote_path)
            sftp.close()

            # Build do container na instância ARM64
            log(f"  ARM64: Building container (pode levar ~3 min)...")
            build_cmd = (
                "cd /tmp/metricbox_build && "
                "sudo docker build -t metricbox:arm64 -f Dockerfile.arm64 . "
                ">> /var/log/metricbox-build.log 2>&1"
            )
            _, stdout, stderr = ssh.exec_command(build_cmd, timeout=600)
            exit_code = stdout.channel.recv_exit_status()

            if exit_code != 0:
                log(f"  ARM64: Build falhou (exit {exit_code})", "ERR")
                ssh.close()
                return False

            log(f"  ARM64: Build OK, executando benchmark...")

            # Rodar benchmark usando imagem DockerHub (não imagem local buildada)
            arm64_image = DOCKER_IMAGES.get("arm64", DOCKER_IMAGES["x86_64"])
            run_cmd = (
                "sudo mkdir -p /tmp/results && "
                f"sudo docker pull {arm64_image} && "
                f"sudo docker run --rm -v /tmp/results:/app/output {arm64_image} "
                ">> /var/log/metricbox-run.log 2>&1 && "
                "touch /tmp/results/DONE"
            )
            _, stdout, stderr = ssh.exec_command(run_cmd, timeout=600)
            exit_code = stdout.channel.recv_exit_status()

            ssh.close()

            if exit_code != 0:
                log(f"  ARM64: Benchmark falhou (exit {exit_code})", "ERR")
                return False

            return True

        except Exception as e:
            log(f"  ARM64: Erro - {e}", "ERR")
            return False

    def wait_for_ssh(self, ip):
        """Espera SSH ficar disponível."""
        deadline = time.time() + SSH_TIMEOUT
        while time.time() < deadline:
            try:
                ssh = paramiko.SSHClient()
                ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                ssh.connect(ip, username="ubuntu", key_filename=self.key_path,
                            timeout=10, auth_timeout=10)
                ssh.close()
                return True
            except:
                time.sleep(10)
        return False

    def wait_for_benchmark(self, ip):
        """Espera o benchmark completar (arquivo DONE aparecer)."""
        deadline = time.time() + BENCHMARK_TIMEOUT
        while time.time() < deadline:
            try:
                ssh = paramiko.SSHClient()
                ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                ssh.connect(ip, username="ubuntu", key_filename=self.key_path,
                            timeout=10)
                _, stdout, _ = ssh.exec_command("test -f /tmp/results/DONE && echo YES")
                result = stdout.read().decode().strip()
                ssh.close()
                if result == "YES":
                    return True
            except:
                pass
            time.sleep(20)
        return False

    def collect_results(self, ip, instance_type, run_num):
        """Coleta JSON de resultado e retorna (cpu_model, json_path) ou (None, None)."""
        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            ssh.connect(ip, username="ubuntu", key_filename=self.key_path, timeout=10)

            # Listar JSONs
            _, stdout, _ = ssh.exec_command("ls /tmp/results/*.json 2>/dev/null")
            json_files = stdout.read().decode().strip().split("\n")
            json_files = [f for f in json_files if f.strip()]

            if not json_files:
                log(f"  Nenhum JSON encontrado em {ip}", "WARN")
                ssh.close()
                return None, None

            # Baixar o JSON principal
            remote_path = json_files[0]
            sftp = ssh.open_sftp()

            inst_dir = self.results_dir / instance_type
            inst_dir.mkdir(exist_ok=True)

            local_name = f"{instance_type}-run{run_num:03d}-{int(time.time())}.json"
            local_path = inst_dir / local_name

            sftp.get(remote_path, str(local_path))
            sftp.close()
            ssh.close()

            # Ler JSON e extrair cpu_model
            with open(local_path) as f:
                data = json.load(f)

            cpu_model = data.get("system_info", {}).get("cpu_model", "Unknown")

            return cpu_model, local_path

        except Exception as e:
            log(f"  Erro ao coletar resultados: {e}", "ERR")
            return None, None

    def terminate_instance(self, instance_id):
        """Termina uma instância EC2."""
        try:
            self.ec2.terminate_instances(InstanceIds=[instance_id])
        except:
            pass

    def write_disk_metadata(self, instance_id, instance_type):
        """Consulta a API AWS pelo(s) volume(s) anexado(s) e grava disk_metadata
        com o que foi REALMENTE provisionado (tipo/IOPS/throughput) — §4.2 do
        plano. No-op se --data-disk não foi usado. Chamado ANTES do teardown
        (describe_volumes precisa da instância ainda existir/anexada)."""
        if not self.data_disk:
            return
        try:
            resp = self.ec2.describe_volumes(
                Filters=[{"Name": "attachment.instance-id", "Values": [instance_id]}]
            )
            volumes = []
            for v in resp.get("Volumes", []):
                volumes.append({
                    "volume_id": v.get("VolumeId"),
                    "volume_type": v.get("VolumeType"),
                    "size_gb": v.get("Size"),
                    "iops": v.get("Iops"),
                    "throughput_mbps": v.get("Throughput"),
                    "devices": [a.get("Device") for a in v.get("Attachments", [])],
                })
            meta = {
                "provider": "aws",
                "tier": self.data_disk,
                "instance_type": instance_type,
                "instance_id": instance_id,
                "region": self.region,
                "queried_at": datetime.now().isoformat(),
                "volumes": volumes,
            }
            out_path = self.results_dir / f"disk_metadata_{instance_id}.json"
            with open(out_path, "w") as f:
                json.dump(meta, f, indent=2)
            log(f"  disk_metadata salvo: {out_path.name}", "OK")
        except Exception as e:
            log(f"  Falha ao gravar disk_metadata para {instance_id}: {e}", "WARN")

    def get_cpu_counts(self, instance_type):
        """Retorna dict {cpu_model: n_completed} para este instance_type."""
        counts = {}
        for (it, cpu), paths in self.completed.items():
            if it == instance_type:
                counts[cpu] = len(paths)
        return counts

    def _run_one_instance(self, instance_type, run_num, stop_flag):
        """Ciclo completo de uma instância (thread-safe). Retorna (cpu_model, json_path) ou (None, None)."""
        if stop_flag[0]:
            return None, None

        arch = self._arch_for(instance_type)
        iid, ip = self.launch_instance(instance_type)
        if not iid:
            return None, None

        log(f"  [{instance_type}] #{run_num} lançado: {iid} ({ip})")
        try:
            if not self.wait_for_ssh(ip):
                return None, None

            if arch == "arm64" and not self.using_custom_ami:
                if not self.build_and_run_arm64(ip):
                    return None, None
            else:
                if not self.wait_for_benchmark(ip):
                    log(f"  [{instance_type}] #{run_num} timeout", "WARN")
                    return None, None

            cpu_model, json_path = self.collect_results(ip, instance_type, run_num)
            return cpu_model, json_path
        finally:
            # grava disk_metadata (no-op sem --data-disk) ANTES do teardown:
            # describe_volumes exige o volume ainda anexado à instância.
            self.write_disk_metadata(iid, instance_type)
            self.terminate_instance(iid)

    def run_instance_type_blast(self, instance_type):
        """Lança self.blast instâncias em paralelo até target_runs para qualquer CPU."""
        log(f"{'='*60}")
        log(f"Iniciando {instance_type} — blast={self.blast}", "RUN")
        log(f"{'='*60}")

        stop_flag = [False]
        run_counter = [0]
        (self.results_dir / instance_type).mkdir(exist_ok=True)

        def worker():
            with self._lock:
                run_counter[0] += 1
                run_num = run_counter[0]
                self.attempts[instance_type] += 1

            cpu_model, json_path = self._run_one_instance(instance_type, run_num, stop_flag)
            if not cpu_model:
                return

            with self._lock:
                key = (instance_type, cpu_model)
                current = len(self.completed[key])
                if current >= self.target_runs:
                    log(f"  [{instance_type}] {cpu_model[:35]} já tem {self.target_runs} — descartado", "WARN")
                    os.remove(json_path)
                    return
                self.completed[key].append(str(json_path))
                self.cpu_distribution[instance_type][cpu_model] += 1
                new_count = current + 1
                log(f"  [{instance_type}] {cpu_model[:45]} → {new_count}/{self.target_runs}", "OK")
                counts = {cpu: len(p) for (it, cpu), p in self.completed.items() if it == instance_type}
                if any(c >= self.target_runs for c in counts.values()):
                    stop_flag[0] = True

        max_attempts = self.target_runs + max(self.blast * 2, 20)
        submitted = 0
        with ThreadPoolExecutor(max_workers=self.blast) as executor:
            futures = []
            while not stop_flag[0] and submitted < max_attempts:
                slots = self.blast - sum(1 for f in futures if not f.done())
                for _ in range(slots):
                    if stop_flag[0] or submitted >= max_attempts:
                        break
                    futures.append(executor.submit(worker))
                    submitted += 1
                time.sleep(5)
            # Aguardar todos terminarem
            for f in futures:
                try:
                    f.result(timeout=BENCHMARK_TIMEOUT + 60)
                except Exception:
                    pass

        self.print_instance_summary(instance_type)

    def run_instance_type(self, instance_type):
        """
        Fase 1: Roda até uma CPU atingir target_runs (30). Aceita todas as CPUs.
        Fase 2: Tenta completar 30 das outras CPUs encontradas, com limite de
                 target_runs (30) tentativas extras. Descarta resultados de CPUs
                 que já atingiram 30.
        """
        log(f"{'='*60}")
        log(f"Iniciando experimento para {instance_type}", "RUN")
        log(f"{'='*60}")

        run_num = 0
        phase = 1
        phase2_attempts = 0

        while True:
            counts = self.get_cpu_counts(instance_type)

            # --- Verificar se acabou ---
            if phase == 1:
                # Fase 1 termina quando qualquer CPU atinge target_runs
                if any(c >= self.target_runs for c in counts.values()):
                    dominant_cpu = max(counts, key=counts.get)
                    dominant_n = counts[dominant_cpu]
                    other_cpus = {k: v for k, v in counts.items() if k != dominant_cpu}

                    log(f"\n{'='*50}")
                    log(f"FASE 1 COMPLETA — CPU dominante: {dominant_cpu} ({dominant_n} runs)", "OK")
                    if other_cpus:
                        for cpu, n in other_cpus.items():
                            log(f"  CPU secundária: {cpu} ({n} runs, faltam {self.target_runs - n})")
                        phase = 2
                        phase2_attempts = 0
                        log(f"Iniciando FASE 2 — até {self.target_runs} tentativas extras")
                        log(f"{'='*50}\n")
                    else:
                        log(f"  Apenas 1 CPU encontrada — não há fase 2")
                        break

                # Segurança: limite absoluto de tentativas
                if self.attempts[instance_type] >= MAX_PROVISION_ATTEMPTS:
                    log(f"Limite de {MAX_PROVISION_ATTEMPTS} tentativas atingido na fase 1", "WARN")
                    break

            elif phase == 2:
                # Fase 2 termina quando: todas CPUs têm 30, ou esgotou tentativas
                incomplete = {cpu: c for cpu, c in counts.items() if c < self.target_runs}
                if not incomplete:
                    log(f"\nFASE 2 COMPLETA — todas as CPUs atingiram {self.target_runs} runs!", "OK")
                    break
                if phase2_attempts >= self.target_runs:
                    log(f"\nFASE 2 ENCERRADA — {self.target_runs} tentativas extras esgotadas", "WARN")
                    for cpu, n in incomplete.items():
                        log(f"  {cpu}: {n}/{self.target_runs} (incompleto)", "WARN")
                    break

            # --- Provisionar e rodar ---
            self.attempts[instance_type] += 1
            run_num += 1
            if phase == 2:
                phase2_attempts += 1

            attempt = self.attempts[instance_type]
            phase_label = f"F{phase}" + (f" extra {phase2_attempts}/{self.target_runs}" if phase == 2 else "")
            log(f"\n[{instance_type}] Tentativa {attempt} ({phase_label})...")

            # 1. Lançar instância
            iid, ip = self.launch_instance(instance_type)
            if not iid:
                continue

            log(f"  Instância {iid} ({ip})")

            try:
                # 2. Esperar SSH
                log(f"  Aguardando SSH...")
                if not self.wait_for_ssh(ip):
                    log(f"  SSH timeout", "WARN")
                    continue

                # 3. Rodar benchmark
                arch = self._arch_for(instance_type)
                if self.using_custom_ami:
                    est = "~5 min"
                elif arch == "arm64" and not self.using_custom_ami:
                    # ARM sem AMI customizada: build remoto
                    log(f"  ARM64: build + benchmark remoto (~8-10 min)...")
                    if not self.build_and_run_arm64(ip):
                        log(f"  ARM64: falhou", "WARN")
                        continue
                    # build_and_run_arm64 já inclui o wait
                    est = None
                else:
                    est = "~8 min (inclui install Docker)"

                if est:  # x86 ou AMI customizada: esperar UserData completar
                    log(f"  Aguardando benchmark ({est})...")
                    if not self.wait_for_benchmark(ip):
                        log(f"  Benchmark timeout", "WARN")
                        continue

                # 4. Coletar resultados
                cpu_model, json_path = self.collect_results(ip, instance_type, run_num)
                if not cpu_model:
                    continue

                # 5. Decidir se aceita ou descarta
                key = (instance_type, cpu_model)
                current_count = len(self.completed[key])

                if current_count >= self.target_runs:
                    # Esta CPU já completou — descarta
                    log(f"  CPU '{cpu_model}' já tem {self.target_runs} runs — DESCARTADO", "WARN")
                    os.remove(json_path)
                    self.cpu_distribution[instance_type][cpu_model] += 1
                    continue

                # 6. Aceitar resultado
                self.completed[key].append(str(json_path))
                self.cpu_distribution[instance_type][cpu_model] += 1
                new_count = current_count + 1

                log(f"  CPU: {cpu_model} → {new_count}/{self.target_runs}", "OK")

            finally:
                # 7. Sempre terminar instância (disk_metadata antes; no-op sem --data-disk)
                self.write_disk_metadata(iid, instance_type)
                self.terminate_instance(iid)

        # Resumo
        self.print_instance_summary(instance_type)

    def print_instance_summary(self, instance_type):
        """Imprime resumo de uma instância."""
        log(f"\n--- Resumo {instance_type} ---")
        log(f"  Tentativas totais: {self.attempts[instance_type]}")
        log(f"  Distribuição de CPUs:")
        for cpu, count in self.cpu_distribution[instance_type].items():
            completed = len(self.completed[(instance_type, cpu)])
            log(f"    {cpu}: {count} provisionadas, {completed} aceitas")

    def validate_results(self):
        """Valida e imprime estatísticas dos resultados coletados."""
        log(f"\n{'='*60}")
        log(f"VALIDAÇÃO FINAL DOS RESULTADOS")
        log(f"{'='*60}\n")

        benchmarks = ["cpu_hpc", "memory_bandwidth", "io_rand_read_iops",
                       "oltp_postgresql", "video_compression_h265", "apache_benchmark",
                       "onnx_inference", "llm_inference"]

        for (instance_type, cpu_model), paths in sorted(self.completed.items()):
            log(f"\n{instance_type} | CPU: {cpu_model} | N={len(paths)}")
            log(f"{'-'*70}")

            data = defaultdict(list)
            for p in paths:
                try:
                    with open(p) as f:
                        j = json.load(f)
                    for b in j.get("benchmark_results", []):
                        score = b.get("score")
                        if score is not None and score > 0:
                            data[b["test"]].append(float(score))
                except:
                    continue

            print(f"  {'Benchmark':<28} {'N':>3} {'Median':>12} {'Std':>10} {'CV%':>8}")
            print(f"  {'-'*65}")

            for bench in benchmarks:
                # Tentar nome alternativo
                vals = data.get(bench, data.get(bench.replace("_h265", ""), []))
                if vals:
                    med = statistics.median(vals)
                    std = statistics.stdev(vals) if len(vals) > 1 else 0
                    cv = (std / med * 100) if med > 0 else 0
                    print(f"  {bench:<28} {len(vals):>3} {med:>12.2f} {std:>10.2f} {cv:>7.2f}%")
                else:
                    print(f"  {bench:<28}  --     MISSING")

        # Resumo de homogeneidade
        log(f"\n{'='*60}")
        log(f"RELATÓRIO DE HOMOGENEIDADE DE HARDWARE")
        log(f"{'='*60}\n")

        for inst in self.instance_configs:
            dist = self.cpu_distribution[inst]
            total = sum(dist.values())
            if total == 0:
                continue
            log(f"{inst}:")
            for cpu, count in sorted(dist.items(), key=lambda x: -x[1]):
                pct = count / total * 100
                completed = len(self.completed[(inst, cpu)])
                log(f"  {cpu}: {count}/{total} ({pct:.1f}%) -> {completed} runs aceitos")
            log("")

    def save_metadata(self):
        """Salva metadados do experimento."""
        meta = {
            "timestamp": datetime.now().isoformat(),
            "region": self.region,
            "availability_zone": self.az,
            "target_runs": self.target_runs,
            "docker_image": str(DOCKER_IMAGES),
            "instances": {},
        }

        for inst in self.instance_configs:
            meta["instances"][inst] = {
                "attempts": self.attempts[inst],
                "cpu_distribution": dict(self.cpu_distribution[inst]),
                "completed_groups": {}
            }
            for (it, cpu), paths in self.completed.items():
                if it == inst:
                    n = len(paths)
                    status = "complete" if n >= self.target_runs else "incomplete"
                    meta["instances"][inst]["completed_groups"][cpu] = {
                        "count": n,
                        "target": self.target_runs,
                        "status": status,
                        "files": [os.path.basename(p) for p in paths]
                    }
            # Marcar CPU dominante
            dist = self.cpu_distribution[inst]
            if dist:
                dominant = max(dist, key=dist.get)
                meta["instances"][inst]["dominant_cpu"] = dominant
                meta["instances"][inst]["homogeneity_ratio"] = f"{dist[dominant]}/{sum(dist.values())}"

        meta_path = self.results_dir / "experiment_metadata.json"
        with open(meta_path, "w") as f:
            json.dump(meta, f, indent=2)
        log(f"Metadados salvos em {meta_path}", "OK")

    def run(self, instance_types=None):
        """Executa o experimento completo."""
        if instance_types is None:
            if self.data_disk:
                # No experimento de disco, o alvo é 1 instância Intel do tier
                # (não o full-sweep de 14 tipos). Usa o instance_type do tier.
                spec = self._disk_spec()
                if not spec:
                    log(f"Tier de disco '{self.data_disk}' não tem spec AWS em disk_tiers", "ERR")
                    return
                instance_types = [spec["instance_type"]]
                log(f"Modo disco (tier={self.data_disk}): alvo = {instance_types}")
            else:
                instance_types = list(self.instance_configs.keys())

        log(f"MetricBox Smart Experiment Runner")
        log(f"Instâncias: {instance_types}")
        log(f"Runs por CPU: {self.target_runs}")
        log(f"Resultados: {self.results_dir}")
        log(f"Docker: {str(DOCKER_IMAGES)}")

        log(f"Blast: {self.blast} instâncias simultâneas por tipo")
        self.setup_security_group()

        for inst in instance_types:
            if self.blast > 1:
                self.run_instance_type_blast(inst)
            else:
                self.run_instance_type(inst)

        self.validate_results()
        self.save_metadata()

        log(f"\n{'='*60}")
        log(f"EXPERIMENTO CONCLUÍDO", "OK")
        log(f"Resultados em: {self.results_dir}")
        log(f"{'='*60}")


def main():
    parser = argparse.ArgumentParser(description="MetricBox Smart Experiment Runner")
    parser.add_argument("--key-name", required=True, help="AWS key pair name")
    parser.add_argument("--key-path", help="Path to .pem file (default: ./<key-name>.pem)")
    parser.add_argument("--region", default="us-east-1", help="AWS region")
    parser.add_argument("--security-group", help="Existing security group ID")
    parser.add_argument("--runs", type=int, default=30, help="Target runs per CPU model")
    parser.add_argument("--results-dir", help="Output directory")
    parser.add_argument("--instance-type", help="Run only one instance type (for testing)")
    parser.add_argument("--blast", type=int, default=1,
                        help="Instâncias simultâneas por tipo (blast mode). Default=1 (sequencial)")
    parser.add_argument("--disk-tests", default="io_rand_read_iops,oltp_postgresql",
                        help="MBX_TESTS no modo --data-disk (default: os 2 disk-bound)")
    parser.add_argument("--container-env", default=None,
                        help="Envs extras p/ o container: 'K=V,K=V' (ex.: MBX_TESTS=composite_mix)")
    parser.add_argument("--docker-image", default=None,
                        help="Sobrescreve a imagem do container em runs SEM --data-disk")
    parser.add_argument("--disk-image", default=None,
                        help="Imagem do container no modo --data-disk (default: :disk)")
    parser.add_argument("--data-disk", choices=["hdd", "ssd3000", "ssd6000"], default=None,
                        help="Experimento de disco controlado: anexa disco de dados dedicado do tier "
                             "e roda só io+oltp nele (PLANO_EXPERIMENTO_DISCO.md). Default: sem disco extra.")

    args = parser.parse_args()

    key_path = args.key_path or f"{args.key_name}.pem"
    if not os.path.exists(key_path):
        alt = os.path.join(os.path.dirname(__file__), "..", "CONTAINER", f"{args.key_name}.pem")
        if os.path.exists(alt):
            key_path = alt
        else:
            print(f"ERRO: Key file não encontrado: {key_path}")
            sys.exit(1)

    runner = SmartExperimentRunner(
        key_name=args.key_name,
        key_path=key_path,
        region=args.region,
        security_group=args.security_group,
        target_runs=args.runs,
        results_dir=args.results_dir,
        blast=args.blast,
        data_disk=args.data_disk,
        disk_tests=args.disk_tests,
        disk_image=args.disk_image,
        docker_image=args.docker_image,
        container_env=args.container_env,
    )

    instance_types = [t for t in args.instance_type.split(",") if t] if args.instance_type else None
    runner.run(instance_types)


if __name__ == "__main__":
    main()
