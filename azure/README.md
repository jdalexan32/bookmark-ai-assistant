# Azure Container Apps deployment

One Container App runs Streamlit with ChromaDB in memory. At startup it loads the
bookmarks and embeddings from a private blob. No Chroma server or file share is used.

## Create and upload the data

From the repo root:

    python -m preprocessing.precompute_embeddings --force --emit-artifact --bookmarks-path <Chrome Bookmarks file>

Upload `artifacts/bookmarks_embeddings.jsonl.gz` to a private blob container.

## Settings

| Variable | Purpose |
|---|---|
| `ACCOUNT_URL` | `https://<account>.blob.core.windows.net` |
| `BLOB_CONTAINER`, `BLOB_NAME` | Location of the payload |
| `PAYLOAD_PATH` | Local file, used instead of the blob for testing |
| `AZURE_CLIENT_ID` | Client ID of the user-assigned managed identity |
| `KEYVAULT_URL`, `*_SECRET_NAME` | Sign-in and OpenAI secrets |

The identity needs `Storage Blob Data Reader` on the storage account and read
access to the Key Vault secrets. `CHROMADB_HOST` and `CHROMADB_PORT` are not used.

To refresh bookmarks, upload a new payload and restart the revision.

`Dockerfile.chromadb` and `azure-job/` belong to the earlier two-app setup.
