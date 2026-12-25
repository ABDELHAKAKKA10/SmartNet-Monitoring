import json
import logging
import os
import hashlib

from pathlib import Path
from functools import lru_cache

import boto3
import pandas as pd

from db_common import connect_db
from shap_explainer import AnomalyExplainer
from rule_based_detector import detect_uptime_anomaly
from features import equipment_features, interface_features


# ==========================================================
# CONFIGURATION
# ==========================================================

LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


FEATURES = {

    "equipements": [
        "cpu_pct",
        "ram_pct",
        "latency_avg_ms",
        "packet_loss_pct",
        "rtt_variation_ms"
    ],

    "interfaces": [
        "utilization_in_pct",
        "utilization_out_pct"
    ]

}


# ==========================================================
# CHARGEMENT DES MODELES IA DEPUIS AMAZON S3
# ==========================================================

@lru_cache(maxsize=2)
def engine(kind):

    if kind not in FEATURES:
        raise ValueError("Unknown model")

    versions = json.loads(
        os.environ["ARTIFACT_VERSIONS"]
    )

    bucket = os.environ["AI_BUCKET"]

    s3 = boto3.client("s3")

    files = []

    dig = hashlib.sha256()

    for key in (

        f"models/isolation_forest_{kind}.joblib",

        f"background/{kind}_background.csv"

    ):

        version = versions[key]

        if not version or version in ("null", "None"):
            raise ValueError("S3 VersionId required")

        response = s3.get_object(

            Bucket=bucket,

            Key=key,

            VersionId=version

        )

        body = response["Body"]

        try:

            content = body.read()

        finally:

            body.close()

        path = Path("/tmp") / Path(key).name

        path.write_bytes(content)

        dig.update(
            hashlib.sha256(content).digest()
        )

        files.append(path)

    explainer = AnomalyExplainer(

        files[0],

        pd.read_csv(files[1])

    )

    if (
        explainer.kind != kind
        or explainer.features != FEATURES[kind]
    ):
        raise ValueError("Wrong artifact or features")

    return explainer, "sha256:" + dig.hexdigest()


# ==========================================================
# REQUETE SQL :
# IDENTIFICATION DE L'EQUIPEMENT ET VERIFICATION DU CYCLE
# ==========================================================

CHECK_ANALYSIS_SQL = """

    SELECT
        e.id,

        EXISTS (
            SELECT 1
            FROM analysis_runs a

            WHERE a.equipement_id = e.id
              AND a.cycle_id = %s
        )

    FROM equipements e

    WHERE e.device_id = %s

"""


# ==========================================================
# REQUETE SQL :
# RECUPERATION DES MESURES SNMP ET ICMP DE L'EQUIPEMENT
# ==========================================================

SNMP_SQL = """

    SELECT

        s."timestamp",

        s.cpu_pct,

        s.ram_pct,

        s.uptime_s,

        p.uptime_s,

        p."timestamp",

        i.latency_avg_ms,

        i.packet_loss_pct,

        i.rtt_variation_ms

    FROM mesures_snmp s

    JOIN mesures_icmp i

        ON i.equipement_id = s.equipement_id

        AND i.cycle_id = s.cycle_id

    LEFT JOIN LATERAL (

        SELECT

            previous.uptime_s,

            previous."timestamp"

        FROM mesures_snmp previous

        WHERE previous.equipement_id = s.equipement_id

          AND previous."timestamp" < s."timestamp"

          AND (
              previous.cycle_id IS NULL
              OR previous.cycle_id < s.cycle_id
          )

        ORDER BY

            previous."timestamp" DESC,

            previous.id DESC

        LIMIT 1

    ) p ON TRUE

    WHERE s.equipement_id = %s

      AND s.cycle_id = %s

"""


# ==========================================================
# REQUETE SQL :
# RECUPERATION DES MESURES DES INTERFACES
# ==========================================================

INTERFACE_SQL = """

    SELECT

        m.interface_id,

        r.if_name,

        m."timestamp",

        m.throughput_in_mbps,

        m.throughput_out_mbps,

        m.utilization_pct

    FROM mesures_interfaces m

    JOIN interfaces_reseau r

        ON r.id = m.interface_id

    WHERE r.equipement_id = %s

      AND m.cycle_id = %s

    ORDER BY r.if_name

    LIMIT 301

"""


# ==========================================================
# REQUETE SQL :
# STOCKAGE DES ANOMALIES
# ==========================================================

