"""Configuration.

Each setting comes from an environment variable or, when SSM_PREFIX is set,
from Parameter Store (for example /studyhub/DB_PASSWORD). Environment variables
win, which lets migrations run with a different database user.
"""
import os

import boto3
from sqlalchemy.engine import URL

REGION_DEFAULT = "us-east-1"


def _load_parameters(prefix, region):
    client = boto3.client("ssm", region_name=region)
    pages = client.get_paginator("get_parameters_by_path").paginate(
        Path=prefix, WithDecryption=True
    )
    return {p["Name"].rsplit("/", 1)[-1]: p["Value"] for page in pages for p in page["Parameters"]}


def _as_bool(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def load_config():
    region = os.environ.get("AWS_REGION", REGION_DEFAULT)
    prefix = os.environ.get("SSM_PREFIX")
    values = _load_parameters(prefix, region) if prefix else {}
    values.update(os.environ)

    missing = [name for name in ("SECRET_KEY", "S3_BUCKET") if not values.get(name)]
    if not values.get("DATABASE_URL"):
        missing += [n for n in ("DB_HOST", "DB_USER", "DB_PASSWORD") if not values.get(n)]
    if missing:
        raise RuntimeError("Missing configuration: " + ", ".join(missing))

    database_url = values.get("DATABASE_URL") or URL.create(
        "mysql+pymysql",
        username=values["DB_USER"],
        password=values["DB_PASSWORD"],
        host=values["DB_HOST"],
        port=int(values.get("DB_PORT", 3306)),
        database=values.get("DB_NAME", "studyhub"),
        query={"charset": "utf8mb4"},
    )
    engine_options = {"pool_pre_ping": True}
    if not str(database_url).startswith("sqlite"):
        # 3 workers x 4 instances x (2 + 2) = at most 48 connections, which stays
        # under the 50-connection alarm.
        engine_options.update(pool_size=2, max_overflow=2, pool_recycle=1800)
    if values.get("DB_SSL_CA"):
        engine_options["connect_args"] = {
            "ssl": {"ca": values["DB_SSL_CA"], "check_hostname": True}
        }

    return {
        "SECRET_KEY": values["SECRET_KEY"],
        "SQLALCHEMY_DATABASE_URI": database_url,
        "SQLALCHEMY_ENGINE_OPTIONS": engine_options,
        "AWS_REGION": region,
        "S3_BUCKET": values["S3_BUCKET"],
        "S3_ENDPOINT_URL": values.get("S3_ENDPOINT_URL"),
        # Browsers drop Secure cookies on plain HTTP, so logins fail unless this
        # is false when the site is served straight from an HTTP load balancer.
        "SESSION_COOKIE_SECURE": _as_bool(values.get("COOKIE_SECURE", "true")),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": 8 * 3600,
        "WTF_CSRF_TIME_LIMIT": None,
        "WTF_CSRF_SSL_STRICT": False,
        "MAX_CONTENT_LENGTH": 1024 * 1024,  # file bytes go to S3, never through here
        "PROXY_HOPS": int(values.get("PROXY_HOPS", 0)),
        "INSTANCE_ID": values.get("INSTANCE_ID", "local"),
    }
