"""Copy private demo bucket and verify every object. Run on Docker host with boto3."""
import hashlib
import json
import subprocess
import tempfile

import boto3
from botocore.config import Config


def client(container, port, env):
    data = json.loads(subprocess.check_output(["docker", "inspect", container]))[0]
    network, = data["NetworkSettings"]["Networks"].values()
    return boto3.client(
        "s3", endpoint_url=f"http://{network['IPAddress']}:{port}",
        aws_access_key_id=env["S3_ACCESS_KEY"], aws_secret_access_key=env["S3_SECRET_KEY"],
        region_name=env["S3_REGION"], config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def inventory(client, bucket):
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket)
    return {item["Key"]: item["Size"] for page in pages for item in page.get("Contents", [])}


def digest(obj, stream=None):
    checksum = hashlib.sha256()
    for part in obj["Body"].iter_chunks(1024 * 1024):
        checksum.update(part)
        if stream is not None:
            stream.write(part)
    return checksum.digest()


if __name__ == "__main__":
    with open("/home/secrets/env/files-service.env") as file:
        env = dict(line.strip().split("=", 1) for line in file if line.startswith("S3_"))
    source = client("iris-hack-storage-s3-local-1", 8333, env)
    target = client("files-service-iris-minio-1", 9000, env)
    bucket = env["S3_BUCKET"]
    items = inventory(source, bucket)
    existing = inventory(target, bucket)
    print("Source objects and bytes:", len(items), sum(items.values()), flush=True)
    for key in items:
        params = dict(Bucket=bucket, Key=key)
        obj = source.get_object(**params)
        with tempfile.TemporaryFile() as buf:
            expected = digest(obj, buf)
            if key not in existing:
                buf.seek(0)
                meta = {k: obj[k] for k in ("ContentType", "ContentDisposition", "Metadata", "ContentEncoding", "CacheControl") if k in obj}
                target.upload_fileobj(buf, bucket, key, ExtraArgs=meta)
        if digest(target.get_object(**params)) != expected:
            raise RuntimeError("SHA-256 mismatch")
    if items != inventory(target, bucket) or items != inventory(source, bucket):
        raise RuntimeError("Bucket inventories differ")
    print("Verified all keys, sizes and SHA-256")
