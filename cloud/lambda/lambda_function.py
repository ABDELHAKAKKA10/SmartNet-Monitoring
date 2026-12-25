import ipaddress
import json
import logging
import math
import os

from datetime import datetime, timezone

import boto3
from botocore.config import Config

from db_common import connect_db


LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


# VALIDATION DES DONNÉES
def _number(value, field, *, min_value=None, max_value=None):

    if value is None:
        return None

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{field} doit être un nombre JSON ou null"
        )

    value = float(value)

    if not math.isfinite(value):
        raise ValueError(f"{field} doit être fini")

    if min_value is not None and value < min_value:
        raise ValueError(f"{field} doit être >= {min_value}")

    if max_value is not None and value > max_value:
        raise ValueError(f"{field} doit être <= {max_value}")

    return value


def _cycle_id(event):

    value = event.get("cycle_id")

    if type(value) is not int:
        raise ValueError("cycle_id doit être un entier JSON")

    if not 1 <= value <= 9223372036854775807:
        raise ValueError("cycle_id invalide")

    return value


def _timestamp(event, schema):

    if schema == "netsentinel.snmp.v1":

        epoch = event.get("timestamp_epoch")

        if isinstance(epoch, bool) or not isinstance(epoch, (int, float)):
            raise ValueError(
                "timestamp_epoch numérique requis dans SNMP"
            )

        if not math.isfinite(epoch):
            raise ValueError("timestamp_epoch invalide")

        return datetime.fromtimestamp(
            epoch,
            tz=timezone.utc
        )

    text = event.get("timestamp")

    if not isinstance(text, str):
        raise ValueError(
            "timestamp ISO8601 requis dans ICMP"
        )

    moment = datetime.fromisoformat(
        text.replace("Z", "+00:00")
    )

    if moment.tzinfo is None:
        raise ValueError(
            "timestamp ICMP doit contenir un fuseau horaire"
        )

    return moment.astimezone(timezone.utc)


# GESTION DES ÉQUIPEMENTS
def _upsert_device(cur, event, device_id, schema):

    ip = (
        event.get("management_ip")
        if schema == "netsentinel.snmp.v1"
        else event.get("ip")
    )

    if not isinstance(ip, str) or not ip.strip():
        raise ValueError(
            "Adresse IP de gestion absente dans le message"
        )

    ip = str(ipaddress.ip_address(ip))

    hostname = event.get("hostname") or device_id
    device_type = event.get("device_type") or "unknown"

    if not isinstance(hostname, str) or not isinstance(device_type, str):
        raise ValueError("hostname ou device_type invalide")

    cur.execute("""
        INSERT INTO equipements (
            device_id,
            hostname,
            device_type,
            management_ip
        )

        VALUES (%s, %s, %s, %s)

        ON CONFLICT (device_id) DO UPDATE SET

            management_ip = EXCLUDED.management_ip,

            hostname = CASE
                WHEN EXCLUDED.hostname <> EXCLUDED.device_id
                THEN EXCLUDED.hostname
                ELSE equipements.hostname
            END,

            device_type = CASE
                WHEN EXCLUDED.device_type <> 'unknown'
                THEN EXCLUDED.device_type
                ELSE equipements.device_type
            END

        RETURNING id

    """, (
        device_id,
        hostname,
        device_type,
        ip
    ))

    return cur.fetchone()[0]


