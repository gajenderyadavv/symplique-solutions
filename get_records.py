import os
import json
import gzip
import io
import logging
from azure.cosmos import CosmosClient, exceptions
from azure.storage.blob import BlobServiceClient

COSMOS_URI = os.getenv("COSMOS_URI")
COSMOS_KEY = os.getenv("COSMOS_KEY")
COSMOS_DB = os.getenv("COSMOS_DB", "BillingDB")
COSMOS_CONTAINER = os.getenv("COSMOS_CONTAINER", "Records")

BLOB_CONN_STR = os.getenv("BLOB_CONN_STR")
BLOB_CONTAINER = os.getenv("BLOB_CONTAINER", "archived-records")

cosmos = CosmosClient(COSMOS_URI, credential=COSMOS_KEY)
container = cosmos.get_database_client(COSMOS_DB).get_container_client(COSMOS_CONTAINER)
blob_service = BlobServiceClient.from_connection_string(BLOB_CONN_STR)
blob_container = blob_service.get_container_client(BLOB_CONTAINER)

logging.basicConfig(level=logging.INFO)


def get_billing_record(record_id, partition_key=None):
    try:
        # direct read from Cosmos first (fast path)
        if partition_key:
            doc = container.read_item(item=record_id, partition_key=partition_key)
        else:
            doc = container.read_item(item=record_id, partition_key=record_id)  # try id-as-pk fallback
        # as if my doc is pointer (archived), fetch blob
        if doc.get("archived"):
            return _fetch_from_blob(doc["archiveUri"])
        return doc
    except exceptions.CosmosResourceNotFoundError:
        # not found in cosmos at all — attempt blob fallback by id-based path
        blob_name_guess = f"id={record_id}.json.gz"
        return _try_fetch_by_blob_patterns(record_id, blob_name_guess)
    except Exception:
        logging.exception("Error reading record %s from Cosmos", record_id)
        raise


def _fetch_from_blob(blob_url):
    blob_client = blob_container.get_blob_client(blob_url.split(blob_container.url + "/")[-1])
    downloader = blob_client.download_blob()
    compressed = downloader.readall()
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as gz:
        data = gz.read().decode("utf-8")
        return json.loads(data)


def _try_fetch_by_blob_patterns(record_id, guess_name):
    # try common folder patterns used by archiver
    candidates = [
        f"year={d.year}/month={d.month:02d}/id={record_id}.json.gz"
        for d in [__import__("datetime").datetime.utcnow()]
    ]
    candidates.append(guess_name)
    for name in candidates:
        blob = blob_container.get_blob_client(name)
        if blob.exists():
            downloader = blob.download_blob()
            compressed = downloader.readall()
            with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as gz:
                return json.loads(gz.read().decode("utf-8"))
    raise exceptions.CosmosResourceNotFoundError(f"Record {record_id} not found in Cosmos or Blob")
