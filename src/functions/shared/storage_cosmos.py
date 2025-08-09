import os, gzip, json, io, time, hashlib
from datetime import datetime, timedelta, timezone
from azure.identity import ManagedIdentityCredential, DefaultAzureCredential
from azure.storage.blob import BlobServiceClient, ContentSettings
from azure.cosmos import CosmosClient, PartitionKey, exceptions

COSMOS_URI = os.getenv("COSMOS_URI")
COSMOS_DB = os.getenv("COSMOS_DB", "Billing")
HOT_CONTAINER = os.getenv("HOT_CONTAINER", "billing_hot")
INDEX_CONTAINER = os.getenv("INDEX_CONTAINER", "archive_index")
STORAGE_ACCOUNT = os.getenv("STORAGE_ACCOUNT")
ARCHIVE_CONTAINER = os.getenv("ARCHIVE_CONTAINER", "billing-archive")
OLDER_THAN_DAYS = int(os.getenv("OLDER_THAN_DAYS", "90"))

def _cred():
    # Use MSI in Azure; falls back to developer credentials locally
    return DefaultAzureCredential(exclude_shared_token_cache_credential=True)

def cosmos():
    c = CosmosClient(COSMOS_URI, credential=_cred())
    db = c.get_database_client(COSMOS_DB)
    return db.get_container_client(HOT_CONTAINER), db.get_container_client(INDEX_CONTAINER)

def blob_client():
    account_url = f"https://{STORAGE_ACCOUNT}.blob.core.windows.net"
    return BlobServiceClient(account_url=account_url, credential=_cred())

def sha256_bytes(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()

def gzip_bytes(payload: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as g:
        g.write(payload)
    return buf.getvalue()

def build_blob_path(doc):
    created = doc.get("createdAt") or doc.get("timestamp")
    if isinstance(created, str):
        dt = datetime.fromisoformat(created.replace("Z","+00:00"))
    else:
        dt = datetime.now(timezone.utc)
    cid = doc.get("customerId", "unknown")
    rid = doc["id"]
    return f"customerId={cid}/year={dt.year:04d}/month={dt.month:02d}/day={dt.day:02d}/{rid}.json.gz"

def should_archive(doc):
    created = doc.get("createdAt") or doc.get("timestamp")
    if not created:
        return False
    dt = datetime.fromisoformat(created.replace("Z","+00:00"))
    return (datetime.now(timezone.utc) - dt) > timedelta(days=OLDER_THAN_DAYS)