# STOCKAGE DES MESURES SNMP
def _save_snmp(
    cur,
    event,
    equipement_id,
    observed_at,
    cycle_id
):
    """
    Enregistre les mesures SNMP de l'équipement
    et les mesures de ses interfaces.
    """

    interfaces = event.get("interfaces", [])

    if not isinstance(interfaces, list):
        raise ValueError("interfaces doit être une liste")

    # Stockage des métriques de l'équipement.

    cur.execute("""
        INSERT INTO mesures_snmp (
            equipement_id,
            "timestamp",
            cycle_id,
            cpu_pct,
            ram_pct,
            uptime_s
        )

        VALUES (%s, %s, %s, %s, %s, %s)

        ON CONFLICT DO NOTHING

        RETURNING id

    """, (
        equipement_id,
        observed_at,
        cycle_id,

        _number(
            event.get("cpu_pct"),
            "cpu_pct",
            min_value=0,
            max_value=100
        ),

        _number(
            event.get("ram_pct"),
            "ram_pct",
            min_value=0,
            max_value=100
        ),

        _number(
            event.get("uptime_s"),
            "uptime_s",
            min_value=0
        )
    ))

    # Détection des doublons.

    if cur.fetchone() is None:
        return 0, True

    count = 0

    # Traitement des interfaces.

    for interface in interfaces:

        if not isinstance(interface, dict):
            raise ValueError("Interface JSON invalide")

        name = interface.get("name")

        if not isinstance(name, str) or not name.strip():
            raise ValueError("Nom d'interface manquant")

        idx = interface.get("if_index")

        if idx is not None and (
            isinstance(idx, bool)
            or not isinstance(idx, int)
            or idx <= 0
        ):
            raise ValueError("if_index invalide")

        # Création ou mise à jour de l'interface.

        cur.execute("""
            INSERT INTO interfaces_reseau (
                equipement_id,
                if_name,
                ip_address,
                ip_mac,
                if_index
            )

            VALUES (%s, %s, %s, %s, %s)

            ON CONFLICT (equipement_id, if_name)
            DO UPDATE SET

                if_index = EXCLUDED.if_index,

                ip_address = COALESCE(
                    EXCLUDED.ip_address,
                    interfaces_reseau.ip_address
                ),

                ip_mac = COALESCE(
                    EXCLUDED.ip_mac,
                    interfaces_reseau.ip_mac
                )

            RETURNING id

        """, (
            equipement_id,
            name,
            interface.get("ip_address"),
            interface.get("ip_mac")
            or interface.get("mac_address"),
            idx
        ))

        interface_id = cur.fetchone()[0]

        metric_keys = (
            "traffic_in_mb",
            "traffic_out_mb",
            "throughput_in_mbps",
            "throughput_out_mbps",
            "utilization_max_pct"
        )

        # Ne pas stocker une mesure entièrement vide.

        if not any(
            interface.get(k) is not None
            for k in metric_keys
        ):
            continue

        # Stockage des métriques de l'interface.

        cur.execute("""
            INSERT INTO mesures_interfaces (
                interface_id,
                "timestamp",
                cycle_id,
                traffic_in_mb,
                traffic_out_mb,
                throughput_in_mbps,
                throughput_out_mbps,
                utilization_pct
            )

            VALUES (
                %s, %s, %s, %s,
                %s, %s, %s, %s
            )

            ON CONFLICT DO NOTHING

        """, (
            interface_id,
            observed_at,
            cycle_id,

            _number(
                interface.get("traffic_in_mb"),
                "traffic_in_mb",
                min_value=0
            ),

            _number(
                interface.get("traffic_out_mb"),
                "traffic_out_mb",
                min_value=0
            ),

            _number(
                interface.get("throughput_in_mbps"),
                "throughput_in_mbps",
                min_value=0
            ),

            _number(
                interface.get("throughput_out_mbps"),
                "throughput_out_mbps",
                min_value=0
            ),

            _number(
                interface.get("utilization_max_pct"),
                "utilization_max_pct",
                min_value=0
            )
        ))

        count += cur.rowcount

    return count, False


# ==========================================================
# STOCKAGE DES MESURES ICMP
# ==========================================================

def _save_icmp(
    cur,
    event,
    equipement_id,
    observed_at,
    cycle_id
):
    """
    Enregistre les métriques ICMP de l'équipement.
    """

    cur.execute("""
        INSERT INTO mesures_icmp (
            equipement_id,
            "timestamp",
            cycle_id,
            latency_avg_ms,
            packet_loss_pct,
            rtt_variation_ms
        )

        VALUES (%s, %s, %s, %s, %s, %s)

        ON CONFLICT DO NOTHING

    """, (
        equipement_id,
        observed_at,
        cycle_id,

        _number(
            event.get("latency_avg_ms"),
            "latency_avg_ms",
            min_value=0
        ),

        _number(
            event.get("packet_loss_pct"),
            "packet_loss_pct",
            min_value=0,
            max_value=100
        ),

        _number(
            event.get("rtt_variation_ms"),
            "rtt_variation_ms",
            min_value=0
        )
    ))

    return cur.rowcount == 0


# ==========================================================
# VÉRIFICATION DE LA DISPONIBILITÉ DE L'OBSERVATION
# ==========================================================

def _observation_ready(
    cur,
    equipement_id,
    cycle_id
):
    """
    Vérifie si les mesures SNMP et ICMP
    du même équipement et du même cycle
    sont disponibles dans PostgreSQL.
    """

    cur.execute("""
        SELECT

            EXISTS (
                SELECT 1
                FROM mesures_snmp
                WHERE equipement_id = %s
                  AND cycle_id = %s
            )

            AND

            EXISTS (
                SELECT 1
                FROM mesures_icmp
                WHERE equipement_id = %s
                  AND cycle_id = %s
            )

    """, (
        equipement_id,
        cycle_id,
        equipement_id,
        cycle_id
    ))

    return cur.fetchone()[0]


# ==========================================================
# PUBLICATION D'UN MESSAGE DANS AMAZON SQS
# ==========================================================

