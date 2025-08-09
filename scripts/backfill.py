#!/usr/bin/env python3
import os, sys, json, gzip, io, time, argparse
from datetime import datetime, timedelta, timezone
from azure.identity import DefaultAzureCredential
from azure.cosmos import CosmosClient
from azure.storage.blob import BlobServiceClient

def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", required=True)
    ap.add_argument("--key", help="If not using MSI/Entra, provide key")
    ap.add_argument("--db", default="Billing")
    ap.add_argument("--hot-container", default="billing_hot")
    ap.add_argument("--index-container", default="archive_index")
    ap.add_argument("--storage-account", required=True)
    ap.add_argument("--container", default="billing-archive")
    ap.add_argument("--older-than-days", type=int, default=90)
    ap.add_argument("--max", type=int, default=1000, help="Max docs this run")
    return ap.parse_args()

def gzip_bytes(b: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as g:
        g.write(b)
    return buf.getvalue()

def main():
    args = parse_args()
    cred = DefaultAzureCredential(exclude_shared_token_cache_credential=True)

    cosmos = CosmosClient(args.endpoint, credential=cred if not args.key else args.key)
    db = cosmos.get_database_client(args.db)
    hot = db.get_container_client(args.hot_container)
    idx = db.get_container_client(args.index_container)

    bsc = BlobServiceClient(account_url=f"https://{args.storage_account}.blob.core.windows.net", credential=cred)
    cont = bsc.get_container_client(args.container)

    cut = (datetime.now(timezone.utc) - timedelta(days=args.older_than_days)).isoformat()
    query = "SELECT * FROM c WHERE IS_DEFINED(c.createdAt) AND c.createdAt < @cut AND (c.archived != true OR NOT IS_DEFINED(c.archived))"
    params = [ { "name":"@cut", "value": cut } ]

    count = 0
    for doc in hot.query_items(query=query, parameters=params, enable_cross_partition_query=True, max_item_count=200):
        rid = doc["id"]
        pk = doc.get("customerId","unknown")
        created = doc.get("createdAt")

        path = f"customerId={pk}/year={created[:4]}/month={created[5:7]}/day={created[8:10]}/{rid}.json.gz"
        payload = json.dumps(doc).encode("utf-8")
        gz = gzip_bytes(payload)

        blob = cont.get_blob_client(path)
        if not blob.exists():
            blob.upload_blob(gz, overwrite=False)

        idx_doc = {
            "id": rid,
            "pk": pk,
            "createdAt": created,
            "sizeBytes": len(payload),
            "blobPath": path
        }
        idx.upsert_item(idx_doc)

        doc["archived"] = True
        hot.upsert_item(doc)
        hot.delete_item(rid, partition_key=pk)

        count += 1
        if count >= args.max:
            break
        time.sleep(0.05)  # polite throttle

    print(f"Archived {count} documents this run.")

if __name__ == "__main__":
    main()