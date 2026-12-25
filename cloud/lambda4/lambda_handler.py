import json
import logging

from datetime import datetime, timezone, timedelta
from decimal import Decimal
from uuid import UUID

from db_common import connect_db


LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


# ==========================================================
# CONFIGURATION
# ==========================================================

MAX_CYCLES = 10

MAX_ROWS = 1000

MAX_RESPONSE_BYTES = 5_000_000


# ==========================================================
# CONVERSION DES DONNEES POSTGRESQL EN JSON
# ==========================================================

def json_default(value):

    if isinstance(value, datetime):

        return value.isoformat()

    if isinstance(value, UUID):

        return str(value)

    if isinstance(value, Decimal):

        return float(value)

    raise TypeError(
        f"Unsupported JSON type: {type(value).__name__}"
    )


# ==========================================================
# EXECUTION DES REQUETES SQL
# ==========================================================

def fetch_rows(cur, sql, params=()):

    cur.execute(sql, params)

    columns = [
        column[0]
        for column in cur.description
    ]

    rows = cur.fetchall()

    if len(rows) > MAX_ROWS:

        raise ValueError(
            "Too many rows. Request a smaller range."
        )

    return [

        dict(zip(columns, row))

        for row in rows

    ]


# ==========================================================
# VALIDATION DES CYCLES
# ==========================================================

def validate_cycle_range(event):

    start = event.get("start_cycle")

    end = event.get("end_cycle")


    if type(start) is not int or type(end) is not int:

        raise ValueError(
            "start_cycle and end_cycle must be integers"
        )

    if not 0 < start < end <= 9223372036854775807:

        raise ValueError("Invalid cycle range")

    if end - start > MAX_CYCLES:

        raise ValueError(
            f"Maximum {MAX_CYCLES} cycles per request"
        )

    return start, end


# ==========================================================
# VALIDATION DES PERIODES TEMPORELLES
# ==========================================================

def parse_timestamp(value):

    if not isinstance(value, str):

        raise ValueError("ISO8601 timestamp required")

    stamp = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if stamp.tzinfo is None:

        raise ValueError("Timezone required")

    return stamp.astimezone(timezone.utc)


def validate_time_range(event):

    start = parse_timestamp(event.get("start"))

    end = parse_timestamp(event.get("end"))

    if not timedelta(0) < end - start <= timedelta(minutes=5):

        raise ValueError(
            "Time range must be greater than zero "
            "and less than or equal to 5 minutes"
        )

    return start, end


# ==========================================================
# ETAT DE LA CONNEXION POSTGRESQL
# ==========================================================

def health(cur):

    cur.execute("""
        SELECT
            current_user,
            current_setting('transaction_read_only')
    """)

    username, read_only = cur.fetchone()

    if username != "netsentinel_dashboard":

        raise RuntimeError(
            "Unexpected PostgreSQL user"
        )

    if read_only != "on":

        raise RuntimeError(
            "Read-only transaction required"
        )

    return {

        "status": "READY",

        "database": "OK",

        "username": username,

        "access": "READ_ONLY"

    }


# ==========================================================
# DASHBOARD 1 :
# INVENTAIRE ET INDICATEURS GLOBAUX
# ==========================================================

