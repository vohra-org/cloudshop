import json
import os
import secrets

import boto3
import psycopg
from psycopg import sql


sm = boto3.client(
    "secretsmanager",
    region_name=os.environ["AWS_REGION"]
)


def get_or_create_credentials(secret_arn, username):
    """Reuse existing credentials or generate them on the first run."""
    metadata = sm.describe_secret(SecretId=secret_arn)

    has_current_version = any(
        "AWSCURRENT" in stages
        for stages in metadata.get("VersionIdsToStages", {}).values()
    )

    if has_current_version:
        credentials = json.loads(
            sm.get_secret_value(
                SecretId=secret_arn
            )["SecretString"]
        )

        if credentials.get("username") != username:
            raise ValueError(
                f"Unexpected username in secret for {username}"
            )

        if not credentials.get("password"):
            raise ValueError(
                f"Missing password in secret for {username}"
            )

        return credentials

    credentials = {
        "username": username,
        "password": secrets.token_urlsafe(32)
    }

    sm.put_secret_value(
        SecretId=secret_arn,
        SecretString=json.dumps(credentials)
    )

    return credentials


def configure_user(cursor, credentials):
    """Create a database user and synchronize its password."""
    username = credentials["username"]

    cursor.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s",
        (username,)
    )

    if cursor.fetchone() is None:
        cursor.execute(
            sql.SQL("CREATE ROLE {} LOGIN").format(
                sql.Identifier(username)
            )
        )

    cursor.execute(
        sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(
            sql.Identifier(username),
            sql.Literal(credentials["password"])
        )
    )

    cursor.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(os.environ["DB_NAME"]),
            sql.Identifier(username)
        )
    )

    cursor.execute(
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
            sql.Identifier(username)
        )
    )


def main():
    master = json.loads(
        sm.get_secret_value(
            SecretId=os.environ["MASTER_SECRET_ARN"]
        )["SecretString"]
    )

    application = get_or_create_credentials(
        os.environ["APP_SECRET_ARN"],
        "cloudshop_app"
    )

    dispatcher = get_or_create_credentials(
        os.environ["DISPATCHER_SECRET_ARN"],
        "cloudshop_dispatcher"
    )

    worker = get_or_create_credentials(
        os.environ["WORKER_SECRET_ARN"],
        "cloudshop_worker"
    )

    # All SQL changes commit together on successful completion.
    with psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=master["username"],
        password=master["password"],
        sslmode="require",
        connect_timeout=10
    ) as connection:

        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS public.products (
                    product_id VARCHAR(20) PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    price NUMERIC(10, 2) NOT NULL
                        CHECK (price >= 0)
                )
            """)

            cursor.executemany("""
                INSERT INTO public.products (
                    product_id, name, price
                )
                VALUES (%s, %s, %s)
                ON CONFLICT (product_id) DO NOTHING
            """, [
                ("P001", "Keyboard", "49.99"),
                ("P002", "Mouse", "24.99"),
                ("P003", "Monitor", "199.99")
            ])

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS public.orders (
                    order_id UUID PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    request_id UUID NOT NULL,
                    product_id VARCHAR(20) NOT NULL
                        REFERENCES public.products(product_id),
                    quantity INTEGER NOT NULL
                        CHECK (quantity > 0),
                    unit_price NUMERIC(10, 2) NOT NULL
                        CHECK (unit_price >= 0),
                    status VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                        CHECK (
                            status IN (
                                'PENDING', 'COMPLETED', 'FAILED'
                            )
                        ),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE (user_id, request_id)
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS orders_user_created_idx
                ON public.orders (user_id, created_at DESC)
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS public.order_outbox (
                    event_id UUID PRIMARY KEY,
                    order_id UUID NOT NULL UNIQUE
                        REFERENCES public.orders(order_id),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    sent_at TIMESTAMPTZ
                )
            """)

            for credentials in (application, dispatcher, worker):
                configure_user(cursor, credentials)

            # API permissions.
            cursor.execute("""
                GRANT SELECT ON public.products
                TO cloudshop_app
            """)

            cursor.execute("""
                GRANT SELECT, INSERT ON public.orders
                TO cloudshop_app
            """)

            cursor.execute("""
                GRANT INSERT ON public.order_outbox
                TO cloudshop_app
            """)

            # Dispatcher permissions.
            cursor.execute("""
                GRANT SELECT ON public.order_outbox
                TO cloudshop_dispatcher
            """)

            cursor.execute("""
                GRANT UPDATE (sent_at) ON public.order_outbox
                TO cloudshop_dispatcher
            """)

            # Worker permissions.
            cursor.execute("""
                GRANT SELECT ON public.orders
                TO cloudshop_worker
            """)

            cursor.execute("""
                GRANT UPDATE (status, updated_at) ON public.orders
                TO cloudshop_worker
            """)

    print("Database initialized successfully.", flush=True)


if __name__ == "__main__":
    main()