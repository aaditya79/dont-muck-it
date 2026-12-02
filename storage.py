"""Where sessions are kept: a Cloud Storage bucket when deployed, a local folder otherwise.

Set SESSIONS_BUCKET (for example dont-muck-it-sessions) to use Cloud Storage.
Without it, files go under SESSIONS_DIR (default .sessions/), so the app and
the tests run with no cloud access. Both stores hold small JSON documents by key.
"""

import json
import os
from pathlib import Path


class LocalStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def put(self, key: str, doc: dict) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc))
        tmp.replace(path)  # never leave a half-written file behind

    def get(self, key: str) -> dict | None:
        path = self.root / key
        return json.loads(path.read_text()) if path.is_file() else None

    def keys(self, prefix: str) -> list[str]:
        folder = self.root / prefix
        return sorted(f"{prefix}{p.name}" for p in folder.glob("*.json")) if folder.is_dir() else []


class CloudStore:
    def __init__(self, bucket: str):
        from google.cloud import storage  # imported here so local runs don't need credentials
        self.bucket = storage.Client().bucket(bucket)

    def put(self, key: str, doc: dict) -> None:
        self.bucket.blob(key).upload_from_string(json.dumps(doc), content_type="application/json")

    def get(self, key: str) -> dict | None:
        blob = self.bucket.blob(key)
        return json.loads(blob.download_as_bytes()) if blob.exists() else None

    def keys(self, prefix: str) -> list[str]:
        # delimiter="/": only the objects directly under the prefix, like a folder listing
        return sorted(b.name for b in self.bucket.list_blobs(prefix=prefix, delimiter="/") if b.name.endswith(".json"))


def open_store():
    bucket = os.environ.get("SESSIONS_BUCKET")
    return CloudStore(bucket) if bucket else LocalStore(os.environ.get("SESSIONS_DIR", ".sessions"))
