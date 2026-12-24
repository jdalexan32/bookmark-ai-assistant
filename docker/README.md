# Docker deployment

This folder contains the containerized Streamlit app and a ChromaDB service wired together with Docker Compose.

## Quick start

```bash
cd docker
cp .env.example .env
# edit .env with your CHROMA/APP settings

docker compose up --build
```

Open the app at `http://localhost:8502`.

## Notes

- App data and logs persist under `docker/chroma_db` and `docker/logs`.
- Secrets and auth files live in `docker/secrets` and `docker/htpasswd_auth`.
- Service ports are defined in `docker/docker-compose.yml`.
