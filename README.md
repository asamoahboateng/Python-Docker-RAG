# RAG Document Search

Dockerised RAG stack using PageIndex (vectorless, tree-based) + Ollama (Mistral) + PostgreSQL.

## Stack

| Container | Role |
|-----------|------|
| `ollama` | Mistral inference via OpenAI-compatible API |
| `ollama-init` | One-shot: pulls the `mistral` model |
| `postgres` | Document metadata + pgvector extension |
| `pageindex-svc` | Wraps PageIndex; patched to use Ollama instead of OpenAI |
| `app` | FastAPI web UI (Tailwind + Alpine.js) |

## Quick start

```bash
cp .env.example .env
docker compose up --build
```

Open http://localhost:8000

> **First run:** `ollama-init` will pull the Mistral model (~4 GB).
> This happens in the background — wait for it to finish before indexing.

## Usage

1. **Upload** — drag & drop or click to select a PDF / DOCX / MD / TXT / HTML file.
2. **Index** — click the **Index** button on a document. The status will change `indexing → indexed`.
3. **Search** — type a question. Optionally tick specific documents to scope the search.

## Architecture notes

### How PageIndex is patched

`pageindex-svc` sets:
```
OPENAI_API_KEY=ollama
OPENAI_BASE_URL=http://ollama:11434/v1
```
The `openai` Python library reads these env vars automatically, so all API calls are
redirected to Ollama without touching PageIndex's source code.

The Dockerfile also `sed`-patches any hardcoded model strings (`gpt-4o-2024-11-20`)
in the PageIndex source to `mistral`.

### Search algorithm (PageIndex tree traversal)

1. PageIndex indexes a document → builds a hierarchical JSON tree (titles + section summaries).
2. On search, `tree_search.py` shows the tree outline to Mistral and asks it to pick relevant node IDs.
3. Content from those nodes is extracted and fed back to Mistral for a grounded answer.
4. Sources (section titles + node IDs) are returned alongside the answer.

### Document formats

| Format | Handling |
|--------|----------|
| PDF | Passed directly to PageIndex |
| Markdown | Passed directly to PageIndex |
| DOCX | Converted to Markdown via `python-docx` |
| TXT | Treated as Markdown |
| HTML | Stripped + converted to Markdown via BeautifulSoup |

## Folder layout

```
.
├── app/                  # FastAPI web app + Tailwind UI
├── pageindex-svc/        # PageIndex wrapper service
├── postgres/             # init.sql schema
├── documents/            # Docker volume mount point (local dev)
└── docker-compose.yml
```

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_USER` | `raguser` | PostgreSQL user |
| `DB_PASS` | `ragpass` | PostgreSQL password |
| `DB_NAME` | `ragdb` | PostgreSQL database |
| `OLLAMA_MODEL` | `mistral` | Model name for indexing + search |

## Swapping models

Edit `OLLAMA_MODEL` in `.env` and update `ollama-init` command to pull the new model:

```yaml
command: ["OLLAMA_HOST=ollama:11434 ollama pull llama3.2"]
```