def inventory(cur):

    equipements = fetch_rows(cur, """

        SELECT

            id,
            device_id,
            hostname,
            device_type,
            host(management_ip) AS management_ip

        FROM equipements

        ORDER BY device_id

    """)


    interfaces = fetch_rows(cur, """

        SELECT

            r.id,

            r.equipement_id,

            e.device_id,

            r.if_name,

            r.if_index,

            host(r.ip_address) AS ip_address,

            r.ip_mac::text AS ip_mac

        FROM interfaces_reseau r

        JOIN equipements e

            ON e.id = r.equipement_id

        ORDER BY e.device_id, r.if_name

    """)


    # Nombre de cycles de collecte distincts.

    cur.execute("""

        SELECT COUNT(*)

        FROM (

            SELECT cycle_id
            FROM mesures_snmp
            WHERE cycle_id IS NOT NULL

            UNION

            SELECT cycle_id
            FROM mesures_icmp
            WHERE cycle_id IS NOT NULL

            UNION

            SELECT cycle_id
            FROM mesures_interfaces
            WHERE cycle_id IS NOT NULL

        ) cycles

    """)

    total_cycles = cur.fetchone()[0]


    # Nombre de couples équipement/cycle
    # dont les mesures SNMP et ICMP sont disponibles.

    cur.execute("""

        SELECT COUNT(*)

        FROM mesures_snmp s

        JOIN mesures_icmp i

            ON i.equipement_id = s.equipement_id

            AND i.cycle_id = s.cycle_id

        WHERE s.cycle_id IS NOT NULL

    """)

    complete_observations = cur.fetchone()[0]


    cur.execute("SELECT COUNT(*) FROM anomalies")

    total_anomalies = cur.fetchone()[0]


    cur.execute("SELECT COUNT(*) FROM analysis_runs")

    total_analyses = cur.fetchone()[0]


    cur.execute("""

        SELECT MAX(cycle_id)

        FROM (

            SELECT cycle_id FROM mesures_snmp

            UNION ALL

            SELECT cycle_id FROM mesures_icmp

            UNION ALL

            SELECT cycle_id FROM mesures_interfaces

        ) cycles

    """)

    latest_cycle = cur.fetchone()[0]


    counts = {}

    for table in (

        "mesures_snmp",

        "mesures_icmp",

        "mesures_interfaces"

    ):

        cur.execute(
            f"SELECT COUNT(*) FROM {table}"
        )

        counts[table] = cur.fetchone()[0]


    return {

        "status": "OK",

        "summary": {

            "total_equipements": len(equipements),

            "total_interfaces": len(interfaces),

            "total_cycles": total_cycles,

            "complete_observations": complete_observations,

            "total_analyses": total_analyses,

            "total_anomalies": total_anomalies,

            "latest_cycle": latest_cycle,

            **counts

        },

        "equipements": equipements,

        "interfaces": interfaces

    }


# ==========================================================
# DASHBOARD 2 :
# RECUPERATION DES MESURES SNMP
# ==========================================================

SNMP_SQL = """

    SELECT

        s.id,

        s.equipement_id,

        e.device_id,

        s.cycle_id,

        s."timestamp",

        s.cpu_pct,

        s.ram_pct,

        s.uptime_s

    FROM mesures_snmp s

    JOIN equipements e

        ON e.id = s.equipement_id

    WHERE s.cycle_id >= %s

      AND s.cycle_id < %s

    ORDER BY s.cycle_id, e.device_id

    LIMIT 1001

"""


# ==========================================================
# DASHBOARD 2 :
# RECUPERATION DES MESURES ICMP
# ==========================================================

ICMP_SQL = """

    SELECT

        m.id,

        m.equipement_id,

        e.device_id,

        m.cycle_id,

        m."timestamp",

        m.latency_avg_ms,

        m.packet_loss_pct,

        m.rtt_variation_ms

    FROM mesures_icmp m

    JOIN equipements e

        ON e.id = m.equipement_id

    WHERE m.cycle_id >= %s

      AND m.cycle_id < %s

    ORDER BY m.cycle_id, e.device_id

    LIMIT 1001

"""


# ==========================================================
# DASHBOARD 3 :
# RECUPERATION DES MESURES DES INTERFACES
# ==========================================================

INTERFACE_SQL = """

    SELECT

        m.id,

        m.interface_id,

        r.equipement_id,

        e.device_id,

        r.if_name,

        m.cycle_id,

        m."timestamp",

        m.traffic_in_mb,

        m.traffic_out_mb,

        m.throughput_in_mbps,

        m.throughput_out_mbps,

        m.utilization_pct

    FROM mesures_interfaces m

    JOIN interfaces_reseau r

        ON r.id = m.interface_id

    JOIN equipements e

        ON e.id = r.equipement_id

    WHERE m.cycle_id >= %s

      AND m.cycle_id < %s

    ORDER BY

        m.cycle_id,

        e.device_id,

        r.if_name

    LIMIT 1001

"""