def _publish_analysis_message(device_id, cycle_id):
    """
    Publie une demande d'analyse dans Amazon SQS.
    """

    queue_url = os.environ["ANALYSIS_QUEUE_URL"]

    # Construction du message SQS.

    message = {
        "schema": "netsentinel.analysis.v1",
        "device_id": device_id,
        "cycle_id": cycle_id
    }

    # Création du client Amazon SQS.

    sqs = boto3.client(
        "sqs",
        config=Config(
            connect_timeout=3,
            read_timeout=5,
            retries={
                "mode": "standard",
                "total_max_attempts": 2
            }
        )
    )

    # Publication du message.

    response = sqs.send_message(
        QueueUrl=queue_url,
        MessageBody=json.dumps(message)
    )

    message_id = response["MessageId"]

    LOG.info(
        "NETSENTINEL_SQS_PUBLISHED "
        "device_id=%s "
        "cycle_id=%s "
        "message_id=%s",

        device_id,
        cycle_id,
        message_id
    )

    return message_id


# FONCTION PRINCIPALE LAMBDA1
def lambda_handler(event, context):

    # 1. Validation du message reçu depuis AWS IoT Core.
    if not isinstance(event, dict):
        raise ValueError(
            "Message MQTT doit être un objet JSON"
        )

    schema = event.get("schema")

    if schema not in (
        "netsentinel.snmp.v1",
        "netsentinel.icmp.v1"
    ):
        raise ValueError(
            f"Schéma non pris en charge: {schema!r}"
        )

    device_id = event.get("device_id")

    if not isinstance(device_id, str) or not device_id.strip():
        raise ValueError("device_id manquant")

    # 2. Vérification du topic MQTT.
    topic = event.get("mqtt_topic", "")

    metric_type = (
        "snmp"
        if schema == "netsentinel.snmp.v1"
        else "icmp"
    )

    expected_topic = (
        f"netsentinel/{metric_type}/{device_id}"
    )

    if topic and topic != expected_topic:
        raise ValueError(
            "Topic MQTT incompatible avec le schéma ou device_id"
        )

    # 3. Extraction du timestamp et du cycle.
    observed_at = _timestamp(event, schema)

    cycle_id = _cycle_id(event)

    # 4. Connexion à PostgreSQL.
    conn = connect_db()

    try:

        cur = conn.cursor()

        # Création ou mise à jour de l'équipement.

        equipement_id = _upsert_device(
            cur,
            event,
            device_id,
            schema
        )

        # 5. Stockage des mesures SNMP ou ICMP.
        if schema == "netsentinel.snmp.v1":

            interfaces_saved, duplicate = _save_snmp(
                cur,
                event,
                equipement_id,
                observed_at,
                cycle_id
            )

            kind = "SNMP"

        else:

            duplicate = _save_icmp(
                cur,
                event,
                equipement_id,
                observed_at,
                cycle_id
            )

            interfaces_saved = 0

            kind = "ICMP"

        # 6. Vérifier la disponibilité des deux mesures.
        observation_ready = _observation_ready(
            cur,
            equipement_id,
            cycle_id
        )

        # 7. Validation de la transaction PostgreSQL.
        conn.commit()

        LOG.info(
            "NETSENTINEL_STORED "
            "type=%s "
            "device_id=%s "
            "cycle_id=%s "
            "timestamp=%s "
            "duplicate=%s "
            "interfaces_saved=%s "
            "observation_ready=%s",

            kind,
            device_id,
            cycle_id,
            observed_at.isoformat(),
            duplicate,
            interfaces_saved,
            observation_ready
        )

    except Exception:

        conn.rollback()

        LOG.exception(
            "Échec d'écriture PostgreSQL "
            "device_id=%s cycle_id=%s",

            device_id,
            cycle_id
        )

        raise

    finally:

        conn.close()


    message_id = None

    if observation_ready:

        try:

            message_id = _publish_analysis_message(
                device_id,
                cycle_id
            )

        except Exception:

            LOG.exception(
                "NETSENTINEL_SQS_ERROR "
                "device_id=%s cycle_id=%s",

                device_id,
                cycle_id
            )


            raise

    else:

        LOG.info(
            "NETSENTINEL_WAITING_FOR_MEASURES "
            "device_id=%s cycle_id=%s",

            device_id,
            cycle_id
        )

    # 9. Retourner le résultat du traitement.
    return {
        "status": "stored",
        "type": kind,
        "device_id": device_id,
        "cycle_id": cycle_id,
        "duplicate": duplicate,
        "interfaces_saved": interfaces_saved,
        "observation_ready": observation_ready,
        "sqs_published": message_id is not None,
        "sqs_message_id": message_id
    }