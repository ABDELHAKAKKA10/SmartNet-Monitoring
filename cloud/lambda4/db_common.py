import json
import os
import ssl
from pathlib import Path

import boto3
import pg8000.dbapi

_CERT = Path(__file__).with_name("global-bundle.pem")


def connect_db():
    secret_arn = os.environ["DB_SECRET_ARN"]
    secret_result = boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)
    secret = json.loads(secret_result["SecretString"])
    ssl_context = ssl.create_default_context(cafile=str(_CERT))

    return pg8000.dbapi.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        database=os.environ["DB_NAME"],
        user=secret["username"],
        password=secret["password"],
        timeout=6,
        ssl_context=ssl_context,
    )