def load_cycles(cur, event):

    start, end = validate_cycle_range(event)

    params = (start, end)

    snmp = fetch_rows(
        cur,
        SNMP_SQL,
        params
    )

    icmp = fetch_rows(
        cur,
        ICMP_SQL,
        params
    )

    interfaces = fetch_rows(
        cur,
        INTERFACE_SQL,
        params
    )

    return {

        "status": "OK",

        "start_cycle": start,

        "end_cycle": end,

        "counts": {

            "snmp": len(snmp),

            "icmp": len(icmp),

            "interfaces": len(interfaces)

        },

        "snmp": snmp,

        "icmp": icmp,

        "interfaces": interfaces

    }


# ==========================================================
# DASHBOARD 4 :
# RECUPERATION DES ANOMALIES
# ==========================================================

ANOMALIES_SQL = """

    SELECT

        a.id,

        a.equipement_id,

        e.device_id,

        a.interface_id,

        r.if_name,

        a.cycle_id,

        a.observed_at,

        a.detected_at,

        a.detection_method,

        a.anomaly_type,

        a.anomaly_score,

        a.metric_name,

        a.metric_value,

        a.feature_contributions,

        a.model_name,

        a.model_version,

        a.threshold,

        a.base_value,

        a.detection_details

    FROM anomalies a

    JOIN equipements e

        ON e.id = a.equipement_id

    LEFT JOIN interfaces_reseau r

        ON r.id = a.interface_id

    WHERE a.detected_at >= %s

      AND a.detected_at < %s

    ORDER BY a.detected_at, a.id

    LIMIT 1001

"""


# ==========================================================
# RECUPERATION DES RESULTATS D'ANALYSE
# ==========================================================

ANALYSIS_RUNS_SQL = """

    SELECT

        a.equipement_id,

        e.device_id,

        a.cycle_id,

        a.completed_at,

        a.counts

    FROM analysis_runs a

    JOIN equipements e

        ON e.id = a.equipement_id

    WHERE a.completed_at >= %s

      AND a.completed_at < %s

    ORDER BY

        a.completed_at,

        e.device_id,

        a.cycle_id

    LIMIT 1001

"""


def load_results(cur, event):

    start, end = validate_time_range(event)

    params = (start, end)

    anomalies = fetch_rows(

        cur,

        ANOMALIES_SQL,

        params

    )

    analyses = fetch_rows(

        cur,

        ANALYSIS_RUNS_SQL,

        params

    )

    return {

        "status": "OK",

        "start": start.isoformat(),

        "end": end.isoformat(),

        "counts": {

            "anomalies": len(anomalies),

            "analyses": len(analyses)

        },

        "anomalies": anomalies,

        "analyses": analyses

    }


# ==========================================================
# FONCTION PRINCIPALE DE LAMBDA4
# ==========================================================

def lambda_handler(event, context):

    if not isinstance(event, dict):

        raise ValueError("JSON object required")


    action = event.get("action", "health")


    allowed_actions = (

        "health",

        "inventory",

        "cycles",

        "results"

    )


    if action not in allowed_actions:

        raise ValueError("Unsupported action")


    db = connect_db()

    try:

        cur = db.cursor()

        # Protection supplémentaire :
        # toutes les transactions sont en lecture seule.

        cur.execute("""

            SET TRANSACTION
            ISOLATION LEVEL REPEATABLE READ,
            READ ONLY

        """)

        if action == "health":

            result = health(cur)

        elif action == "inventory":

            result = inventory(cur)

        elif action == "cycles":

            result = load_cycles(cur, event)

        else:

            result = load_results(cur, event)


        # Conversion sécurisée vers un format
        # entièrement sérialisable en JSON.

        encoded = json.dumps(

            result,

            default=json_default,

            allow_nan=False

        )


        # Éviter les réponses Lambda trop volumineuses.

        if len(encoded.encode("utf-8")) > MAX_RESPONSE_BYTES:

            raise ValueError(
                "Response too large. Request a smaller range."
            )


        LOG.info(

            "NETSENTINEL_DASHBOARD_READ "
            "action=%s response_bytes=%s",

            action,

            len(encoded.encode("utf-8"))

        )

        return json.loads(encoded)

    except Exception:

        LOG.exception(
            "Dashboard data retrieval failed"
        )

        raise

    finally:

        db.close()