INSERT_SQL = """

    INSERT INTO anomalies (

        equipement_id,

        interface_id,

        observed_at,

        cycle_id,

        anomaly_score,

        anomaly_type,

        metric_name,

        metric_value,

        feature_contributions,

        model_name,

        threshold,

        base_value,

        detection_method,

        model_version,

        detection_details

    )

    VALUES (

        %s, %s, %s, %s, %s,

        %s, %s, %s, %s::jsonb, %s,

        %s, %s, %s, %s, %s::jsonb

    )

    ON CONFLICT DO NOTHING

    RETURNING id

"""


# ==========================================================
# REQUETE SQL :
# ENREGISTREMENT DU CYCLE D'ANALYSE
# ==========================================================

REGISTER_ANALYSIS_SQL = """

    INSERT INTO analysis_runs (

        equipement_id,

        cycle_id

    )

    VALUES (%s, %s)

    ON CONFLICT (
        equipement_id,
        cycle_id
    )

    DO NOTHING

    RETURNING cycle_id

"""


# ==========================================================
# REQUETE SQL :
# ENREGISTREMENT DES STATISTIQUES D'ANALYSE
# ==========================================================

UPDATE_ANALYSIS_SQL = """

    UPDATE analysis_runs

    SET

        completed_at = clock_timestamp(),

        counts = %s::jsonb

    WHERE equipement_id = %s

      AND cycle_id = %s

"""


# ==========================================================
# VALIDATION DES IDENTIFIANTS
# ==========================================================

def validate_identifiers(device_id, cycle_id):

    if not isinstance(device_id, str) or not device_id.strip():

        raise ValueError("device_id must be a nonempty string")

    if type(cycle_id) is not int:

        raise ValueError("cycle_id must be an integer")

    if not 1 <= cycle_id <= 9223372036854775807:

        raise ValueError("Invalid cycle_id")


# ==========================================================
# CONVERSION JSON
# ==========================================================

def json_or_null(value):

    if value is None:

        return None

    return json.dumps(

        value,

        allow_nan=False

    )


# ==========================================================
# DETECTION DES ANOMALIES PAR ISOLATION FOREST ET SHAP
# ==========================================================

def ai_record(kind, feat):

    explainer, version = engine(kind)

    result = explainer.explain(feat)

    if result["prediction"] != -1:

        return None

    metric = result["main_metric"]

    anomaly_type = (

        "equipment_behavior_anomaly"

        if kind == "equipements"

        else "interface_utilization_anomaly"

    )

    return {

        "anomaly_score":
            result["anomaly_score"],

        "anomaly_type":
            anomaly_type,

        "metric_name":
            metric,

        "metric_value":
            feat[metric] if metric else None,

        "feature_contributions":
            result["feature_contributions"],

        "model_name":
            kind,

        "threshold":
            result["threshold"],

        "base_value":
            result["base_value"],

        "detection_method":
            "isolation_forest",

        "model_version":
            version,

        "detection_details":
            None

    }


# ==========================================================
# DETECTION DES ANOMALIES FONDEE SUR LES REGLES
# ==========================================================

def rule_record(result):

    return {

        "anomaly_score":
            None,

        "anomaly_type":
            result["anomaly_type"],

        "metric_name":
            result["metric_name"],

        "metric_value":
            result["metric_value"],

        "feature_contributions":
            None,

        "model_name":
            None,

        "threshold":
            None,

        "base_value":
            None,

        "detection_method":
            "rule_based",

        "model_version":
            None,

        "detection_details":
            result["detection_details"]

    }


# ==========================================================
# VERIFICATION DU TEMPS D'EXECUTION RESTANT
# ==========================================================

def check_time(context):

    if (

        context is not None

        and context.get_remaining_time_in_millis() < 15000

    ):

        raise RuntimeError(

            "Too little time remaining; retry analysis"

        )


# ==========================================================
# MIGRATION DU SCHEMA POSTGRESQL
# ==========================================================

