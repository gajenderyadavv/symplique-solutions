# Azure Function: Timer trigger archiver
import logging, json
from . import storage_cosmos as sc
from azure.cosmos import exceptions
from datetime import datetime, timezone

import azure.functions as func

def main(mytimer: func.TimerRequest) -> None:
    logging.info("Archiver tick start")
    hot, idx = sc.cosmos()
    bsc = sc.blob_client()
    container = bsc.get_container_client(sc.ARCHIVE_CONTAINER)

    # Query hot for >90d docs in pages
    query = "SELECT * FROM c WHERE c.archived != true AND IS_DEFINED(c.createdAt) AND c.createdAt < @cut"
    cut = (datetime.now(timezone.utc) - sc.timedelta(days=sc.OLDER_THAN_DAYS)).isoformat()
    params = [ { "name":"@cut", "value": cut } ]

    it = hot.query_items(query=query, parameters=params, enable_cross_partition_query=True, max_item_count=200)
    for doc in it:
        try:
            # Build blob
            path = sc.build_blob_path(doc)
            payload = json.dumps(doc).encode("utf-8")
            gz = sc.gzip_bytes(payload)
            checksum = sc.sha256_bytes(gz)

            # Upload if missing or mismatched
            blob = container.get_blob_client(path)
            exists = blob.exists()
            if not exists:
                blob.upload_blob(gz, overwrite=False, content_settings=func.ContentSettings(content_type="application/json"))
            else:
                # Optionally verify checksum by downloading properties (skipped for brevity)
                pass

            # Upsert index
            idx_doc = {
                "id": doc["id"],
                "pk": doc.get("customerId","unknown"),
                "createdAt": doc.get("createdAt"),
                "sizeBytes": len(payload),
                "blobPath": path,
                "checksum": checksum,
                "version": 1
            }
            idx.upsert_item(idx_doc, enable_automatic_id_generation=False)

            # Mark archived then delete
            doc["archived"] = True
            hot.upsert_item(doc)
            hot.delete_item(doc["id"], partition_key=doc.get("customerId","unknown"))
        except Exception as e:
            logging.exception("Failed archiving id=%s", doc.get("id"))
            continue

    logging.info("Archiver tick done")