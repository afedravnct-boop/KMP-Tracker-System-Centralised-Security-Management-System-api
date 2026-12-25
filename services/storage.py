# services/storage.py
import os
import boto3
from botocore.config import Config
from dotenv import load_dotenv

load_dotenv()

AWS_REGION = (os.getenv("AWS_REGION") or "eu-central-1").strip()
BUCKET_NAME = (os.getenv("S3_BUCKET_NAME") or os.getenv("AWS_BUCKET_NAME") or "").strip()
S3_ENDPOINT_URL = (os.getenv("S3_ENDPOINT_URL") or "").strip() or None
S3_PUBLIC_BASE_URL = (os.getenv("S3_PUBLIC_BASE_URL") or "").strip().rstrip("/")


def get_s3_client():
    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT_URL,
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
        region_name=AWS_REGION,
        config=Config(s3={"addressing_style": "path"}) if S3_ENDPOINT_URL else None,
    )


s3_client = get_s3_client()


def build_s3_url(s3_key: str, bucket: str = None) -> str:
    target_bucket = bucket or BUCKET_NAME
    clean_key = s3_key.lstrip("/")
    if S3_PUBLIC_BASE_URL:
        return f"{S3_PUBLIC_BASE_URL}/{target_bucket}/{clean_key}"
    if S3_ENDPOINT_URL:
        return f"{S3_ENDPOINT_URL.rstrip('/')}/{target_bucket}/{clean_key}"
    return f"https://{target_bucket}.s3.{AWS_REGION}.amazonaws.com/{clean_key}"

import urllib.parse

def extract_s3_key(file_url: str, bucket: str = None) -> str:
    target_bucket = bucket or BUCKET_NAME
    path = urllib.parse.unquote(urllib.parse.urlparse(str(file_url)).path.lstrip("/"))
    if target_bucket and path.startswith(f"{target_bucket}/"):
        return path[len(target_bucket) + 1:]
    return path

