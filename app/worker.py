import json
import logging
import os
from uuid import UUID

import boto3
from botocore.config import Config

from background_db import connect, stop


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("worker")

queue_url = os.environ["ORDERS_QUEUE_URL"]

sqs = boto3.client(
    "sqs",
    region_name=os.environ["AWS_REGION"],
    config=Config(
        connect_timeout=5,
        read_timeout=25,
        retries={"mode": "standard", "total_max_attempts": 2}
    )
)

log.info("Worker started")

while not stop.is_set():
    try:
        response = sqs.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=20,
            VisibilityTimeout=60
        )
    except Exception:
        log.exception("Unable to receive messages")
        stop.wait(5)
        continue

    for message in response.get("Messages", []):
        try:
            event = json.loads(message["Body"])
            order_id = UUID(event["order_id"])

            with connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute("""
                        SELECT status
                        FROM public.orders
                        WHERE order_id = %s
                        FOR UPDATE
                    """, (order_id,))

                    order = cursor.fetchone()

                    if order is None:
                        raise ValueError("Message references a missing order")

                    if order["status"] == "PENDING":
                        cursor.execute("""
                            UPDATE public.orders
                            SET status = 'COMPLETED',
                                updated_at = NOW()
                            WHERE order_id = %s
                        """, (order_id,))

                        outcome = "completed"
                    else:
                        outcome = "already terminal; skipped"

            # Database changes have committed before message deletion.
            sqs.delete_message(
                QueueUrl=queue_url,
                ReceiptHandle=message["ReceiptHandle"]
            )

            log.info("Order %s: %s", order_id, outcome)

        except Exception:
            log.exception("Processing failed; message left for retry")

log.info("Worker stopped")