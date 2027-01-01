"""S3 access. File bytes travel between the browser and S3, never through the app."""
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

LINK_SECONDS = 300
NOT_FOUND = {"404", "NoSuchKey", "NoSuchVersion", "NotFound"}


class Storage:
    def __init__(self, bucket, region, endpoint_url=None):
        self.bucket = bucket
        self.region = region
        self.endpoint_url = endpoint_url
        self.client = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if endpoint_url else "virtual"},
                connect_timeout=3,
                read_timeout=10,
                retries={"max_attempts": 2},
            ),
        )

    def origins(self):
        """Origins the browser may upload to, for the Content-Security-Policy."""
        if self.endpoint_url:
            return [self.endpoint_url.rstrip("/")]
        return [
            f"https://{self.bucket}.s3.amazonaws.com",
            f"https://{self.bucket}.s3.{self.region}.amazonaws.com",
        ]

    def upload_form(self, key, mime_type, upload_id, max_bytes):
        """Pre-signed POST. S3 itself enforces the key, type and size limit."""
        fields = {"Content-Type": mime_type, "x-amz-meta-upload-id": upload_id}
        return self.client.generate_presigned_post(
            self.bucket,
            key,
            Fields=dict(fields),
            Conditions=[{k: v} for k, v in fields.items()]
            + [["content-length-range", 1, max_bytes]],
            ExpiresIn=LINK_SECONDS,
        )

    def find_upload(self, key, upload_id):
        """Return the object version created by this upload, or None.

        It is usually the latest version, but two people may upload to the same
        file at once, so older versions are checked as well.
        """
        latest = self._head(key)
        if latest is None or latest["Metadata"].get("upload-id") == upload_id:
            return latest
        listing = self.client.list_object_versions(Bucket=self.bucket, Prefix=key, MaxKeys=20)
        for item in listing.get("Versions", []):
            head = self._head(key, item["VersionId"])
            if head and head["Metadata"].get("upload-id") == upload_id:
                return head
        return None

    def _head(self, key, version_id=None):
        extra = {"VersionId": version_id} if version_id else {}
        try:
            return self.client.head_object(Bucket=self.bucket, Key=key, **extra)
        except ClientError as error:
            if error.response["Error"]["Code"] in NOT_FOUND:
                return None
            raise

    def copy_version(self, key, version_id, mime_type, upload_id):
        """Make an old version the newest one and return its details."""
        self.client.copy_object(
            Bucket=self.bucket,
            Key=key,
            CopySource={"Bucket": self.bucket, "Key": key, "VersionId": version_id},
            MetadataDirective="REPLACE",
            Metadata={"upload-id": upload_id},
            ContentType=mime_type,
        )
        return self.find_upload(key, upload_id)

    def download_url(self, key, version_id, filename):
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "VersionId": version_id,
                "ResponseContentDisposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
            },
            ExpiresIn=LINK_SECONDS,
        )

    def check(self):
        self.client.head_bucket(Bucket=self.bucket)
