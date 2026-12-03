"""File storage on AWS S3 (docs/09: keys start with org/{org_id}/project/{project_id}/).

When S3_BUCKET is not set, `get_storage()` returns None and callers skip storing
files (keys stay null), so local development and CI need no AWS account.

Files are only handed out through short-lived signed URLs, after the API has
checked that the user may see them. Stored web pages are served as downloads
(attachment, text/plain) so a crawled page can never run in a browser from our
bucket.
"""

import asyncio
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

from core.settings import Settings, get_settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

SIGNED_URL_SECONDS = 300


class Storage(Protocol):
    async def put(
        self, key: str, data: bytes, content_type: str, content_encoding: str | None = None
    ) -> None: ...

    async def signed_url(self, key: str, filename: str, content_type: str) -> str: ...


def audit_prefix(org_id: object, project_id: object, audit_id: object) -> str:
    return f"org/{org_id}/project/{project_id}/audits/{audit_id}"


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        import boto3  # imported here so code paths without S3 never load it

        assert settings.s3_bucket
        self.bucket = settings.s3_bucket
        secret = settings.aws_secret_access_key
        self.client: S3Client = boto3.client(
            "s3",
            region_name=settings.aws_region,
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
        )

    async def put(
        self, key: str, data: bytes, content_type: str, content_encoding: str | None = None
    ) -> None:
        extra = {"ContentEncoding": content_encoding} if content_encoding else {}
        await asyncio.to_thread(
            self.client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="AES256",
            **extra,  # type: ignore[arg-type]
        )

    async def signed_url(self, key: str, filename: str, content_type: str) -> str:
        safe_name = "".join(c for c in filename if c.isalnum() or c in "._-") or "file"
        return await asyncio.to_thread(
            self.client.generate_presigned_url,
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": f'attachment; filename="{safe_name}"',
                "ResponseContentType": content_type,
            },
            ExpiresIn=SIGNED_URL_SECONDS,
        )


@dataclass
class MemoryStorage:
    """For tests: keeps files in a dict."""

    files: dict[str, tuple[bytes, str, str | None]] = field(default_factory=dict)

    async def put(
        self, key: str, data: bytes, content_type: str, content_encoding: str | None = None
    ) -> None:
        self.files[key] = (data, content_type, content_encoding)

    async def signed_url(self, key: str, filename: str, content_type: str) -> str:
        return f"https://storage.test/{key}?download={filename}&expires={SIGNED_URL_SECONDS}"


@lru_cache
def get_storage() -> Storage | None:
    settings = get_settings()
    return S3Storage(settings) if settings.s3_bucket else None
