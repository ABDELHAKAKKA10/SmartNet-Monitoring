#!/usr/bin/env bash

set -euo pipefail

# ============================================================
# CONFIGURATION GENERALE
# ============================================================

PROJECT_DIR="$HOME/iot-lab"

PYTHON="$PROJECT_DIR/.venv-iot/bin/python"

RUNTIME_DIR="$PROJECT_DIR/.runtime"

ICMP_SCRIPT="$PROJECT_DIR/collecteur_icmp_mqtt.py"

CONNECTOR_SCRIPT="$PROJECT_DIR/cloud/thingsboard/connector.py"

ESP32_DIR="$PROJECT_DIR/esp32_snmp"

DISCOVERY_URL="http://127.0.0.1:8080/api/equipements"

export AWS_PROFILE="netsentinel"

export AWS_DEFAULT_REGION="eu-west-3"

export LAMBDA4_NAME="netsentinel-dashboard-reader"

export TB_URL="http://127.0.0.1:8081"

export DISCOVERY_URL

export ICMP_INTERVAL="30"

export SYNC_INTERVAL="30"

export MQTT_ENABLED="1"

mkdir -p "$RUNTIME_DIR"

chmod 700 "$RUNTIME_DIR"

cd "$PROJECT_DIR"


# ============================================================
# EVITER DEUX EXECUTIONS SIMULTANEES
# ============================================================

exec 9>"$RUNTIME_DIR/supervision.lock"

if ! flock -n 9; then

    echo "Le script de supervision est déjà en cours."

    exit 1

fi


# ============================================================
# GESTION DE L'ARRET
# ============================================================

ICMP_PID=""

cleanup() {

    if [ -n "$ICMP_PID" ]; then

        if kill -0 "$ICMP_PID" 2>/dev/null; then

            kill "$ICMP_PID"

            wait "$ICMP_PID" 2>/dev/null || true

        fi

    fi

    echo "Session de supervision arrêtée."

}

trap cleanup EXIT

trap 'exit 130' INT

trap 'exit 143' TERM


echo "============================================"
echo "        SUPERVISION INTELLIGENTE"
echo "     Démarrage du système de supervision"
echo "============================================"


# ============================================================
# 1. VERIFICATION DE L'ENVIRONNEMENT
# ============================================================

echo "[1/7] Vérification de l'environnement..."

for file in \
    "$PYTHON" \
    "$ICMP_SCRIPT" \
    "$CONNECTOR_SCRIPT"
do

    if [ ! -f "$file" ]; then

        echo "Fichier introuvable : $file"

        exit 1

    fi

done

"$PYTHON" -c "import boto3, requests, awscrt, awsiot"

docker info >/dev/null

echo "Environnement disponible."


# ============================================================
# 2. VERIFICATION DE L'INFRASTRUCTURE RESEAU
# ============================================================

echo "[2/7] Vérification de l'infrastructure réseau..."

if ! curl -fsS \
    --max-time 5 \
    "$DISCOVERY_URL" |
    "$PYTHON" -c '
import json
import sys

data = json.load(sys.stdin)

sys.exit(
    0 if data.get("lab") == "iot-vlans"
    and data.get("error") is None
    and data.get("count", 0) > 0
    else 1
)
' >/dev/null; then

    echo "Infrastructure réseau non prête."

    echo "Exécutez : ./start_iot_lab.sh"

    exit 1

fi

echo "Infrastructure réseau disponible."


# ============================================================
# 3. VERIFICATION DE LA SESSION AWS
# ============================================================

echo "[3/7] Vérification de la session AWS..."

if ! aws sts get-caller-identity >/dev/null 2>&1; then

    echo "Session AWS indisponible ou expirée."

    echo "Réauthentification AWS..."

    aws login --profile "$AWS_PROFILE"

    aws sts get-caller-identity >/dev/null

fi

echo "Session AWS valide."


# ============================================================
# 4. DEMARRAGE DE THINGSBOARD CE
# ============================================================

echo "[4/7] Vérification de ThingsBoard CE..."

if curl -fsS \
    --max-time 5 \
    "$TB_URL/" >/dev/null 2>&1; then

    echo "ThingsBoard est déjà démarré."

