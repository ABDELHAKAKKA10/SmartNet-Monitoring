#!/usr/bin/env python3

import os
import json
import time
import math
import logging
import getpass

from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict

import boto3
import requests

from botocore.config import Config


# ============================================================
# 1. CONFIGURATION GENERALE
# ============================================================

PROJECT_NAME = "Supervision Intelligente"

AWS_REGION = os.getenv(
    "AWS_DEFAULT_REGION",
    "eu-west-3"
)

LAMBDA4_NAME = os.getenv(
    "LAMBDA4_NAME",
    "netsentinel-dashboard-reader"
)

TB_URL = os.getenv(
    "TB_URL",
    "http://127.0.0.1:8081"
).rstrip("/")

INTERVAL = 30

HISTORY_CYCLES = 10

HISTORY_SECONDS = 300

CYCLE_OVERLAP = 4

RESULT_OVERLAP = 60

MAX_PAGES = 3

CHECKPOINT = Path(__file__).with_name(
    "checkpoint.json"
)

SUMMARY_NAME = (
    PROJECT_NAME + " - Vue générale"
)

LOG = logging.getLogger(
    "thingsboard-connector"
)


# ============================================================
# 2. METRIQUES SUPERVISEES
# ============================================================

SNMP_METRICS = (
    "cpu_pct",
    "ram_pct",
    "uptime_s",
)

ICMP_METRICS = (
    "latency_avg_ms",
    "packet_loss_pct",
    "rtt_variation_ms",
)

INTERFACE_METRICS = (
    "traffic_in_mb",
    "traffic_out_mb",
    "throughput_in_mbps",
    "throughput_out_mbps",
    "utilization_pct",
)

ANOMALY_FIELDS = (
    "device_id",
    "if_name",
    "cycle_id",
    "observed_at",
    "detected_at",
    "detection_method",
    "anomaly_type",
    "anomaly_score",
    "metric_name",
    "metric_value",
    "feature_contributions",
    "model_name",
    "model_version",
    "threshold",
    "base_value",
    "detection_details",
)


# ============================================================
# 3. FONCTIONS UTILITAIRES
# ============================================================

def epoch_ms(value):
    """
    Convertit un horodatage ISO 8601
    en timestamp Unix en millisecondes.
    """

    if isinstance(value, (int, float)):

        return int(value * 1000)

    moment = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if moment.tzinfo is None:

        raise ValueError(
            "Horodatage sans fuseau horaire"
        )

    return int(
        moment.timestamp() * 1000
    )


def iso_utc(value):
    """
    Convertit un timestamp Unix
    en horodatage ISO 8601 UTC.
    """

    return datetime.fromtimestamp(
        value,
        tz=timezone.utc
    ).isoformat()


def clean_values(values):
    """
    Prépare les valeurs avant leur transmission
    vers ThingsBoard.
    """

    result = {}

    for key, value in values.items():

        if value is None:
            continue

        if isinstance(value, float):

            if not math.isfinite(value):
                continue

        if isinstance(value, (dict, list)):

            value = json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False
            )

        result[key] = value

    return result


def metric_values(row, fields):
    """
    Extrait les métriques d'une observation.
    """

    values = {
        "cycle_id": row["cycle_id"]
    }

    for field in fields:

        value = row.get(field)

        available = value is not None

        if isinstance(value, float):
            available = math.isfinite(value)

        values[field + "_available"] = available

        if available:

            values[field] = value

    return values


# ============================================================
# 4. GESTION DU POINT DE REPRISE
# ============================================================

def load_checkpoint():

    if CHECKPOINT.exists():

        with CHECKPOINT.open(
            "r",
            encoding="utf-8"
        ) as file:

            data = json.load(file)

        return {
            "next_cycle": int(
                data["next_cycle"]
            ),
            "next_result_time": int(
                data["next_result_time"]
            )
        }

    now = int(time.time())

    return {
        "next_cycle": max(
            0,
            now // INTERVAL - HISTORY_CYCLES
        ),

        "next_result_time":
            now - HISTORY_SECONDS
    }


def save_checkpoint(state):

    temporary = CHECKPOINT.with_suffix(
        ".tmp"
    )

    with temporary.open(
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            state,
            file,
            indent=2
        )

        file.flush()

        os.fsync(file.fileno())

    temporary.replace(CHECKPOINT)


# ============================================================
# 5. CLIENT AWS LAMBDA4
# ============================================================

