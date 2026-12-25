#!/usr/bin/env bash

set -euo pipefail

# ============================================================
# CONFIGURATION
# ============================================================

PROJECT_DIR="$HOME/iot-lab"

TOPOLOGY="$PROJECT_DIR/iot-network.clab.yml"

PYTHON="$PROJECT_DIR/.venv-iot/bin/python"

RUNTIME_DIR="$PROJECT_DIR/.runtime"

DISCOVERY_SCRIPT="$PROJECT_DIR/decouverte_snmp.py"

DISCOVERY_LOG="$RUNTIME_DIR/discovery.log"

DISCOVERY_PID="$RUNTIME_DIR/discovery.pid"

DISCOVERY_URL="http://127.0.0.1:8080/api/equipements"

cd "$PROJECT_DIR"

mkdir -p "$RUNTIME_DIR"

chmod 700 "$RUNTIME_DIR"

echo "=============================================="
echo "    SUPERVISION INTELLIGENTE"
echo "    Démarrage de l'infrastructure réseau"
echo "=============================================="


# ============================================================
# 1. VERIFICATION DES FICHIERS ET OUTILS
# ============================================================

echo "[1/6] Vérification de l'environnement..."

for file in \
    "$TOPOLOGY" \
    "$PYTHON" \
    "$PROJECT_DIR/restore_iot_nodes.py" \
    "$DISCOVERY_SCRIPT"
do
    if [ ! -f "$file" ]; then

        echo "Fichier introuvable : $file"
        exit 1

    fi
done

for command in docker containerlab curl ss
do
    if ! command -v "$command" >/dev/null 2>&1; then

        echo "Commande indisponible : $command"
        exit 1

    fi
done

"$PYTHON" -c "import yaml"

echo "Environnement disponible."


# ============================================================
# 2. VERIFICATION DE DOCKER
# ============================================================

echo "[2/6] Vérification de Docker..."

if ! docker info >/dev/null 2>&1; then

    echo "Docker indisponible."
    echo "Démarrez votre moteur Docker, puis relancez ce script."

    exit 1

fi

echo "Docker opérationnel."


# ============================================================
# 3. VERIFICATION DE L'IMAGE ET DEPLOIEMENT
# ============================================================

echo "[3/6] Déploiement de la topologie Containerlab..."

if ! docker image inspect iot-snmp:1.0 >/dev/null 2>&1; then

    echo "Construction de l'image SNMP..."

    docker build \
        -t iot-snmp:1.0 \
        "$PROJECT_DIR/snmp-image"

fi

sudo containerlab deploy \
    -t "$TOPOLOGY"

echo "Topologie réseau déployée."


# ============================================================
# 4. RESTAURATION DES CONFIGURATIONS RESEAU
# ============================================================

echo "[4/6] Restauration des configurations réseau..."

"$PYTHON" \
    "$PROJECT_DIR/restore_iot_nodes.py"

echo "Configurations réseau restaurées."


# ============================================================
# 5. DEMARRAGE AUTOMATIQUE DES AGENTS SNMP
# ============================================================

echo "[5/6] Vérification des agents SNMP..."

"$PYTHON" - "$TOPOLOGY" <<'PY'

import sys
import yaml
import shlex
import subprocess

from pathlib import Path


configuration = yaml.safe_load(
    Path(sys.argv[1]).read_text(
        encoding="utf-8"
    )
)

lab = configuration["name"]

nodes = configuration["topology"]["nodes"]

total = 0

for node, settings in nodes.items():

    # Identifier les nœuds configurés avec SNMP
    snmp_commands = [

        command

        for command in settings.get("exec", [])

        if shlex.split(command)

        and shlex.split(command)[0] == "snmpd"

    ]

    if not snmp_commands:
        continue

    container = f"clab-{lab}-{node}"

    status = subprocess.run(

        [
            "docker",
            "exec",
            container,
            "pidof",
            "snmpd"
        ],

        capture_output=True,

        text=True

    )

    if status.returncode == 0:

        print(f"{node} : agent SNMP déjà actif")

    else:

        print(f"{node} : démarrage de l'agent SNMP")

        subprocess.run(

            [
                "docker",
                "exec",
                container,
                *shlex.split(snmp_commands[0])
            ],

            check=True

        )

    subprocess.run(

        [
            "docker",
            "exec",
            container,
            "pidof",
            "snmpd"
        ],

        check=True,

        stdout=subprocess.DEVNULL

    )

    total += 1

print(f"Agents SNMP actifs : {total}")

PY


# ============================================================
# 6. DEMARRAGE DU SERVICE DE DECOUVERTE
# ============================================================

echo "[6/6] Démarrage du service de découverte..."

discovery_ready() {

    curl -fsS --max-time 3 "$DISCOVERY_URL" 2>/dev/null |

        "$PYTHON" -c '
import json
import sys

data = json.load(sys.stdin)

valid = (
    data.get("lab") == "iot-vlans"
    and "devices" in data
    and data.get("error") is None
)

sys.exit(0 if valid else 1)
' 2>/dev/null

}

if discovery_ready; then

    echo "Service de découverte déjà actif."

else

    # Ne pas démarrer un second serveur
    # si les ports sont déjà occupés.

    if [ -n "$(ss -H -ltn 'sport = :8080')" ] ||
       [ -n "$(ss -H -lun 'sport = :1161')" ]; then

        echo "Le port HTTP 8080 ou UDP 1161 est déjà occupé."
        echo "Vérifiez le service de découverte existant."

        exit 1

    fi

    nohup env \
        LAB_NAME="iot-vlans" \
        DISCOVERY_INTERVAL="30" \
        DISCOVERY_PORT="8080" \
        RELAY_PORT="1161" \
        "$PYTHON" "$DISCOVERY_SCRIPT" \
        > "$DISCOVERY_LOG" 2>&1 < /dev/null &

    echo $! > "$DISCOVERY_PID"

    echo "Initialisation du service..."

    ready=0

    for attempt in $(seq 1 30)
    do

        if discovery_ready; then

            ready=1
            break

        fi

        sleep 2

    done

    if [ "$ready" -ne 1 ]; then

        echo "Le service de découverte n'est pas prêt."
        echo "Consultez : $DISCOVERY_LOG"

        exit 1

    fi

fi


# ============================================================
# RESUME FINAL
# ============================================================

echo
echo "=============================================="
echo "      INFRASTRUCTURE RESEAU DEMARREE"
echo "=============================================="

curl -fsS "$DISCOVERY_URL" |

    "$PYTHON" -c '

import json
import sys

data = json.load(sys.stdin)

devices = data["devices"]

interfaces = sum(

    len(device.get("interfaces", []))

    for device in devices

)

print("Laboratoire :", data["lab"])

print("Equipements découverts :", len(devices))

print("Interfaces découvertes :", interfaces)

print("Fréquence de découverte : 30 secondes")

print("API HTTP : 127.0.0.1:8080")

print("Relais SNMP : UDP 1161")

'

echo "=============================================="
