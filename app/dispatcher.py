import json
import logging
import os

import boto3
from botocore.config import Config

from background_db import connect, stop


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("dispatcher")

queue_url = os.environ["ORDERS_QUEUE_URL"]

sqs = boto3.client(
    "sqs",
    region_name=os.environ["AWS_REGION"],
    config=Config(
        connect_timeout=5,
        read_timeout=10,
        retries={"mode": "standard", "total_max_attempts": 2}
    )
)

log.info("Dispatcher started")

while not stop.is_set():
    try:
        dispatched = False

        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT event_id, order_id
                    FROM public.order_outbox
                    WHERE sent_at IS NULL
                    ORDER BY created_at, event_id
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                """)

                event = cursor.fetchone()

                if event:
                    sqs.send_message(
                        QueueUrl=queue_url,
                        MessageBody=json.dumps({
                            "event_id": str(event["event_id"]),
                            "order_id": str(event["order_id"])
                        })
                    )

                    cursor.execute("""
                        UPDATE public.order_outbox
                        SET sent_at = NOW()
                        WHERE event_id = %s
                    """, (event["event_id"],))

                    dispatched = True

        if dispatched:
            log.info("Dispatched order %s", event["order_id"])
        else:
            stop.wait(2)

    except Exception:
        log.exception("Dispatch failed; outbox entry remains for retry")
        stop.wait(5)

log.info("Dispatcher stopped")