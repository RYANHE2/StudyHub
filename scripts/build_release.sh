#!/bin/bash
# Build dist/studyhub.tar.gz, the bundle that each instance downloads.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
tar --exclude='__pycache__' -czf dist/studyhub.tar.gz app migrations wsgi.py gunicorn.conf.py requirements.txt \
  scripts/userdata.sh scripts/init_db.sh
echo "Built dist/studyhub.tar.gz"
