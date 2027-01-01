#!/bin/bash
# Sets up one Amazon Linux 2023 instance. The launch template in
# infra/compute.yaml unpacks the release into /opt/studyhub and then runs:
#   bash /opt/studyhub/scripts/userdata.sh <bucket>
set -euo pipefail
BUCKET="${1:?Usage: userdata.sh <bucket>}"

mkdir -p /var/log/studyhub
exec > >(tee -a /var/log/studyhub/bootstrap.log) 2>&1

dnf install -y python3.12 python3.12-pip
id studyhub &>/dev/null || useradd --system --home-dir /opt/studyhub --shell /sbin/nologin studyhub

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

# Logs, memory and disk. The site works without it, so a failure is not fatal.
cat > /tmp/cloudwatch.json <<'AGENT'
{
  "agent": {"metrics_collection_interval": 60, "omit_hostname": true},
  "metrics": {
    "namespace": "StudyHub",
    "append_dimensions": {"AutoScalingGroupName": "${aws:AutoScalingGroupName}"},
    "metrics_collected": {
      "mem": {"measurement": ["mem_used_percent"]},
      "disk": {"measurement": ["used_percent"], "resources": ["/"], "drop_device": true}
    }
  },
  "logs": {"logs_collected": {"files": {"collect_list": [
    {"file_path": "/var/log/studyhub/app.log", "log_group_name": "/studyhub/app", "log_stream_name": "{instance_id}"},
    {"file_path": "/var/log/studyhub/bootstrap.log", "log_group_name": "/studyhub/bootstrap", "log_stream_name": "{instance_id}"}
  ]}}}
}
AGENT
if dnf install -y amazon-cloudwatch-agent; then
  /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl \
    -a fetch-config -m ec2 -s -c file:/tmp/cloudwatch.json || echo "CloudWatch agent did not start"
fi
