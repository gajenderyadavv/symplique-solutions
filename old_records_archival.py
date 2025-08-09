import os
import datetime
import json
import gzip
import io
import logging
from azure.cosmos import CosmosClient, exceptions
from azure.storage.blob import BlobServiceClient
from time import sleep

# configing via ENV
COSMOS_URI = os.getenv("COSMOS_URI")
COSMOS_KEY = os.getenv("COSMOS_KEY")
COSMOS_DB = os.getenv("COSMOS_DB", "BillingDB")
COSMOS_CONTAINER = os.getenv("COSMOS_CONTAINER", "Records")

BLOB_CONN_STR = os.getenv("BLOB_CONN_STR")
BLOB_CONTAINER = os.getenv("BLOB_CONTAINER", "archived-records")

# tuning
CUTOFF_DAYS = int(os.getenv("CUTOFF_DAYS", "90"))
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "200"))
SLEEP_BETWEEN_BATCHES = float(os.getenv("SLEEP_BETWEEN_BATCHES", "0.5"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))

logging.basicConfig(level=logging.INFO)


def gzip_bytes(b: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write(b)
    return buf.getvalue()


def archive_old_billing_records():
    cosmos = CosmosClient(COSMOS_URI, credential=COSMOS_KEY)
    container = cosmos.get_database_client(COSMOS_DB).get_container_client(COSMOS_CONTAINER)

    blob_service = BlobServiceClient.from_connection_string(BLOB_CONN_STR)
    blob_container = blob_service.get_container_client(BLOB_CONTAINER)
    if not blob_container.exists():
        blob_container.create_container()

    cutoff = (datetime.datetime.utcnow() - datetime.timedelta(days=CUTOFF_DAYS)).isoformat()
    logging.info("Archiving records older than %s", cutoff)

    query = "SELECT * FROM c WHERE (NOT IS_DEFINED(c.archived) OR c.archived = false) AND c.timestamp < @cutoff"
    params = [{"name": "@cutoff", "value": cutoff}]

    # iterator returns results in pages under the hood
    items_iterable = container.query_items(
        query=query, parameters=params, enable_cross_partition_query=True
    )

    batch = []
    for doc in items_iterable:
        batch.append(doc)
        if len(batch) >= BATCH_SIZE:
            _process_batch(batch, container, blob_container)
            batch = []
            sleep(SLEEP_BETWEEN_BATCHES)

    # final batch
    if batch:
        _process_batch(batch, container, blob_container)


def _process_batch(batch, container, blob_container):
    archived_ids = []
    for item in batch:
        record_id = item.get("id")
        partition_key = item.get("partitionKey") if "partitionKey" in item else _guess_partition(item)
        try:
            # 1) Serialize and upload compressed JSON blob for quick fetch
            blob_name = _blob_name_for_item(item)
            payload_bytes = json.dumps(item, default=str).encode("utf-8")
            gz = gzip_bytes(payload_bytes)

            # retry upload
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    blob_client = blob_container.get_blob_client(blob_name)
                    blob_client.upload_blob(gz, overwrite=True)
                    break
                except Exception as e:
                    logging.warning("Upload attempt %s for %s failed: %s", attempt, blob_name, e)
                    if attempt == MAX_RETRIES:
                        raise
                    sleep(attempt * 0.2)

            # 2) Replace item in Cosmos with pointer (small doc)
            pointer = {
                "id": record_id,
                "type": item.get("type", "billingRecord"),
                "archived": True,
                "archivedAt": datetime.datetime.utcnow().isoformat(),
                "archiveUri": blob_client.url,
                # keep some small searchable metadata to allow queries without rehydration:
                "smallMeta": {
                    "customerId": item.get("customerId"),
                    "billingDate": item.get("billingDate"),
                    "amount": item.get("amount")
                }
            }




            if partition_key is not None:
                container.replace_item(item=record_id, body=pointer, partition_key=partition_key)
            else:
                container.replace_item(item=record_id, body=pointer)

            archived_ids.append(record_id)
        except exceptions.CosmosHttpResponseError as ce:
            logging.exception("Cosmos error while archiving %s: %s", record_id, ce)
            # skip and continue (will be retried in next scheduled run)
        except Exception:
            logging.exception("Error archiving record %s", record_id)
    logging.info("Archived %d records in batch: %s", len(archived_ids), archived_ids)


def _blob_name_for_item(item):
    # to avoid too many blobs in single folder
    ts = item.get("timestamp") or datetime.datetime.utcnow().isoformat()
    try:
        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        dt = datetime.datetime.utcnow()
    return f"year={dt.year}/month={dt.month:02d}/id={item['id']}.json.gz"


def _guess_partition(item):



    if "partitionKey" in item:
        return item["partitionKey"]
    if "customerId" in item:
        return item["customerId"]
    return None


if __name__ == "__main__":
    archive_old_billing_records()
