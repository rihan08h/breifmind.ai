"""S3-compatible artifact storage (AWS S3, Cloudflare R2, MinIO) with local FS fallback."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

DEFAULT_LOCAL_ARTIFACT_DIR = Path(__file__).resolve().parents[2] / 'backend' / 'artifacts'


class ArtifactStore:
    def __init__(self, local_dir: Optional[Path] = None):
        self.bucket = (os.getenv('S3_BUCKET') or '').strip()
        self.endpoint_url = (os.getenv('S3_ENDPOINT_URL') or '').strip() or None
        self.region = (os.getenv('S3_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'us-east-1').strip()
        self.local_dir = (local_dir or DEFAULT_LOCAL_ARTIFACT_DIR).resolve()
        self.local_dir.mkdir(parents=True, exist_ok=True)

    @property
    def backend_type(self) -> str:
        return 's3' if self.bucket else 'local'

    def _s3_client(self):
        import boto3  # type: ignore[import-not-found]

        return boto3.client(
            's3',
            endpoint_url=self.endpoint_url,
            region_name=self.region,
        )

    def put_bytes(self, key: str, data: bytes, *, content_type: str = 'application/zip') -> dict[str, Any]:
        clean_key = key.lstrip('/').replace('..', '')
        if self.bucket:
            client = self._s3_client()
            client.put_object(
                Bucket=self.bucket,
                Key=clean_key,
                Body=data,
                ContentType=content_type,
            )
            return {
                'backend': 's3',
                'bucket': self.bucket,
                'key': clean_key,
                'bytes': len(data),
            }

        target = (self.local_dir / clean_key).resolve()
        target.relative_to(self.local_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {
            'backend': 'local',
            'path': str(target),
            'key': clean_key,
            'bytes': len(data),
        }

    def get_bytes(self, key: str) -> bytes:
        clean_key = key.lstrip('/').replace('..', '')
        if self.bucket:
            client = self._s3_client()
            resp = client.get_object(Bucket=self.bucket, Key=clean_key)
            return resp['Body'].read()

        target = (self.local_dir / clean_key).resolve()
        target.relative_to(self.local_dir)
        return target.read_bytes()
