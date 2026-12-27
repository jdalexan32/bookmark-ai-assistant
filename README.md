# Bookmark AI Assistant

Bookmark AI Assistant is a private, self-hosted semantic search app for browser bookmarks. It stages Chrome or Edge bookmarks into a local dataset, generates embeddings with `sentence-transformers`, stores them in ChromaDB, and exposes a Streamlit UI for retrieval and optional grounded AI summaries.

The project is designed for controlled environments where security, deterministic preprocessing, and transparent retrieval behavior matter more than broad internet-connected assistant behavior.

## What It Does

- Searches bookmarks by meaning instead of exact keywords or folder names
- Preserves bookmark metadata such as title, URL, and folder path
- Normalizes text consistently at index time and query time
- Stores embeddings locally in ChromaDB
- Supports optional answer synthesis from retrieved bookmarks only
- Requires Microsoft login before the UI becomes usable

Example queries:

- `Find information about securing agentic AI`
- `Show resources related to zero trust architecture`
- `Where did I save guidance on AI model risk management?`

> ![Semantic search query and results](images/semantic-query.png)
>
> *Figure 1 – Example semantic query*

The app returns the most relevant bookmarks based on meaning, with clear titles, paths, and links. Optionally, it can generate a concise AI summary — strictly grounded in the retrieved bookmarks.

> ![Semantic search query and results](images/query-results.png)
>
> *Figure 2 – Example query results*

## Architecture

The app follows a simple RAG-style flow:

1. Bookmark ingestion
   The preprocessing step copies a browser `Bookmarks` file into the repo `data/` directory.
2. Offline indexing
   Titles, URLs, and paths are normalized, embedded locally, and written into a Chroma collection.
3. Runtime retrieval
   The Streamlit UI authenticates the user, embeds the query with the same model, retrieves the top matches, and optionally asks OpenAI to summarize only those retrieved results.

This keeps indexing reproducible and limits model usage to a narrow, inspectable step.

![Local architecture](images/local-architecture.png)
*Figure 3. Local architecture*

## Repository Layout

- [desktop](desktop): Streamlit app for local use
- [preprocessing](preprocessing): bookmark staging and embedding generation scripts
- [core](core): shared embedding, path, normalization, logging, and Chroma helpers
- [azure](azure): Azure Container Apps deployment assets and Azure-specific app variant
- [docker](docker): container-oriented app variant
- [data](data): staged bookmark file and lightweight local state
- [chroma_db](chroma_db): local Chroma persistence
- [images](images): README screenshots and diagrams

## Security Model

The current implementation is intended for private or controlled deployments, not public multi-tenant hosting.

- UI access is gated by Microsoft Entra ID through Streamlit `st.login()`
- Chroma access is separately credentialed
- Secrets are expected to come from environment variables, mounted files, or secret stores
- Retrieval is local to the bookmark corpus
- Summaries are grounded in retrieved bookmark content only
- Data persistence is local; encryption at rest is delegated to the host platform
- The separate Chroma credentials and local persistence above do not apply to the Azure deployment

## Prerequisites

Before running the desktop app, make sure you have:

- Python 3.11
- Conda or another way to create an isolated Python environment
- A local Chrome or Edge bookmarks file
- A valid ChromaDB username and password setup
- A Streamlit OIDC configuration for Microsoft login
- An OpenAI API key

Notes:

- `preprocessing/bookmark_loader.py` auto-detects bookmark files on Windows for Chrome and Edge. You can also set `BOOKMARKS_SRC` explicitly.
- The current desktop app stops at startup if `OPENAI_API_KEY` is missing, even if you plan to turn summarization off in the UI.
- The desktop app expects Streamlit login secrets in `desktop/.streamlit/secrets.toml`.

## Configuration

Create a local `.env` file in the repo root or export these variables in your shell.

### Required Environment Variables

- `OPENAI_API_KEY`
  Required by the current desktop app startup path.
- `CHROMADB_USER`
  Username used to access the local Chroma store.
- `CHROMADB_PASS_FILE` or `CHROMADB_PASS`
  Preferred: point `CHROMADB_PASS_FILE` at a file containing the password.

### Common Optional Environment Variables

- `APP_PLATFORM`
  `desktop` by default. Other supported values include `docker` and `azure`.
- `BOOKMARKS_SRC`
  Explicit source path for the browser `Bookmarks` file.
- `BOOKMARKS_DST`
  Destination path for the staged bookmarks file. Defaults to `data/Bookmarks`.
- `CHROMADB_PATH`
  Override the local Chroma persistence directory. Defaults to `chroma_db/`.
- `CHROMADB_AUTH_DIR`
  Override the auth directory. Defaults to `desktop/htpasswd_auth/` for desktop mode.
