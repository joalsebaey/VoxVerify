"""Project-scoped S3 bundle intake. The operator maps project IDs to bucket prefixes."""
import json
import os
import tempfile
from pathlib import PurePosixPath
from . import datasets, media


def location(project):
    rules = json.loads(os.environ.get("VX_S3_IMPORTS", "{}"))
    config = rules.get(project)
    if not isinstance(config, dict) or not config.get("bucket") or not isinstance(config.get("prefix"), str):
        return None
    return config


def from_s3(project, actor, name, task, key, version_id=None):
    cfg = location(project)
    if not cfg:
        raise ValueError("S3 import is not configured for this project")
    if not datasets.valid_path(key) or not key.lower().endswith((".zip", ".csv", ".jsonl")) or not key.strip() or key.endswith("/"):
        raise ValueError("Invalid bundle key")
    prefix = cfg["prefix"].strip("/")
    full = "/".join(x for x in (prefix, key) if x)
    args = {"Bucket": cfg["bucket"], "Key": full}
    if version_id:
        args["VersionId"] = version_id
    result = media._s3().get_object(**args)
    body = result["Body"]
    try:
        if result.get("ContentLength", 0) > datasets.LIMIT:
            raise ValueError("S3 object is too large")
        with tempfile.SpooledTemporaryFile(max_size=4*1024*1024) as f:
            while True:
                chunk = body.read(1024*1024)
                if not chunk:
                    break
                if f.tell()+len(chunk) > datasets.LIMIT:
                    raise ValueError("S3 object exceeds the limit")
                f.write(chunk)
            return datasets.ingest(project, actor, name, task, PurePosixPath(key).name, f)
    finally:
        body.close()
