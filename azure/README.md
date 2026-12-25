# Azure Container Apps deployment

One Container App runs Streamlit with ChromaDB in memory. At each start it loads
bookmarks and embeddings from a private blob. No Chroma server or file share is used.

| Resource | Name |
|---|---|
| Resource group | `bookmark-assistant-rg` |
| Container App / environment | `bookmark-assistant` / `bookmark-assistant-env` |
| Managed identity | `bookmark-assistant-mi` |
| Storage account / container | `bookmarkassistantstg` / `preprocessing-artifacts` |
| Image | `jdalexan32/bookmark-assistant:<tag>` on Docker Hub |

## Run the app

Open the app URL and sign in with a Microsoft account. The first request after
an idle period is slow, because the app scales to zero and reloads the data.
To get the URL:

    az containerapp show -n bookmark-assistant -g bookmark-assistant-rg --query properties.configuration.ingress.fqdn -o tsv

## One-time setup (already done for this app)

This is a checklist, not a script for rebuilding from scratch.

- The resources above, with external ingress on port 8501
- The identity assigned to the app, with `Storage Blob Data Reader` on the
  storage account and read access to the Key Vault secrets
- A Microsoft app registration that allows personal accounts, returns the `email`
  claim and has the redirect URI `https://<app-url>/oauth2callback`
- A `DOCKERHUB_TOKEN` secret in the GitHub repository

## Deploy a code change

1. In `.github/workflows/build-azure-image.yml`, change the image tag to a new one.
2. Commit and push to `master`.
3. Wait for **Build Azure image** to succeed under GitHub Actions.
4. Update the app:

       az containerapp update -n bookmark-assistant -g bookmark-assistant-rg --image registry.hub.docker.com/jdalexan32/bookmark-assistant:<tag>

5. Open the app, sign in and run a search.

To roll back, run step 4 with the previous tag.

## Upgrade a package

The image installs `requirements.lock.txt`; `requirements.txt` lists the packages
chosen directly. To upgrade, edit `requirements.txt`, point the `Dockerfile` at it,
build and test, then regenerate the lock file with `pip freeze` in the running app
and point the `Dockerfile` back.

## Refresh the bookmarks

From the repo root. Find `<BLOB_NAME>` with the second command and `<revision>`
with the third.

    python -m preprocessing.precompute_embeddings --force --emit-artifact --bookmarks-path <Chrome Bookmarks file>
    az containerapp show -n bookmark-assistant -g bookmark-assistant-rg --query "properties.template.containers[0].env[?name=='BLOB_NAME'].value" -o tsv
    az containerapp revision list -n bookmark-assistant -g bookmark-assistant-rg --query "[?properties.active].name" -o tsv
    az storage blob upload --account-name bookmarkassistantstg -c preprocessing-artifacts -n <BLOB_NAME> -f artifacts/bookmarks_embeddings.jsonl.gz --auth-mode login --overwrite
    az containerapp revision restart -n bookmark-assistant -g bookmark-assistant-rg --revision <revision>

Uploading needs `Storage Blob Data Contributor` on your own account.

## Settings

| Variable | Purpose |
|---|---|
| `ACCOUNT_URL` | `https://<account>.blob.core.windows.net` |
| `BLOB_CONTAINER`, `BLOB_NAME` | Location of the data file |
| `PAYLOAD_PATH` | Local file, used instead of the blob for testing |
| `AZURE_CLIENT_ID` | Client ID of the managed identity |
| `KEYVAULT_URL` | Key Vault address |
| `REDIRECT_SECRET_NAME`, `COOKIE_SECRET_NAME`, `CLIENT_ID_SECRET_NAME`, `CLIENT_SECRET_SECRET_NAME`, `OPENAI_API_KEY_SECRET_NAME` | Names of the Key Vault secrets |
| `EMBEDDING_MODEL` | Optional; must match the model used to build the data |

`CHROMADB_HOST` and `CHROMADB_PORT` are not used.

## Troubleshooting

    az containerapp logs show -n bookmark-assistant -g bookmark-assistant-rg --tail 100

`Dockerfile.chromadb` and `azure-job/` belong to the earlier two-app setup.