else

    echo "Recherche de la configuration Docker Compose..."

    if [ -n "${TB_COMPOSE_FILE:-}" ]; then

        if [ ! -f "$TB_COMPOSE_FILE" ]; then

            echo "Fichier Compose introuvable : $TB_COMPOSE_FILE"

            exit 1

        fi

        docker compose \
            -f "$TB_COMPOSE_FILE" \
            up -d --no-recreate

    else

        COMPOSE_INFO=$("$PYTHON" - <<'PY'

import json
import subprocess
import sys

ids = subprocess.check_output(
    ["docker", "ps", "-aq"],
    text=True
).split()

if not ids:
    sys.exit("Aucun conteneur Docker trouvé.")

containers = json.loads(
    subprocess.check_output(
        ["docker", "inspect", *ids],
        text=True
    )
)

for container in containers:

    bindings = (
        container.get("HostConfig", {})
        .get("PortBindings") or {}
    )

    exposes_tb_port = any(

        entry.get("HostPort") == "8081"

        for entries in bindings.values()

        for entry in (entries or [])

    )

    if not exposes_tb_port:
        continue

    labels = (
        container.get("Config", {})
        .get("Labels") or {}
    )

    project = labels.get(
        "com.docker.compose.project"
    )

    directory = labels.get(
        "com.docker.compose.project.working_dir"
    )

    files = labels.get(
        "com.docker.compose.project.config_files"
    )

    if project and directory and files:

        print(project)
        print(directory)
        print(files)

        sys.exit(0)

sys.exit(
    "Configuration Compose ThingsBoard introuvable."
    " Définissez TB_COMPOSE_FILE."
)

PY
)

        mapfile -t COMPOSE_DATA <<< "$COMPOSE_INFO"

        COMPOSE_PROJECT="${COMPOSE_DATA[0]}"

        COMPOSE_DIR="${COMPOSE_DATA[1]}"

        IFS=',' read -ra COMPOSE_FILES \
            <<< "${COMPOSE_DATA[2]}"

        COMPOSE_ARGS=()

        for file in "${COMPOSE_FILES[@]}"
        do

            COMPOSE_ARGS+=("-f" "$file")

        done

        docker compose \
            --project-directory "$COMPOSE_DIR" \
            -p "$COMPOSE_PROJECT" \
            "${COMPOSE_ARGS[@]}" \
            up -d --no-recreate

    fi

fi

echo "Attente de la disponibilité de ThingsBoard..."

TB_READY=0

for attempt in $(seq 1 60)
do

    if curl -fsS \
        --max-time 3 \
        "$TB_URL/" >/dev/null 2>&1; then

        TB_READY=1

        break

    fi

    sleep 2

done

if [ "$TB_READY" -ne 1 ]; then

    echo "ThingsBoard n'est pas encore disponible."

    exit 1

fi

echo "ThingsBoard CE disponible : $TB_URL"


# ============================================================
# 5. DEMARRAGE DU COLLECTEUR PYTHON ICMP
# ============================================================

echo "[5/7] Démarrage du collecteur ICMP..."

if pgrep -f \
    '(^|[ /])collecteur_icmp_mqtt\.py([[:space:]]|$)' \
    >/dev/null; then

    echo "Collecteur ICMP déjà actif."

else

    "$PYTHON" "$ICMP_SCRIPT" \
        >> "$RUNTIME_DIR/icmp.log" 2>&1 &

    ICMP_PID=$!

    echo "$ICMP_PID" > "$RUNTIME_DIR/icmp.pid"

    sleep 2

    if ! kill -0 "$ICMP_PID" 2>/dev/null; then

        echo "Échec du démarrage du collecteur ICMP."

        echo "Consultez : $RUNTIME_DIR/icmp.log"

        exit 1

    fi

    echo "Collecteur ICMP démarré."

    echo "PID : $ICMP_PID"

fi


# ============================================================
# 6. PREPARATION DU MICROCONTROLEUR ESP32
# ============================================================

echo "[6/7] Préparation du microcontrôleur ESP32..."

if command -v code >/dev/null 2>&1; then

    code "$ESP32_DIR" >/dev/null 2>&1 || true

    echo "Projet ESP32 envoyé à Visual Studio Code."

else

    echo "Ouvrez le dossier ESP32 dans Visual Studio Code :"

    echo "$ESP32_DIR"

fi

echo "Démarrez Wokwi : F1 -> Wokwi: Start Simulator"

echo "Vérifiez que l'adresse WSL_IP du firmware est correcte."


# ============================================================
# 7. DEMARRAGE DU CONNECTEUR PYTHON
# ============================================================

echo "[7/7] Démarrage du connecteur Python..."

if pgrep -f \
    '(^|[ /])connector\.py([[:space:]]|$)' \
    >/dev/null; then

    echo "Un connecteur Python est déjà actif."

    echo "Arrêtez l'ancienne instance avant de relancer ce script."

    exit 1

fi

echo
echo "============================================"
echo "    COMPOSANTS LOCAUX PREPARES"
echo "============================================"

echo "ThingsBoard : $TB_URL"

echo "Collecte ICMP : 30 secondes"

echo "Synchronisation : 30 secondes"

echo "Lambda4 : $LAMBDA4_NAME"

echo "Simulation ESP32 : à démarrer dans Wokwi"

echo "============================================"

echo
echo "Authentification ThingsBoard :"

cd "$PROJECT_DIR/cloud/thingsboard"

"$PYTHON" "$CONNECTOR_SCRIPT"