- `CHROMADB_AUTH_FILE`
  Override the htpasswd file path. Defaults to `<auth_dir>/server.htpasswd`.
- `CHROMA_COLLECTION`
  Collection name used by preprocessing. Defaults to `bookmarks`.
- `UPSERT_BATCH`
  Batch size for embedding upserts. Defaults to `200`.
- `EMBEDDING_MODEL`
  Embedding model name. Defaults to `sentence-transformers/all-mpnet-base-v2`.
- `OPENAI_MODEL`
  Chat model used for summarization. Defaults to `gpt-4o`.

### Streamlit OIDC Secrets

The desktop app uses `st.login()` and therefore also needs Streamlit OIDC secrets in `desktop/.streamlit/secrets.toml`.

At minimum, that file needs the Microsoft provider values used by Streamlit OIDC:

- `redirect_uri`
- `cookie_secret`
- `client_id`
- `client_secret`

### Change who can sign in

Set the allowed addresses in the repo root `.env`, comma-separated:

    ALLOWED_EMAILS=<address1>,<address2>

If the setting is missing or empty, nobody gets in. Keep the line and edit the list; after deleting the line, restart the app.

## Quick Start

### 1. Create the environment

Use `venv` as the default local environment.

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks activation, use the virtual environment Python directly:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

```

### 2. Configure secrets and environment

Set the required environment variables and make sure these files exist:

- repo root `.env`
- `desktop/.streamlit/secrets.toml`
- your Chroma password file if using `CHROMADB_PASS_FILE`

Minimal example values:

```env
OPENAI_API_KEY=your_openai_key
CHROMADB_USER=bookmark_user
CHROMADB_PASS_FILE=desktop/secrets/chroma.pass
APP_PLATFORM=desktop
```

### 3. Stage the browser bookmarks file

If you are on Windows and use Chrome or Edge, auto-detection may be enough:

```bash
python -m preprocessing.bookmark_loader
```

If needed, point directly at a browser export:

```bash
$env:BOOKMARKS_SRC="C:/Users/you/AppData/Local/Google/Chrome/User Data/Default/Bookmarks"
python -m preprocessing.bookmark_loader
```

This writes the staged source file to `data/Bookmarks` by default.

### 4. Build or refresh the vector index

```bash
python -m preprocessing.precompute_embeddings
```

Useful options:

```bash
python -m preprocessing.precompute_embeddings --force
python -m preprocessing.precompute_embeddings --collection-name bookmarks --batch-size 200
```

### 5. Run the desktop app

```bash
streamlit run desktop/app.py
```

The local Streamlit config in [desktop/.streamlit/config.toml](desktop/.streamlit/config.toml) is set to port `8502`.

After startup:

- open the Streamlit URL shown in the terminal
- sign in with Microsoft
- enter a natural-language query
- optionally enable AI summarization

## Reindexing Workflow

Use this flow when your bookmarks change:

1. Re-run `python -m preprocessing.bookmark_loader`
2. Re-run `python -m preprocessing.precompute_embeddings`
3. Restart the Streamlit app if it is already running

The preprocessing script skips re-indexing when the staged `Bookmarks` file has not changed unless you pass `--force`.

## Deployment Options

### Desktop

- Best path for local development and single-user use
- Uses local Chroma persistence under `chroma_db/`
- Uses the app in [desktop/app.py](desktop/app.py)

### Docker Compose

- Intended for self-hosted containerized deployment
- Separates the UI and database concerns more cleanly
- Uses the assets under [docker](docker)

### Azure Container Apps

- Uses the deployment assets under [azure](azure)
- Runs a single app with in-memory ChromaDB, loaded from private Blob Storage
- Additional Azure notes are in [azure/README.md](azure/README.md)

## Current Limitations

- Only bookmarks are indexed; page contents are not crawled
- The current desktop app requires `OPENAI_API_KEY` at startup
- Authentication and secret setup are assumed to be pre-provisioned
- Encryption at rest is not implemented by the app itself
- The README does not yet document Docker deployment end-to-end in the same depth as desktop setup

## Troubleshooting

### App fails immediately with an OpenAI key error

Set `OPENAI_API_KEY` before running [desktop/app.py](desktop/app.py).

### Login succeeds but the app says no email claim was returned

Your Microsoft app registration needs the `email` optional claim and the appropriate scopes for the Streamlit OIDC setup.

### Chroma authentication fails

Verify:

- `CHROMADB_USER` is set
- `CHROMADB_PASS_FILE` points to an existing file, or `CHROMADB_PASS` is set
- `APP_PLATFORM` matches the layout you are using

### No search results appear

Verify that:

- `data/Bookmarks` exists
- preprocessing completed successfully
- embeddings were written to the expected collection
- your folder/path filter is not overly restrictive

## License

No license file is currently present in the repository. Add one before distributing the project outside a private environment.
