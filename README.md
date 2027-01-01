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
| `infra/` | CloudFormation templates |
| `scripts/` | Local run, AWS start and stop, instance setup |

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

`scripts/aws.sh` does the work. Run it from AWS CloudShell in `us-east-1`, or from any machine
with the AWS CLI and your current Learner Lab credentials.

| Template | Creates | Lifetime |
|---|---|---|
| `infra/network.yaml` | VPC, subnets, routes, S3 endpoint | Stays up, free |
| `infra/security.yaml` | Security groups, bucket, database, settings, alert emails, database alarms | Stays up, holds the data |
| `infra/compute.yaml` | Load balancer, instances, scaling, alarms, dashboard | One work session |

**First time**

1. `scripts/aws.sh setup you@example.com teammate@example.com` (up to 3 addresses). Each person
   must click the confirmation link AWS emails them.
2. `scripts/aws.sh start`. It prints the site address once two instances are healthy. Logging in
   does not work until the next step.
3. In the EC2 console, select one instance, then **Connect → Session Manager**, and run:

   ```bash
   sudo bash /opt/studyhub/scripts/init_db.sh
   sudo bash -c 'cd /opt/studyhub && set -a && . /etc/studyhub.env && venv/bin/flask create-admin you@example.com'
   ```

**Every session:** `scripts/aws.sh start`, and **always** `scripts/aws.sh stop` at the end. The
site address changes each time. AWS restarts a stopped database after 7 days, so run `stop` weekly.

**After changing the code:** `scripts/aws.sh release`, then `stop` and `start`, or replace the
instances one at a time with
`aws autoscaling start-instance-refresh --auto-scaling-group-name studyhub`.
Run `init_db.sh` again if you added a migration.

**If instances never become healthy:** read the `/studyhub/bootstrap` log group in CloudWatch, or
**Actions → Monitor and troubleshoot → Get system log** on the instance.

**When the project is over** (this destroys all data): run `stop`, empty and delete the
`studyhub-<account id>` bucket in the S3 console, turn off deletion protection on the database,
then delete the `studyhub-security` and `studyhub-network` stacks. Delete the final database
snapshot and the `/studyhub` parameters too.

Instances use the lab's `LabInstanceProfile`. In a normal account the role would need only
`s3:GetObject`, `s3:GetObjectVersion` and `s3:PutObject` on `uploads/*`, `s3:GetObject` on
`artifacts/*`, `s3:ListBucket` and `s3:ListBucketVersions` on the bucket, `ssm:GetParametersByPath`
on `/studyhub`, `kms:Decrypt` for the SecureString key, and the AWS managed policies for Session
Manager and the CloudWatch agent.

Logs are JSON lines in `/var/log/studyhub/app.log`; start-up output is in `bootstrap.log` beside it.

## Known limits

- Deleting a file moves it to the owner's bin. Nothing is erased from S3.
- There is no password reset and no limit on login attempts.
- Files are checked by extension, size and declared type, not scanned for malware.