def apply_migration(filename):

    sql_file = Path(__file__).with_name(filename)

    statements = [

        statement.strip()

        for statement in sql_file.read_text(
            encoding="utf-8"
        ).split(";")

        if statement.strip()

    ]

    db = connect_db()

    try:

        cur = db.cursor()

        for statement in statements:

            cur.execute(statement)

        # Vérification de la migration des cycles.

        if filename == "004_analysis_cycles.sql":

            cur.execute("""

                SELECT cycle_id

                FROM anomalies

                LIMIT 0

            """)

            cur.execute("""

                SELECT

                    equipement_id,

                    cycle_id,

                    completed_at,

                    counts

                FROM analysis_runs

                LIMIT 0

            """)

        result = {

            "status": "SCHEMA_READY",

            "migration": filename,

            "sql_statements": len(statements)

        }

        if filename == "002_anomalies.sql":

            cur.execute("""

                SELECT

                    column_name,

                    data_type,

                    is_nullable

                FROM information_schema.columns

                WHERE table_schema = current_schema()

                  AND table_name = 'anomalies'

                ORDER BY ordinal_position

            """)

            columns = [

                {

                    "name": row[0],

                    "type": row[1],

                    "nullable": row[2]

                }

                for row in cur.fetchall()

            ]

            result["total_columns"] = len(columns)

            result["columns"] = columns

        db.commit()

        LOG.info(

            "NETSENTINEL_SCHEMA_READY %s",

            filename

        )

        return result

    except Exception:

        db.rollback()

        LOG.exception("Database migration failed")

        raise

    finally:

        db.close()


# ==========================================================
# RECUPERATION DES MESURES DU CYCLE
# ==========================================================

def load_cycle(device_id, cycle_id, dry_run):

    db = connect_db()

    try:

        cur = db.cursor()

        # Vérification de l'existence de l'équipement
        # et du traitement préalable du cycle.

        cur.execute(

            CHECK_ANALYSIS_SQL,

            (
                cycle_id,
                device_id
            )

        )

        row = cur.fetchone()

        if row is None:

            raise ValueError(

                f"Unknown device_id: {device_id}"

            )

        equipement_id, already_analyzed = row

        if already_analyzed and not dry_run:

            return equipement_id, True, None, []

        # Récupération des mesures SNMP et ICMP.

        cur.execute(

            SNMP_SQL,

            (
                str(equipement_id),
                cycle_id
            )

        )

        equipment_row = cur.fetchone()

        if equipment_row is None:

            raise RuntimeError(

                f"Incomplete observation: "
                f"device_id={device_id}, "
                f"cycle_id={cycle_id}"

            )

        # Vérification qu'une seule observation
        # d'équipement correspond au cycle.

        if cur.fetchone() is not None:

            raise RuntimeError(

                "Multiple observations for the same cycle"

            )

        # Récupération des mesures des interfaces.

        cur.execute(

            INTERFACE_SQL,

            (
                str(equipement_id),
                cycle_id
            )

        )

        interfaces = cur.fetchall()

        if len(interfaces) > 300:

            raise RuntimeError(

                "Too many interfaces"

            )

        return (

            equipement_id,

            False,

            equipment_row,

            interfaces

        )

    finally:

        db.close()


# ==========================================================
# STOCKAGE ATOMIQUE DES RESULTATS D'ANALYSE
# ==========================================================

def save_analysis(

    equipement_id,

    cycle_id,

    pending,

    stats,

    context

):

    check_time(context)

    db = connect_db()

    try:

        cur = db.cursor()

        # Réservation transactionnelle de l'enregistrement
        # de suivi de l'analyse.
        #
        # Si deux Lambda traitent simultanément le même
        # message, une seule pourra enregistrer le résultat.

        cur.execute(

            REGISTER_ANALYSIS_SQL,

            (

                str(equipement_id),

                cycle_id

            )

        )

        if cur.fetchone() is None:

            db.rollback()

            return False

        # Enregistrement des anomalies détectées.

        for interface_id, stamp, record in pending:

            check_time(context)

            cur.execute(

                INSERT_SQL,

                (

                    str(equipement_id),

                    str(interface_id)
                    if interface_id is not None
                    else None,

                    stamp,

                    cycle_id,

                    record["anomaly_score"],

                    record["anomaly_type"],

                    record["metric_name"],

                    record["metric_value"],

                    json_or_null(
                        record["feature_contributions"]
                    ),

                    record["model_name"],

                    record["threshold"],

                    record["base_value"],

                    record["detection_method"],

                    record["model_version"],

                    json_or_null(
                        record["detection_details"]
                    )

                )

            )

            key = cur.fetchone()

            if key:

                stats["inserted"] += 1

            else:

                stats["duplicates"] += 1

        # Enregistrement des statistiques du traitement,
        # même si aucune anomalie n'a été détectée.

        cur.execute(

            UPDATE_ANALYSIS_SQL,

            (

                json.dumps(
                    stats,
                    allow_nan=False
                ),

                str(equipement_id),

                cycle_id

            )

        )

        check_time(context)

        # Validation atomique de toutes les écritures.

        db.commit()

        return True

    except Exception:

        db.rollback()

        LOG.exception(

            "Analysis storage failed "
            "equipement_id=%s cycle_id=%s",

            equipement_id,

            cycle_id

        )

        raise

    finally:

        db.close()