class Lambda4Client:

    def __init__(self):

        self.client = boto3.client(

            "lambda",

            region_name=AWS_REGION,

            config=Config(
                connect_timeout=10,
                read_timeout=90,

                retries={
                    "max_attempts": 2,
                    "mode": "standard"
                }
            )
        )

    # --------------------------------------------------------
    # Invocation synchrone de Lambda4
    # --------------------------------------------------------

    def invoke(self, payload):

        response = self.client.invoke(

            FunctionName=LAMBDA4_NAME,

            InvocationType="RequestResponse",

            Payload=json.dumps(
                payload
            ).encode("utf-8")
        )

        stream = response["Payload"]

        try:

            data = json.loads(
                stream.read()
            )

        finally:

            stream.close()

        if response.get("FunctionError"):

            raise RuntimeError(

                "Erreur Lambda4 : "

                + data.get(
                    "errorMessage",
                    "Erreur inconnue"
                )
            )

        if data.get("status") not in (
            "OK",
            "READY"
        ):

            raise RuntimeError(

                "Réponse Lambda4 inattendue : "

                + str(data.get("status"))
            )

        return data

    # --------------------------------------------------------
    # Récupération de l'inventaire réseau
    # --------------------------------------------------------

    def inventory(self):

        return self.invoke({

            "action": "inventory"

        })

    # --------------------------------------------------------
    # Récupération des observations
    # --------------------------------------------------------

    def cycles(self, start_cycle, end_cycle):

        return self.invoke({

            "action": "cycles",

            "start_cycle": start_cycle,

            "end_cycle": end_cycle

        })

    # --------------------------------------------------------
    # Récupération des résultats d'analyse
    # --------------------------------------------------------

    def results(self, start, end):

        return self.invoke({

            "action": "results",

            "start": iso_utc(start),

            "end": iso_utc(end)

        })


# ============================================================
# 6. CLIENT THINGSBOARD CE
# ============================================================

class ThingsBoardClient:

    def __init__(self, username, password):

        self.username = username

        self.password = password

        self.session = requests.Session()

        self.token = None

        self.devices = {}

        self.attributes_cache = {}

        self.relations_cache = set()

    # --------------------------------------------------------
    # Authentification auprès de ThingsBoard
    # --------------------------------------------------------

    def login(self):

        response = self.session.post(

            f"{TB_URL}/api/auth/login",

            json={

                "username": self.username,

                "password": self.password

            },

            timeout=15
        )

        response.raise_for_status()

        self.token = response.json()["token"]

        LOG.info(
            "Authentification ThingsBoard réussie"
        )

    # --------------------------------------------------------
    # Envoi d'une requête HTTP REST
    # --------------------------------------------------------

    def request(

        self,

        method,

        path,

        allow_not_found=False,

        **kwargs
    ):

        if not self.token:

            self.login()

        response = None

        for attempt in range(2):

            response = self.session.request(

                method,

                TB_URL + path,

                headers={

                    "X-Authorization":
                        f"Bearer {self.token}"

                },

                timeout=20,

                **kwargs
            )

            # Renouvellement en cas d'expiration
            if (

                response.status_code == 401

                and attempt == 0

            ):

                self.login()

                continue

            break

        if (

            allow_not_found

            and response.status_code == 404

        ):

            return None

        response.raise_for_status()

        if not response.content:

            return None

        if "application/json" in response.headers.get(

            "Content-Type",

            ""

        ):

            return response.json()

        return None

    # --------------------------------------------------------
    # Recherche ou création automatique d'une entité
    # --------------------------------------------------------

    def ensure_device(self, name, device_type):

        if name in self.devices:

            return self.devices[name]

        device = self.request(

            "GET",

            "/api/tenant/devices",

            params={
                "deviceName": name
            },

            allow_not_found=True
        )

        if device is None:

            device = self.request(

                "POST",

                "/api/device",

                json={

                    "name": name,

                    "type": device_type

                }
            )

            LOG.info(

                "Nouvelle entité créée : %s (%s)",

                name,

                device_type
            )

        device_id = device["id"]["id"]

        self.devices[name] = device_id

        return device_id

    # --------------------------------------------------------
    # Enregistrement des attributs
    # --------------------------------------------------------

    def save_attributes(
        self,
        device_id,
        attributes
    ):

        attributes = clean_values(
            attributes
        )

        if self.attributes_cache.get(
            device_id
        ) == attributes:

            return

        self.request(

            "POST",

            f"/api/plugins/telemetry/DEVICE/"
            f"{device_id}/attributes/SERVER_SCOPE",

            json=attributes

        )

        self.attributes_cache[
            device_id
        ] = attributes

    # --------------------------------------------------------
    # Création des relations entre entités
    # --------------------------------------------------------

    def ensure_relation(

        self,

        parent_id,

        child_id,

        relation_type="Contains"

    ):

        key = (

            parent_id,

            child_id,

            relation_type

        )

        if key in self.relations_cache:

            return

        self.request(

            "POST",

            "/api/relation",

            json={

                "from": {

                    "entityType": "DEVICE",

                    "id": parent_id

                },

                "to": {

                    "entityType": "DEVICE",

                    "id": child_id

                },

                "type": relation_type,

                "typeGroup": "COMMON"

            }

        )

        self.relations_cache.add(key)

    # Transmission des séries temporelles
    def send_telemetry(self, device_id, points):

        if not points:

            return

        payload = []

        for timestamp, values in sorted(
            points.items()
        ):

            values = clean_values(values)

            if values:

                payload.append({

                    "ts": timestamp,

                    "values": values

                })

        if not payload:

            return

        self.request(

            "POST",

            f"/api/plugins/telemetry/DEVICE/"
            f"{device_id}/timeseries/ANY",

            json=payload

        )

        LOG.info(

            "%s point(s) transmis à ThingsBoard",

            len(payload)

        )


