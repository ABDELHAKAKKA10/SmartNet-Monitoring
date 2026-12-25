import json
import logging
import os

from pathlib import Path

import boto3

from db_common import connect_db


LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


TABLES = (
    "equipements",
    "interfaces_reseau",
    "mesures_snmp",
    "mesures_interfaces",
    "mesures_icmp",
    "anomalies",
    "analysis_runs"
)


# CREATION DE L'UTILISATEUR POSTGRESQL POUR LAMBDA4
def create_dashboard_reader(cur):

    secret_arn = os.environ["DASHBOARD_SECRET_ARN"]

    secretsmanager = boto3.client("secretsmanager")

    response = secretsmanager.get_secret_value(
        SecretId=secret_arn
    )

    secret = json.loads(response["SecretString"])

    username = secret["username"]

    password = secret["password"]

    if username != "netsentinel_dashboard":

        raise ValueError("Unexpected dashboard username")

    if not isinstance(password, str) or len(password) < 24:

        raise ValueError("Invalid dashboard password")

    # Vérification du schéma PostgreSQL.

    cur.execute("SELECT current_schema()")

    if cur.fetchone()[0] != "public":

        raise RuntimeError("Unexpected database schema")

    # Vérification de l'existence du rôle.

    cur.execute("""
        SELECT
            rolsuper,
            rolcreatedb,
            rolcreaterole,
            rolreplication,
            rolbypassrls

        FROM pg_roles

        WHERE rolname = %s

    """, (username,))

    role = cur.fetchone()

    if role is None:

        cur.execute("""
            CREATE ROLE netsentinel_dashboard
            LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            NOBYPASSRLS
        """)

    elif any(role):

        raise RuntimeError(
            "Dashboard role has unexpected privileges"
        )


    try:

        cur.execute("""
            SELECT format(
                'ALTER ROLE %I LOGIN PASSWORD %L',
                %s::text,
                %s::text
            )
        """, (
            username,
            password
        ))

        statement = cur.fetchone()[0]

        cur.execute(statement)

    except Exception:

        raise RuntimeError(
            "Dashboard password configuration failed"
        ) from None

    # Autorisation de connexion à la base.

    cur.execute("""
        GRANT CONNECT ON DATABASE netsentinel
        TO netsentinel_dashboard
    """)

    # Autorisation d'accès au schéma public.

    cur.execute("""
        GRANT USAGE ON SCHEMA public
        TO netsentinel_dashboard
    """)

    # Configuration des permissions sur les tables.

    permissions = {}

    for table in TABLES:

        cur.execute(f"""
            REVOKE ALL PRIVILEGES
            ON TABLE public.{table}
            FROM netsentinel_dashboard
        """)

        cur.execute(f"""
            GRANT SELECT
            ON TABLE public.{table}
            TO netsentinel_dashboard
        """)

        # Vérification des permissions effectives.

        cur.execute("""
            SELECT

                has_table_privilege(
                    'netsentinel_dashboard',
                    %s::text,
                    'SELECT'
                ),

                has_table_privilege(
                    'netsentinel_dashboard',
                    %s::text,
                    'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
                )

        """, (
            f"public.{table}",
            f"public.{table}"
        ))

        can_read, can_write = cur.fetchone()

        if not can_read or can_write:

            raise RuntimeError(
                f"Unexpected permissions on {table}"
            )

        permissions[table] = "SELECT"

    cur.execute("""
        ALTER ROLE netsentinel_dashboard

        SET default_transaction_read_only = on
    """)

    LOG.info(
        "NETSENTINEL_DASHBOARD_READER_READY"
    )

    return {
        "status": "DASHBOARD_READER_READY",
        "username": username,
        "access": "READ_ONLY",
        "permissions": permissions
    }


# VERIFICATION DES COLONNES CYCLE_ID
def cycle_schema(cur):

    cur.execute("""
        SELECT
            table_name,
            column_name,
            data_type,
            is_nullable

        FROM information_schema.columns

        WHERE table_schema = current_schema()

          AND table_name IN (
              'mesures_snmp',
              'mesures_icmp',
              'mesures_interfaces'
          )

          AND column_name = 'cycle_id'

        ORDER BY table_name
    """)

    return [

        {
            "table": row[0],
            "column": row[1],
            "type": row[2],
            "nullable": row[3]
        }

        for row in cur.fetchall()

    ]


# ==========================================================
# FONCTION PRINCIPALE DE MIGRATION
# ==========================================================

def lambda_handler(event, context):

    if not isinstance(event, dict):

        raise ValueError(
            "Événement attendu au format JSON objet"
        )

    action = event.get("action", "migrate")

    allowed_actions = (

        "migrate",
        "status",
        "migrate_anomalies",
        "anomalies_schema",
        "migrate_cycle_id",
        "cycle_schema",
        "create_dashboard_reader"

    )

    if action not in allowed_actions:

        raise ValueError("Action inconnue")

    migration_files = {

        "migrate": "001_schema.sql",

        "migrate_anomalies": "002_anomalies.sql",

        "migrate_cycle_id": "003_cycle_id.sql"

    }

    statements = []

    if action in migration_files:

        sql_file = Path(__file__).with_name(
            migration_files[action]
        )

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

        # Création de l'utilisateur de Lambda4.

        if action == "create_dashboard_reader":

            result = create_dashboard_reader(cur)

            db.commit()

            return result

        # Consultation du schéma des anomalies.

        if action == "anomalies_schema":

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

            return {

                "columns": [

                    {
                        "name": row[0],
                        "type": row[1],
                        "nullable": row[2]
                    }

                    for row in cur.fetchall()

                ]

            }

        # Vérification des colonnes cycle_id.

        if action == "cycle_schema":

            columns = cycle_schema(cur)

            return {

                "status": (
                    "READY"
                    if len(columns) == 3
                    else "INCOMPLETE"
                ),

                "total_columns": len(columns),

                "columns": columns

            }

        # Consultation du nombre d'enregistrements.

        if action == "status":

            counts = {}

            for table in TABLES:

                cur.execute(
                    f"SELECT COUNT(*) FROM {table}"
                )

                counts[table] = cur.fetchone()[0]

            return {

                "status": "READY",

                "counts": counts

            }

        # Exécution des migrations SQL.

        for statement in statements:

            cur.execute(statement)

        result = {

            "status": "SCHEMA_READY",

            "action": action,

            "sql_statements": len(statements)

        }

        if action == "migrate_cycle_id":

            columns = cycle_schema(cur)

            if len(columns) != 3:

                raise RuntimeError(
                    "Migration cycle_id incomplète"
                )

            if any(
                column["type"] != "bigint"
                for column in columns
            ):

                raise RuntimeError(
                    "Type cycle_id incorrect"
                )

            result["total_columns"] = len(columns)

            result["columns"] = columns

        db.commit()

        LOG.info(

            "NETSENTINEL_DB_SCHEMA_READY %s",

            action

        )

        return result

    except Exception:

        db.rollback()

        LOG.error(
            "Database migration failed: action=%s",
            action
        )

        raise

    finally:

        db.close()