# ==========================================================
# ANALYSE D'UNE OBSERVATION
# ==========================================================

def analyze_cycle(

    device_id,

    cycle_id,

    context,

    dry_run=False

):

    validate_identifiers(

        device_id,

        cycle_id

    )

    check_time(context)

    LOG.info(

        "NETSENTINEL_ANALYSIS_STARTED "
        "device_id=%s cycle_id=%s",

        device_id,

        cycle_id

    )

    # ------------------------------------------------------
    # 1. Vérification du cycle et récupération des mesures.
    # ------------------------------------------------------

    (

        equipement_id,

        already_analyzed,

        equipment_row,

        interfaces

    ) = load_cycle(

        device_id,

        cycle_id,

        dry_run

    )

    # ------------------------------------------------------
    # 2. Ignorer les cycles déjà analysés pour cet équipement.
    # ------------------------------------------------------

    if already_analyzed:

        LOG.info(

            "NETSENTINEL_ANALYSIS_DUPLICATE "
            "device_id=%s cycle_id=%s",

            device_id,

            cycle_id

        )

        return {

            "status": "ALREADY_ANALYZED",

            "device_id": device_id,

            "cycle_id": cycle_id

        }

    # ------------------------------------------------------
    # 3. Initialisation des statistiques.
    # ------------------------------------------------------

    stats = {

        "snmp_rows": 1,

        "icmp_rows": 1,

        "interface_rows": len(interfaces),

        "equipment_analyzed": 0,

        "interface_analyzed": 0,

        "equipment_skipped": 0,

        "interface_skipped": 0,

        "rule_analyzed": 0,

        "rule_skipped": 0,

        "anomalies_detected": 0,

        "inserted": 0,

        "duplicates": 0

    }

    pending = []

    samples = []

    # Fonction d'enregistrement temporaire
    # d'une anomalie détectée.

    def register(

        interface_id,

        stamp,

        record,

        if_name=None

    ):

        if record is None:

            return

        stats["anomalies_detected"] += 1

        pending.append(

            (

                interface_id,

                stamp,

                record

            )

        )

        if len(samples) < 10:

            samples.append({

                "device_id": device_id,

                "cycle_id": cycle_id,

                "if_name": if_name,

                "observed_at": stamp.isoformat(),

                **record

            })

    # ------------------------------------------------------
    # 4. Extraction des mesures de l'équipement.
    # ------------------------------------------------------

    (

        stamp,

        cpu,

        ram,

        uptime,

        previous_uptime,

        previous_at,

        latency,

        packet_loss,

        rtt_variation

    ) = equipment_row

    # ------------------------------------------------------
    # 5. Détection des anomalies fondée sur les règles.
    # ------------------------------------------------------

    check_time(context)

    rule = detect_uptime_anomaly(

        previous_uptime,

        uptime,

        previous_at,

        stamp

    )

    if rule["is_anomaly"] is None:

        stats["rule_skipped"] += 1

    else:

        stats["rule_analyzed"] += 1

        if rule["is_anomaly"]:

            register(

                None,

                stamp,

                rule_record(rule)

            )

    # ------------------------------------------------------
    # 6. Analyse de l'équipement avec Isolation Forest.
    # ------------------------------------------------------

    check_time(context)

    feat = equipment_features(

        cpu,

        ram,

        latency,

        packet_loss,

        rtt_variation

    )

    if feat is None:

        stats["equipment_skipped"] += 1

    else:

        stats["equipment_analyzed"] += 1

        record = ai_record(

            "equipements",

            feat

        )

        register(

            None,

            stamp,

            record

        )

    # ------------------------------------------------------
    # 7. Analyse des interfaces réseau.
    # ------------------------------------------------------

    for (

        interface_id,

        if_name,

        interface_stamp,

        throughput_in,

        throughput_out,

        utilization

    ) in interfaces:

        check_time(context)

        feat = interface_features(

            throughput_in,

            throughput_out,

            utilization

        )

        if feat is None:

            stats["interface_skipped"] += 1

            continue

        stats["interface_analyzed"] += 1

        record = ai_record(

            "interfaces",

            feat

        )

        register(

            interface_id,

            interface_stamp,

            record,

            if_name

        )

    # ------------------------------------------------------
    # 8. Stockage des résultats de l'analyse.
    # ------------------------------------------------------

    if not dry_run:

        saved = save_analysis(

            equipement_id,

            cycle_id,

            pending,

            stats,

            context

        )

        if not saved:

            LOG.info(

                "NETSENTINEL_CONCURRENT_DUPLICATE "
                "device_id=%s cycle_id=%s",

                device_id,

                cycle_id

            )

            return {

                "status": "ALREADY_ANALYZED",

                "device_id": device_id,

                "cycle_id": cycle_id

            }

    # ------------------------------------------------------
    # 9. Construction du résultat final.
    # ------------------------------------------------------

    result = {

        "status": "OK",

        "device_id": device_id,

        "cycle_id": cycle_id,

        "dry_run": dry_run,

        "counts": stats,

        "samples": samples

    }

    LOG.info(

        "NETSENTINEL_ANALYSIS_COMPLETED %s",

        json.dumps({

            "device_id": device_id,

            "cycle_id": cycle_id,

            "dry_run": dry_run,

            "counts": stats

        })

    )

    return result


