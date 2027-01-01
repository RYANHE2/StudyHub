#!/bin/bash
# Run as root on one instance: creates the tables and the app's restricted
# database user. Safe to repeat, and needed again when a release adds a migration.
set -euo pipefail
cd /opt/studyhub
set -a; . /etc/studyhub.env; set +a

DB_USER=admin
DB_PASSWORD=$(aws ssm get-parameter --region "$AWS_REGION" --name /studyhub-admin/DB_PASSWORD \
  --with-decryption --query Parameter.Value --output text)
export DB_USER DB_PASSWORD

venv/bin/flask db upgrade
venv/bin/python - <<'PY'
import os

import boto3

from wsgi import app
from app.models import db

ssm = boto3.client("ssm", region_name=os.environ["AWS_REGION"])
user, password = (
    ssm.get_parameter(Name=f"/studyhub/{name}", WithDecryption=True)["Parameter"]["Value"]
    for name in ("DB_USER", "DB_PASSWORD"))
with app.app_context(), db.engine.begin() as connection:
    who = {"user": user, "password": password}
    connection.execute(db.text("CREATE USER IF NOT EXISTS :user@'%' IDENTIFIED BY :password REQUIRE SSL"), who)
    connection.execute(db.text("ALTER USER :user@'%' IDENTIFIED BY :password REQUIRE SSL"), who)
    connection.execute(db.text("GRANT SELECT, INSERT, UPDATE, DELETE ON studyhub.* TO :user@'%'"), {"user": user})
print("Database is ready.")
PY
