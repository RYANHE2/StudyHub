#!/bin/bash
# Create, start and stop StudyHub on AWS. Run it from AWS CloudShell, or from any
# machine with the AWS CLI and the Learner Lab session credentials.
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""

usage() {
  cat <<'USAGE'
scripts/aws.sh setup [email ...]  First time: network, bucket, database (10-15 minutes)
scripts/aws.sh start              Begin a session: database, load balancer, instances
scripts/aws.sh stop               End a session: delete all that, stop the database
scripts/aws.sh status             Show what exists now
scripts/aws.sh release            Upload the current code; new instances use it
USAGE
  exit 1
}

deploy() {  # deploy <name> [parameter overrides...]
  local name=$1; shift
  echo "Deploying studyhub-$name..."
  aws cloudformation deploy --stack-name "studyhub-$name" --template-file "infra/$name.yaml" \
    --no-fail-on-empty-changeset ${1:+--parameter-overrides "$@"}
}

output() {  # output <stack> <key>
  aws cloudformation describe-stacks --stack-name "studyhub-$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text
}

# Never replaces an existing value: that would lock the app out of its database.
create_secret() {
  if [ "$(aws ssm describe-parameters --parameter-filters "Key=Name,Values=$1" \
      --query 'length(Parameters)' --output text)" = 0 ]; then
    aws ssm put-parameter --name "$1" --type SecureString --value "$(openssl rand -hex 20)" >/dev/null
    echo "Created $1"
  fi
}

db_status() {
  aws rds describe-db-instances --db-instance-identifier studyhub \
    --query 'DBInstances[0].DBInstanceStatus' --output text 2>/dev/null || echo missing
}

release() {
  scripts/build_release.sh
  aws s3 cp dist/studyhub.tar.gz "s3://$(output security BucketName)/artifacts/studyhub.tar.gz"
}

setup() {
  [ $# -le 3 ] || { echo "Give at most 3 email addresses."; exit 1; }
  local overrides=() number=0
  for email in "$@"; do
    number=$((number + 1))
    overrides+=("AlertEmail$number=$email")
  done
  create_secret /studyhub/SECRET_KEY
  create_secret /studyhub/DB_PASSWORD
  create_secret /studyhub-admin/DB_PASSWORD
  deploy network
  deploy security ${overrides[@]+"${overrides[@]}"}
  aws rds modify-db-instance --db-instance-identifier studyhub --deletion-protection >/dev/null
  release
  echo "Done. The database is running and costs money until you run: scripts/aws.sh stop"
}

start() {
  if [ "$(db_status)" = missing ]; then
    echo "No database found. Run scripts/aws.sh setup first, and check that your lab session is active."
    exit 1
  fi
  while [ "$(db_status)" = stopping ]; do
    echo "The database is still stopping. Waiting..."
    sleep 20
  done
  if [ "$(db_status)" = stopped ]; then
    aws rds start-db-instance --db-instance-identifier studyhub >/dev/null
  fi
  echo "Waiting for the database..."
  aws rds wait db-instance-available --db-instance-identifier studyhub
  deploy compute
  # Undo the nightly shutdown if the stack was left up.
  aws autoscaling update-auto-scaling-group --auto-scaling-group-name studyhub --min-size 2 --desired-capacity 2
  echo "Waiting for healthy instances (about 5 minutes)..."
  local targets=0
  for _ in $(seq 60); do
    targets=$(aws elbv2 describe-target-health --target-group-arn "$(output compute TargetGroupArn)" \
      --query "length(TargetHealthDescriptions[?TargetHealth.State=='healthy'])" --output text)
    [ "$targets" -ge 2 ] && break
    sleep 10
  done
  if [ "$targets" -lt 2 ]; then
    echo "Only $targets healthy after 10 minutes. Look at the /studyhub/bootstrap log in CloudWatch."
    exit 1
  fi
  echo "StudyHub is running at $(output compute Url)"
}

stop() {
  echo "Deleting the load balancer and instances..."
  aws cloudformation delete-stack --stack-name studyhub-compute
  aws cloudformation wait stack-delete-complete --stack-name studyhub-compute
  if [ "$(db_status)" = available ]; then
    aws rds stop-db-instance --db-instance-identifier studyhub >/dev/null
    echo "Stopping the database. AWS starts it again after 7 days, so run stop again each week."
  else
    echo "The database is $(db_status), so it was not stopped. Check with: scripts/aws.sh status"
  fi
}

status() {
  aws cloudformation describe-stacks \
    --query "Stacks[?starts_with(StackName,'studyhub-')].[StackName,StackStatus]" --output text
  echo "database: $(db_status)"
  aws ec2 describe-instances --filters Name=tag:Name,Values=studyhub-app \
    Name=instance-state-name,Values=pending,running \
    --query 'Reservations[].Instances[].[InstanceId,Placement.AvailabilityZone,State.Name]' --output text
}

command=${1:-}; shift || true
case "$command" in
  setup|start|stop|status|release) "$command" "$@" ;;
  *) usage ;;
esac
