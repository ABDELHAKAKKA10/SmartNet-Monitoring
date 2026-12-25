#!/usr/bin/env python3
import subprocess
from pathlib import Path
import sys

try:
    import yaml
except ImportError:
    sys.exit("PyYAML manquant. Activez .venv-iot et installez-le : python -m pip install pyyaml")

CONFIG = Path.home() / "iot-lab/iot-network.clab.yml"
if not CONFIG.is_file():
    sys.exit(f"Fichier introuvable : {CONFIG}")

lab = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
if lab.get("name") != "iot-vlans":
    sys.exit("Nom de laboratoire inattendu : abandon par sécurité")

nodes = lab["topology"]["nodes"]


def run(args, *, check=True):
    completed = subprocess.run(args, text=True, capture_output=True)
    if check and completed.returncode:
        sys.exit(f"Échec : {' '.join(args[:3])}\n{completed.stderr.strip()}")
    return completed


def net_cmd(name, cmd):
    container = f"clab-iot-vlans-{name}"
    # Ne jamais redémarrer snmpd et ne jamais exécuter de commandes arbitraires.
    if not cmd.startswith(("ip ", "bridge vlan ")):
        return
    if cmd.startswith("ip link add "):
        words = cmd.split()
        interface = words[words.index("name") + 1] if "name" in words else words[3]
        exists = run(["docker", "exec", container, "ip", "link", "show", "dev", interface], check=False).returncode == 0
        if exists:
            if interface == "br0" and "vlan_filtering 1" in cmd:
                cmd = "ip link set br0 type bridge vlan_filtering 1 vlan_default_pvid 0"
            else:
                return
    if cmd.startswith("ip addr add "):
        cmd = cmd.replace("ip addr add ", "ip addr replace ", 1)
    if cmd.startswith("ip -6 addr add "):
        cmd = cmd.replace("ip -6 addr add ", "ip -6 addr replace ", 1)
    result = run(["docker", "exec", container, "sh", "-c", cmd], check=False)
    if result.returncode and not (cmd.startswith("bridge vlan add ") and "File exists" in result.stderr):
        sys.exit(f"Échec sur {name} : {cmd}\n{result.stderr.strip()}")


for name, cfg in nodes.items():
    c = f"clab-iot-vlans-{name}"
    status = run(["docker", "inspect", "-f", "{{.State.Running}}", c], check=False)
    if status.returncode or status.stdout.strip() != "true":
        sys.exit(f"Conteneur absent ou arrêté : {c}. Aucun changement supplémentaire.")

for name, cfg in nodes.items():
    c = f"clab-iot-vlans-{name}"
    print(f"[{name}] restauration...", flush=True)
    for key, value in cfg.get("sysctls", {}).items():
        run(["docker", "exec", c, "sysctl", "-w", f"{key}={value}"])
    for cmd in cfg.get("exec", []):
        net_cmd(name, cmd)
print("Configuration réseau réappliquée sur tous les nœuds.")