# ==========================================================
# TRAITEMENT DES MESSAGES AMAZON SQS
# ==========================================================

def process_sqs_event(event, context):

    records = event.get("Records")

    if not isinstance(records, list) or not records:

        raise ValueError("Invalid SQS event")

    results = []

    for record in records:

        check_time(context)

        if not isinstance(record, dict):

            raise ValueError("Invalid SQS record")

        if record.get("eventSource") != "aws:sqs":

            raise ValueError("Unsupported event source")

        message = json.loads(record["body"])

        if not isinstance(message, dict):

            raise ValueError("Invalid SQS message")

        if message.get("schema") != "netsentinel.analysis.v1":

            raise ValueError("Unsupported message schema")

        device_id = message.get("device_id")

        cycle_id = message.get("cycle_id")

        validate_identifiers(

            device_id,

            cycle_id

        )

        LOG.info(

            "NETSENTINEL_SQS_RECEIVED "
            "message_id=%s device_id=%s cycle_id=%s",

            record.get("messageId"),

            device_id,

            cycle_id

        )

        try:

            result = analyze_cycle(

                device_id,

                cycle_id,

                context,

                dry_run=False

            )

            results.append({

                "message_id": record.get("messageId"),

                "device_id": device_id,

                "cycle_id": cycle_id,

                "status": result["status"]

            })

        except Exception:

            LOG.exception(

                "NETSENTINEL_SQS_PROCESSING_FAILED "
                "device_id=%s cycle_id=%s",

                device_id,

                cycle_id

            )

            # Propagation de l'erreur pour que le message
            # SQS puisse être retraité ultérieurement.

            raise

    return {

        "status": "OK",

        "processed_messages": len(results),

        "results": results

    }


# ==========================================================
# VERIFICATION DE L'ETAT DE LAMBDA3
# ==========================================================

def health():

    versions = {

        kind: engine(kind)[1]

        for kind in FEATURES

    }

    db = connect_db()

    try:

        cur = db.cursor()

        cur.execute("""

            SELECT

                detection_method,

                cycle_id

            FROM anomalies

            LIMIT 0

        """)

        cur.execute("""

            SELECT

                equipement_id,

                cycle_id,

                completed_at,

                counts

            FROM analysis_runs

            LIMIT 0

        """)

        return {

            "status": "READY",

            "model_versions": versions,

            "database": "OK",

            "analysis_runs": "OK",

            "sqs_consumer": "CONFIGURED_IN_CODE"

        }

    finally:

        db.close()


# ==========================================================
# FONCTION PRINCIPALE DE LAMBDA3
# ==========================================================

def lambda_handler(event, context):

    if not isinstance(event, dict):

        raise ValueError("JSON object required")

    # ------------------------------------------------------
    # Traitement automatique des événements Amazon SQS.
    # ------------------------------------------------------

    if "Records" in event:

        return process_sqs_event(

            event,

            context

        )

    # ------------------------------------------------------
    # Traitement des invocations manuelles.
    # ------------------------------------------------------

    action = event.get("action", "health")

    if action == "health":

        return health()

    if action == "migrate_anomalies":

        return apply_migration(

            "002_anomalies.sql"

        )

    if action == "migrate_analysis_cycles":

        return apply_migration(

            "004_analysis_cycles.sql"

        )

    if action in ("analyze_cycle", "analyze"):

        device_id = event.get("device_id")

        cycle_id = event.get("cycle_id")

        dry_run = event.get("dry_run", True)

        if type(dry_run) is not bool:

            raise ValueError("dry_run must be a boolean")

        return analyze_cycle(

            device_id,

            cycle_id,

            context,

            dry_run=dry_run

        )

    raise ValueError(

        "Supported actions: "

        "health, "

        "migrate_anomalies, "

        "migrate_analysis_cycles, "

        "analyze_cycle, "

        "analyze"

    )