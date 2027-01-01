#!/bin/bash
# Run StudyHub locally with SQLite and a fake S3. Needs no AWS account.
# The fake S3 is in memory, so uploaded files vanish when it stops; the
# database is deleted at the start of each run to match.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH"
mkdir -p instance
rm -f instance/dev.db
export AWS_ACCESS_KEY_ID=dev AWS_SECRET_ACCESS_KEY=dev AWS_REGION=us-east-1
export S3_ENDPOINT_URL=http://127.0.0.1:5555 S3_BUCKET=studyhub-dev
export DATABASE_URL="sqlite:///$PWD/instance/dev.db" SECRET_KEY=dev-only COOKIE_SECURE=false FLASK_APP=wsgi

moto_server -H 127.0.0.1 -p 5555 >instance/moto.log 2>&1 &
trap 'kill %1' EXIT
python - <<'PY'
import os, time, boto3
from botocore.exceptions import EndpointConnectionError
s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT_URL"], region_name="us-east-1")
for attempt in range(40):
    try:
        s3.create_bucket(Bucket=os.environ["S3_BUCKET"])
        break
    except EndpointConnectionError:
        time.sleep(0.25)
s3.put_bucket_versioning(Bucket=os.environ["S3_BUCKET"], VersioningConfiguration={"Status": "Enabled"})
PY
flask db upgrade
flask create-admin admin@example.com --password admin-password
echo "Open http://127.0.0.1:8000 and log in as admin@example.com / admin-password"
gunicorn wsgi:app --bind 127.0.0.1:8000
