#!/bin/bash
# EC2 user data for Amazon Linux 2023. Set the two values below in the launch
# template (or substitute them from CloudFormation) before using it.
set -euo pipefail
BUCKET="REPLACE_WITH_BUCKET"
RELEASE="artifacts/studyhub.tar.gz"

mkdir -p /var/log/studyhub /opt/studyhub
exec > >(tee -a /var/log/studyhub/bootstrap.log) 2>&1

dnf install -y python3.12 python3.12-pip
id studyhub &>/dev/null || useradd --system --home-dir /opt/studyhub --shell /sbin/nologin studyhub

aws s3 cp "s3://$BUCKET/$RELEASE" /tmp/studyhub.tar.gz
tar -xzf /tmp/studyhub.tar.gz -C /opt/studyhub
curl -fsS --retry 3 -o /opt/studyhub/rds-ca.pem \
  https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
python3.12 -m venv /opt/studyhub/venv
/opt/studyhub/venv/bin/pip install --no-cache-dir -r /opt/studyhub/requirements.txt

IMDS_TOKEN=$(curl -fsS -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
INSTANCE_ID=$(curl -fsS -H "X-aws-ec2-metadata-token: $IMDS_TOKEN" \
  http://169.254.169.254/latest/meta-data/instance-id)

# No secrets here: the app reads them from Parameter Store when it starts.
cat > /etc/studyhub.env <<ENV
AWS_REGION=us-east-1
SSM_PREFIX=/studyhub
S3_BUCKET=$BUCKET
DB_SSL_CA=/opt/studyhub/rds-ca.pem
INSTANCE_ID=$INSTANCE_ID
FLASK_APP=wsgi
ENV

cat > /etc/systemd/system/studyhub.service <<'UNIT'
[Unit]
Description=StudyHub
After=network-online.target
Wants=network-online.target

[Service]
User=studyhub
WorkingDirectory=/opt/studyhub
EnvironmentFile=/etc/studyhub.env
ExecStart=/opt/studyhub/venv/bin/gunicorn wsgi:app
Restart=always
RestartSec=5
StandardOutput=append:/var/log/studyhub/app.log
StandardError=append:/var/log/studyhub/app.log

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now studyhub
