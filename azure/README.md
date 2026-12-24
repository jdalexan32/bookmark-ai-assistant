# Azure Container Apps deployment

This folder contains Azure Container Apps manifests and Dockerfiles for the Bookmark Assistant app and ChromaDB.

## Contents

- `bookmark-assistant.yaml`: Container App definition for the Streamlit app.
- `chromadb.yaml`: Container App definition for ChromaDB.
- `Dockerfile` and `Dockerfile.chromadb`: Images used by the Azure deployment.

## Notes

- The YAML files include subscription IDs, resource names, and secret references.
  Update these values for your Azure environment before deploying.
- Secrets referenced in the manifests must exist in the Container Apps environment.
- Chroma persistence should use a mounted Azure File share at the same path configured in
  `PERSIST_DIRECTORY` (this repo uses `/data` in both image and manifest).
