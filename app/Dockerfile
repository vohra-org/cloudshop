FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir flask gunicorn boto3 "psycopg[binary]>=3.2,<4" "PyJWT[crypto]>=2.10,<3"

COPY app.py init_db.py background_db.py dispatcher.py worker.py ./

EXPOSE 8080

CMD ["gunicorn", "-b", "0.0.0.0:8080", "app:app"]