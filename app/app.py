import json
import os
import socket
from functools import wraps
from uuid import UUID, uuid4

import boto3
import jwt
import psycopg
from flask import Flask, g, jsonify, request
from psycopg.rows import dict_row


app = Flask(__name__)

secrets_manager = boto3.client(
    "secretsmanager",
    region_name=os.environ["AWS_REGION"]
)

issuer = os.environ["COGNITO_ISSUER"]
client_id = os.environ["COGNITO_CLIENT_ID"]

jwks_client = jwt.PyJWKClient(
    f"{issuer}/.well-known/jwks.json",
    timeout=5
)


def database_connection():
    response = secrets_manager.get_secret_value(
        SecretId=os.environ["APP_SECRET_ARN"]
    )
    credentials = json.loads(response["SecretString"])

    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=credentials["username"],
        password=credentials["password"],
        sslmode="require",
        connect_timeout=5,
        row_factory=dict_row,
        options="-c statement_timeout=5000"
    )


def require_authentication(function):
    @wraps(function)
    def protected(*args, **kwargs):
        parts = request.headers.get("Authorization", "").split()

        if len(parts) != 2 or parts[0].lower() != "bearer":
            return jsonify({"error": "Access token required"}), 401

        try:
            signing_key = jwks_client.get_signing_key_from_jwt(parts[1])

            claims = jwt.decode(
                parts[1],
                signing_key.key,
                algorithms=["RS256"],
                issuer=issuer,
                options={
                    "verify_aud": False,
                    "require": [
                        "exp", "iss", "sub", "token_use", "client_id"
                    ]
                }
            )

            if (
                claims["token_use"] != "access"
                or claims["client_id"] != client_id
            ):
                return jsonify({"error": "Invalid access token"}), 401

        except jwt.PyJWKClientConnectionError:
            return jsonify({
                "error": "Authentication service unavailable"
            }), 503

        except jwt.PyJWTError:
            return jsonify({"error": "Invalid or expired token"}), 401

        g.claims = claims
        return function(*args, **kwargs)

    return protected


def serialize_order(row):
    return {
        "order_id": str(row["order_id"]),
        "request_id": str(row["request_id"]),
        "product_id": row["product_id"],
        "quantity": row["quantity"],
        "unit_price": str(row["unit_price"]),
        "total": str(row["unit_price"] * row["quantity"]),
        "status": row["status"],
        "created_at": row["created_at"].isoformat()
    }


@app.get("/")
def home():
    return jsonify({
        "message": "Welcome to CloudShop!",
        "environment": os.getenv("APP_ENV", "dev"),
        "container": socket.gethostname()
    })


@app.get("/health")
def health():
    return jsonify({"status": "healthy"}), 200


@app.get("/ready")
def ready():
    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()

        return jsonify({
            "status": "ready",
            "database": "connected"
        }), 200

    except Exception:
        app.logger.error("Database readiness check failed")
        return jsonify({
            "status": "not ready",
            "database": "unavailable"
        }), 503


@app.get("/api/products")
@app.get("/products")
def products():
    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT product_id, name, price
                    FROM public.products
                    ORDER BY product_id
                """)
                rows = cursor.fetchall()

        return jsonify({
            "products": [
                {
                    "id": row["product_id"],
                    "name": row["name"],
                    "price": str(row["price"])
                }
                for row in rows
            ]
        }), 200

    except Exception:
        app.logger.error("Failed to retrieve products")
        return jsonify({"error": "Products unavailable"}), 503


@app.get("/api/me")
@require_authentication
def me():
    return jsonify({
        "user_id": g.claims["sub"],
        "username": g.claims.get("username")
    }), 200


@app.post("/api/orders")
@require_authentication
def create_order():
    body = request.get_json(silent=True)

    if not isinstance(body, dict):
        return jsonify({"error": "A JSON object is required"}), 400

    product_id = body.get("product_id")
    quantity = body.get("quantity")

    if (
        not isinstance(product_id, str)
        or not product_id.strip()
        or len(product_id) > 20
    ):
        return jsonify({"error": "Invalid product_id"}), 400

    # Reject booleans as well as non-integer quantities.
    if type(quantity) is not int or not 1 <= quantity <= 100:
        return jsonify({
            "error": "quantity must be an integer from 1 to 100"
        }), 400

    try:
        request_id = UUID(str(body.get("request_id", "")))
    except ValueError:
        return jsonify({"error": "request_id must be a UUID"}), 400

    product_id = product_id.strip()
    user_id = g.claims["sub"]

    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT price
                    FROM public.products
                    WHERE product_id = %s
                """, (product_id,))

                product = cursor.fetchone()

                if product is None:
                    return jsonify({"error": "Product not found"}), 404

                cursor.execute("""
                    INSERT INTO public.orders (
                        order_id, user_id, request_id,
                        product_id, quantity, unit_price
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, request_id) DO NOTHING
                    RETURNING *
                """, (
                    uuid4(),
                    user_id,
                    request_id,
                    product_id,
                    quantity,
                    product["price"]
                ))

                order = cursor.fetchone()
                created = order is not None

                if created:
                    cursor.execute("""
                        INSERT INTO public.order_outbox (
                            event_id, order_id
                        )
                        VALUES (%s, %s)
                    """, (uuid4(), order["order_id"]))

                else:
                    cursor.execute("""
                        SELECT *
                        FROM public.orders
                        WHERE user_id = %s AND request_id = %s
                    """, (user_id, request_id))

                    order = cursor.fetchone()

                    if (
                        order["product_id"] != product_id
                        or order["quantity"] != quantity
                    ):
                        return jsonify({
                            "error": (
                                "request_id was already used "
                                "for a different order"
                            )
                        }), 409

        # The transaction has committed before success is returned.
        return jsonify({
            "order": serialize_order(order),
            "created": created
        }), 201 if created else 200

    except Exception:
        app.logger.exception("Failed to create order")
        return jsonify({
            "error": "Unable to create order. Retry with the same request_id."
        }), 503


@app.get("/api/orders")
@require_authentication
def list_orders():
    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT *
                    FROM public.orders
                    WHERE user_id = %s
                    ORDER BY created_at DESC, order_id DESC
                    LIMIT 100
                """, (g.claims["sub"],))

                rows = cursor.fetchall()

        return jsonify({
            "orders": [serialize_order(row) for row in rows]
        }), 200

    except Exception:
        app.logger.exception("Failed to retrieve orders")
        return jsonify({"error": "Orders unavailable"}), 503