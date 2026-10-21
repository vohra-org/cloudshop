import json
import os
import signal
import threading

import boto3
import psycopg
from psycopg.rows import dict_row


stop = threading.Event()

signal.signal(signal.SIGTERM, lambda *_: stop.set())
signal.signal(signal.SIGINT, lambda *_: stop.set())

sm = boto3.client(
    "secretsmanager",
    region_name=os.environ["AWS_REGION"]
)


def connect():
    credentials = json.loads(
        sm.get_secret_value(
            SecretId=os.environ["DB_SECRET_ARN"]
        )["SecretString"]
    )

    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=credentials["username"],
        password=credentials["password"],
        sslmode="require",
        connect_timeout=5,
        row_factory=dict_row,
        options="-c statement_timeout=10000"
    )