# 7. CONNECTEUR PRINCIPAL
class Connector:

    def __init__(self, aws, tb):

        self.aws = aws

        self.tb = tb

        self.state = load_checkpoint()

        self.equipements = {}

        self.interfaces = {}

        self.summary_id = None

        self.first_cycle_sync = (
            not CHECKPOINT.exists()
        )

        self.first_result_sync = (
            not CHECKPOINT.exists()
        )

    # 7.1. SYNCHRONISATION DYNAMIQUE DE L'INVENTAIRE
    def sync_inventory(self):

        data = self.aws.inventory()

        # Création de l'entité de vue générale

        self.summary_id = self.tb.ensure_device(

            SUMMARY_NAME,

            "vue_generale"

        )

        self.tb.save_attributes(

            self.summary_id,

            {

                "entity_kind": "summary",

                "project": PROJECT_NAME

            }

        )

        equipements = {}

        interfaces = {}

        # Création dynamique des équipements
        for equipement in data["equipements"]:

            device_id = equipement["device_id"]

            tb_id = self.tb.ensure_device(

                device_id,

                "equipement"

            )

            equipements[device_id] = tb_id

            self.tb.save_attributes(

                tb_id,

                {

                    "entity_kind": "equipement",

                    "postgresql_id":
                        str(equipement["id"]),

                    "device_id":
                        device_id,

                    "hostname":
                        equipement.get("hostname"),

                    "device_type":
                        equipement.get("device_type"),

                    "management_ip":
                        equipement.get("management_ip")

                }

            )

            # Vue générale -> équipement

            self.tb.ensure_relation(

                self.summary_id,

                tb_id

            )

        # Création dynamique des interfaces

        for interface in data["interfaces"]:

            device_id = interface["device_id"]

            if_name = interface["if_name"]

            name = f"{device_id} - {if_name}"

            tb_id = self.tb.ensure_device(

                name,

                "interface"

            )

            interfaces[
                str(interface["id"])
            ] = tb_id

            self.tb.save_attributes(

                tb_id,

                {

                    "entity_kind": "interface",

                    "postgresql_id":
                        str(interface["id"]),

                    "device_id":
                        device_id,

                    "if_name":
                        if_name,

                    "if_index":
                        interface.get("if_index"),

                    "ip_address":
                        interface.get("ip_address"),

                    "ip_mac":
                        interface.get("ip_mac")

                }

            )

            self.tb.ensure_relation(

                equipements[device_id],

                tb_id

            )

        self.equipements = equipements

        self.interfaces = interfaces

        # Actualisation des compteurs globaux
        self.tb.send_telemetry(

            self.summary_id,

            {

                int(time.time() * 1000):

                    data["summary"]

            }

        )

        LOG.info(

            "Inventaire synchronisé : "
            "%s équipements et %s interfaces",

            len(equipements),

            len(interfaces)

        )

    # 7.2. SYNCHRONISATION DES OBSERVATIONS
    def sync_cycle_window(self, start, end):

        data = self.aws.cycles(

            start,

            end

        )

        points = defaultdict(

            lambda: defaultdict(dict)

        )

        # Mesures SNMP des équipements
        for row in data["snmp"]:

            tb_id = self.equipements[
                row["device_id"]
            ]

            timestamp = (
                int(row["cycle_id"]) * INTERVAL * 1000
            )

            values = metric_values(

                row,

                SNMP_METRICS

            )

            values["snmp_timestamp"] = (
                row["timestamp"]
            )

            points[tb_id][timestamp].update(
                values
            )

        # Mesures ICMP des équipements
        for row in data["icmp"]:

            tb_id = self.equipements[
                row["device_id"]
            ]

            timestamp = (
                int(row["cycle_id"]) * INTERVAL * 1000
            )

            values = metric_values(

                row,

                ICMP_METRICS

            )

            values["icmp_timestamp"] = (
                row["timestamp"]
            )

            points[tb_id][timestamp].update(
                values
            )

        # Mesures SNMP des interfaces
        for row in data["interfaces"]:

            tb_id = self.interfaces[
                str(row["interface_id"])
            ]

            timestamp = (
                int(row["cycle_id"]) * INTERVAL * 1000
            )

            values = metric_values(

                row,

                INTERFACE_METRICS

            )

            values["snmp_timestamp"] = (
                row["timestamp"]
            )

            points[tb_id][timestamp].update(
                values
            )

        # Transmission des observations vers ThingsBoard
        for tb_id, telemetry in points.items():

            self.tb.send_telemetry(

                tb_id,

                telemetry

            )

        LOG.info(

            "Cycles %s à %s : "
            "SNMP=%s | ICMP=%s | Interfaces=%s",

            start,

            end - 1,

            len(data["snmp"]),

            len(data["icmp"]),

            len(data["interfaces"])

        )

    def sync_cycles(self):

        limit = int(time.time()) // INTERVAL

        overlap = (

            0

            if self.first_cycle_sync

            else CYCLE_OVERLAP

        )

        start = max(

            0,

            self.state["next_cycle"] - overlap

        )

        for _ in range(MAX_PAGES):

            if start >= limit:

                break

            end = min(

                start + 10,

                limit

            )

            self.sync_cycle_window(

                start,

                end

            )

            self.state["next_cycle"] = max(

                self.state["next_cycle"],

                end

            )

            save_checkpoint(
                self.state
            )

            self.first_cycle_sync = False

            start = end

    # 7.3. CREATION DES ENTITES D'ANOMALIES
    def anomaly_device(self, anomaly):

        device_id = anomaly["device_id"]

        method = anomaly["detection_method"]

        interface_id = anomaly.get(
            "interface_id"
        )

        if interface_id is not None:

            target = (

                f"{device_id} - "

                f"{anomaly['if_name']}"

            )

            parent_id = self.interfaces[
                str(interface_id)
            ]

            category = "interface"

        else:

            target = device_id

            parent_id = self.equipements[
                device_id
            ]

            category = "equipement"

        name = (

            f"Anomalies - {target} - {method}"

        )

        tb_id = self.tb.ensure_device(

            name,

            "anomalie"

        )

        self.tb.save_attributes(

            tb_id,

            {

                "entity_kind": "anomalie",

                "device_id": device_id,

                "if_name":
                    anomaly.get("if_name"),

                "category": category,

                "detection_method": method

            }

        )

        self.tb.ensure_relation(

            parent_id,

            tb_id,

            "Anomalies"

        )

        return tb_id

    # 7.4. SYNCHRONISATION DES ANOMALIES ET RESULTATS
    def sync_results_window(self, start, end):

        data = self.aws.results(

            start,

            end

        )

        points = defaultdict(

            lambda: defaultdict(dict)

        )

        # Traitement des anomalies détectées
        for anomaly in data["anomalies"]:

            tb_id = self.anomaly_device(
                anomaly
            )

            cycle_id = anomaly.get(
                "cycle_id"
            )

            if cycle_id is not None:

                timestamp = (
                    int(cycle_id) * INTERVAL * 1000
                )

            else:

                timestamp = epoch_ms(
                    anomaly["observed_at"]
                )

            values = {

                field: anomaly.get(field)

                for field in ANOMALY_FIELDS

            }

            values["anomaly_id"] = str(
                anomaly["id"]
            )

            values["category"] = (

                "interface"

                if anomaly.get("interface_id") is not None

                else "equipement"

            )

            # Contributions SHAP
            contributions = anomaly.get(
                "feature_contributions"
            )

            if isinstance(contributions, dict):

                for feature, contribution in (
                    contributions.items()
                ):

                    if (

                        isinstance(
                            contribution,
                            (int, float)
                        )

                        and not isinstance(
                            contribution,
                            bool
                        )

                    ):

                        values[
                            f"shap_{feature}"
                        ] = contribution

            points[tb_id][timestamp].update(
                values
            )

        # Traitement des résultats des cycles analysés
        for analysis in data["analyses"]:

            tb_id = self.equipements[
                analysis["device_id"]
            ]

            timestamp = (

                int(analysis["cycle_id"])

                * INTERVAL

                * 1000

            )

            values = {

                "analysis_completed":
                    True,

                "analysis_cycle_id":
                    analysis["cycle_id"],

                "analysis_completed_at":
                    analysis["completed_at"],

                "analysis_counts":
                    analysis.get("counts")

            }

            counts = analysis.get(
                "counts"
            )

            if isinstance(counts, dict):

                for key, value in counts.items():

                    if (

                        isinstance(
                            value,
                            (int, float)
                        )

                        and not isinstance(value, bool)

                    ):

                        values[
                            f"analysis_{key}"
                        ] = value

            points[tb_id][timestamp].update(
                values
            )

        # Transmission vers ThingsBoard
        for tb_id, telemetry in points.items():

            self.tb.send_telemetry(

                tb_id,

                telemetry

            )

        LOG.info(

            "Résultats synchronisés : "
            "%s analyses et %s anomalies",

            len(data["analyses"]),

            len(data["anomalies"])

        )

    def sync_results(self):

        limit = int(time.time())

        overlap = (

            0

            if self.first_result_sync

            else RESULT_OVERLAP

        )

        start = max(

            0,

            self.state["next_result_time"] - overlap

        )

        for _ in range(MAX_PAGES):

            if start >= limit:

                break

            end = min(

                start + 300,

                limit

            )

            self.sync_results_window(

                start,

                end

            )

            self.state["next_result_time"] = max(

                self.state["next_result_time"],

                end

            )

            save_checkpoint(
                self.state
            )

            self.first_result_sync = False

            start = end

    # 7.5. CYCLE GLOBAL DE SYNCHRONISATION
    def synchronize(self):

        LOG.info(

            "========== Début de synchronisation =========="

        )

        # 1. Actualisation dynamique de l'inventaire réseau

        self.sync_inventory()

        # 2. Récupération et transmission des observations

        self.sync_cycles()

        # 3. Récupération et transmission des résultats

        self.sync_results()

        LOG.info(

            "========== Synchronisation terminée =========="

        )

    # 7.6. EXECUTION PERIODIQUE
    def run(self):

        while True:

            started = time.monotonic()

            try:

                self.synchronize()

            except Exception as exc:

                LOG.error(

                    "Erreur de synchronisation : %s",

                    exc

                )

            elapsed = (

                time.monotonic() - started

            )

            if elapsed > INTERVAL:

                LOG.warning(

                    "Durée de synchronisation supérieure "
                    "à %s secondes",

                    INTERVAL

                )

            # Alignement sur les cycles de 30 secondes

            next_boundary = (

                int(time.time() // INTERVAL) + 1

            ) * INTERVAL

            wait = max(

                0,

                next_boundary - time.time()

            )

            time.sleep(wait)


# 8. PROGRAMME PRINCIPAL
def main():

    logging.basicConfig(

        level=logging.INFO,

        format=(
            "%(asctime)s | "
            "%(levelname)s | "
            "%(message)s"
        )

    )

    print("==========================================")

    print(f"   {PROJECT_NAME}")

    print("   Connecteur AWS - ThingsBoard CE")

    print("==========================================")

    print(f"ThingsBoard : {TB_URL}")

    print(f"Lambda4     : {LAMBDA4_NAME}")

    print(f"Région AWS  : {AWS_REGION}")

    print(f"Fréquence   : {INTERVAL} secondes")

    print("==========================================")

    username = os.getenv(
        "TB_USERNAME"
    )

    if not username:

        username = input(

            "Adresse e-mail ThingsBoard : "

        ).strip()

    password = getpass.getpass(

        "Mot de passe ThingsBoard : "

    )

    aws = Lambda4Client()

    tb = ThingsBoardClient(

        username,

        password

    )

    tb.login()

    connector = Connector(

        aws,

        tb

    )

    connector.run()


if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        print(

            "\nArrêt du connecteur "
            "Supervision Intelligente."

        )