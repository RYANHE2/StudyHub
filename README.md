# StudyHub

Study groups share lecture notes, documents and images. CSC3074 Cloud Computing final project.

Flask and Gunicorn on EC2, files in S3, everything else in RDS MySQL. The browser sends files
straight to S3 through 5-minute pre-signed links, so the servers never handle file contents and
hold no state.

## Run it locally

Needs Python 3.12. No AWS account: a fake S3 runs on your machine.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
scripts/dev.sh
```

Open http://127.0.0.1:8000 and log in as `admin@example.com` / `admin-password`. Data is cleared
on each start.

Run the tests with `.venv/bin/pytest`. To run them on MySQL instead of SQLite, point
`TEST_DATABASE_URL` at an **empty** database (its tables are dropped afterwards), for example
`mysql+pymysql://user:password@127.0.0.1/studyhub_test`.

## Layout

| Path | Contents |
|---|---|
| `app/files.py` | Search, uploads, versions, sharing, bin |
| `app/permissions.py` | The one place that decides who can see or change a file |
| `app/storage.py` | All S3 calls |
| `app/auth.py`, `groups.py`, `admin.py` | Accounts, study groups, user management and audit log |
| `app/health.py` | `/health` for the load balancer, `/health/deep` for database and S3 checks |
| `migrations/` | Alembic database migrations |
| `scripts/` | Local run, release bundle, EC2 user data |

## Settings

Each is an environment variable or a Parameter Store value under `SSM_PREFIX`. Environment
variables win.

| Name | Meaning |
|---|---|
| `SECRET_KEY` | Signs sessions. Must be the same on every instance. Required |
| `DB_HOST`, `DB_USER`, `DB_PASSWORD` | Database. Required unless `DATABASE_URL` is set |
| `DB_NAME`, `DB_PORT` | Default `studyhub` and `3306` |
| `DB_SSL_CA` | Path to the RDS certificate bundle; turns on verified TLS |
| `S3_BUCKET` | Required |
| `COOKIE_SECURE` | Default `true`. **Must be `false` if users open the site over plain HTTP**, because browsers drop secure cookies there and nobody can log in |
| `PROXY_HOPS` | Proxies in front of the app, so logs show real addresses: `1` for the load balancer, `2` with CloudFront too |
| `SSM_PREFIX` | For example `/studyhub`. Environment variable only |

## Deploy to AWS

1. **Bucket:** private, versioning on, and this CORS rule so browsers can upload. The load
   balancer address changes each session, hence `*`; the signed link is what controls access.

   ```json
   [{"AllowedOrigins": ["*"], "AllowedMethods": ["POST"], "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000}]
   ```

   Do not add a lifecycle rule that expires old versions under `uploads/`: the app's version
   history points at them.
2. **Database users:** one for migrations that owns the schema, and one for the app.

   ```sql
   CREATE DATABASE studyhub CHARACTER SET utf8mb4;
   CREATE USER 'studyhub_app'@'%' IDENTIFIED BY '...' REQUIRE SSL;
   GRANT SELECT, INSERT, UPDATE, DELETE ON studyhub.* TO 'studyhub_app'@'%';
   ```
3. **Parameters:** store `SECRET_KEY`, `DB_HOST`, `DB_USER`, `DB_PASSWORD`, `COOKIE_SECURE` and
   `PROXY_HOPS` under `/studyhub/`, secrets as SecureString.
4. **Release:** `scripts/build_release.sh`, then upload `dist/studyhub.tar.gz` to `artifacts/`.
5. **Instances:** use `scripts/userdata.sh` as launch template user data, with the bucket name
   filled in. The load balancer targets port 8000 and checks `/health`.
6. **First time only**, in a Session Manager shell on an instance:

   ```bash
   sudo -i
   cd /opt/studyhub && set -a && . /etc/studyhub.env
   read -rsp 'Schema owner password: ' DB_PASSWORD; export DB_PASSWORD
   DB_USER=admin venv/bin/flask db upgrade
   unset DB_PASSWORD
   venv/bin/flask create-admin you@example.com
   ```

The instance role needs `s3:GetObject`, `s3:GetObjectVersion` and `s3:PutObject` on `uploads/*`,
`s3:GetObject` on `artifacts/*`, `s3:ListBucket` and `s3:ListBucketVersions` on the bucket, and
`ssm:GetParametersByPath` on `/studyhub`, plus `kms:Decrypt` for the SecureString key.

Logs are JSON lines in `/var/log/studyhub/app.log`; start-up output is in `bootstrap.log` beside it.

## Known limits

- Deleting a file moves it to the owner's bin. Nothing is erased from S3.
- There is no password reset and no limit on login attempts.
- Files are checked by extension, size and declared type, not scanned for malware.
