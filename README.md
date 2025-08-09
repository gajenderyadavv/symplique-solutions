
1. Unzip and cd into the folder.


2. Deploy infra

az login
az account set --subscription "<SUB_ID>"
az group create -n rg-billing-archiver -l "East US"
az deployment group create -g rg-billing-archiver -f infra/bicep/main.bicep -p location="eastus" envName="prod"


3. Backfill (no downtime)

python scripts/backfill.py \
  --endpoint https://<cosmos-account>.documents.azure.com:443/ \
  --db Billing \
  --hot-container billing_hot \
  --index-container archive_index \
  --storage-account <storage-account-name> \
  --container billing-archive \
  --older-than-days 90


4. Ship the code change in your service’s DAL:

On read miss from hot, query archive_index, then fetch blob (Managed Identity).

The public API stays the same.

How to use:


1. Unzip and cd into the folder.


2. Deploy infra

az login
az account set --subscription "<SUB_ID>"
az group create -n rg-billing-archiver -l "East US"
az deployment group create -g rg-billing-archiver -f infra/bicep/main.bicep -p location="eastus" envName="prod"


3. Backfill (no downtime)

python scripts/backfill.py \
  --endpoint https://<cosmos-account>.documents.azure.com:443/ \
  --db Billing \
  --hot-container billing_hot \
  --index-container archive_index \
  --storage-account <storage-account-name> \
  --container billing-archive \
  --older-than-days 90


4. Ship the code change in your service’s DAL:

On read miss from hot, query archive_index, then fetch blob (Managed Identity).

The public API stays the same.

## Infra as Code (Bicep)

See `infra/bicep/main.bicep` for a minimal, opinionated setup:
- Cosmos account with two containers
- Storage account and container
- Function App (Linux, Consumption)
- Identity + RBAC for Blob reads

Deploy:
```bash
# Azure login & subscription selection
az login
az account set --subscription "<SUB_ID>"

# Create resource group
az group create -n rg-billing-archiver -l "East US"

# Deploy Bicep
az deployment group create \
  -g rg-billing-archiver \
  -f infra/bicep/main.bicep \
  -p location="eastus" envName="prod"
```

---

## Reference Implementation (Functions + Scripts)

### 1) **Read-through helper (pseudocode)**

```python
# src/functions/read_through_dal.py (pseudocode)
def get_record(record_id: str, customer_id: str):
    doc = cosmos_hot.get(id=record_id, pk=customer_id)
    if doc:
        return doc

    idx = cosmos_index.get(id=record_id, pk=customer_id)
    if not idx:
        raise NotFound()

    # Managed Identity auth to Blob
    blob = blob_client.read(container="billing-archive", path=idx["blobPath"])
    payload = gzip_decompress(blob)
    return json.loads(payload)
```

### 2) **Timer Archiver Function**

See `src/functions/archiver_timer/__init__.py` for a concrete Python Azure Function.
- Selects items older than 90d (by `createdAt`)
- Streams to Blob in gzip
- Writes/updates `archive_index`
- Deletes from hot upon success

### 3) **One-off Backfill**

`scripts/backfill.py`: Run on your laptop/DevContainer. Uses continuation tokens and max RU throttling (honors 429). Safe to re-run.

```bash
python scripts/backfill.py \  --endpoint $COSMOS_URI \  --key $COSMOS_KEY \  --db Billing \  --hot-container billing_hot \  --index-container archive_index \  --storage-account mystorage \  --container billing-archive \  --older-than-days 90
```

---

## Cost Levers You Control

- **Hot RUs**: Set Autoscale (e.g., 400–4000 RU/s) tuned to your 90-day working set.
- **Index policy**: Archive index with minimal paths only.
- **Compression**: gzip each 300KB JSON → typically 60–150KB.
- **Blob tiering**: Lifecycle to Cool after 30d, Cold after 180d (no Archive).
- **Cold cache**: Optional memory/Redis 5–30 min for frequently re-read old records.

---

## Repo Layout

```
.
├── README.md
├── infra
│   ├── azcli
│   │   └── bootstrap.sh
│   └── bicep
│       └── main.bicep
├── scripts
│   └── backfill.py
└── src
    └── functions
        ├── archiver_timer
        │   ├── __init__.py
        │   └── function.json
        └── shared
            └── storage_cosmos.py
```