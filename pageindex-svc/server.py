"""
PageIndex service — wraps the PageIndex CLI and exposes REST endpoints.

Endpoints:
  POST /index   — start indexing a document (non-blocking, updates DB)
  POST /search  — query indexed documents via tree-traversal + Ollama
  GET  /health  — liveness probe
"""

import json
import os
import subprocess
import sys
from typing import Optional

import asyncpg
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel

from converters import prepare_for_pageindex
from tree_search import search_document

# ── Config ────────────────────────────────────────────────────────────────────
DATABASE_URL   = os.getenv("DATABASE_URL")
OLLAMA_MODEL   = os.getenv("OLLAMA_MODEL", "mistral")
PAGEINDEX_DIR  = "/app/PageIndex"
RESULTS_DIR    = f"{PAGEINDEX_DIR}/results"
CONVERTED_DIR  = "/tmp/converted"

os.makedirs(RESULTS_DIR,    exist_ok=True)
os.makedirs(CONVERTED_DIR,  exist_ok=True)

app = FastAPI(title="PageIndex Service")


# ── DB helper ────────────────────────────────────────────────────────────────
async def db() -> asyncpg.Connection:
    return await asyncpg.connect(DATABASE_URL)


# ── Schemas ──────────────────────────────────────────────────────────────────
class IndexRequest(BaseModel):
    doc_id:    int
    file_path: str
    file_type: str          # pdf | md | txt | docx | html | htm


class SearchRequest(BaseModel):
    query:   str
    doc_ids: Optional[list[int]] = None   # None → search all indexed docs


# ── Background indexing task ─────────────────────────────────────────────────
async def run_indexing(doc_id: int, file_path: str, file_type: str) -> None:
    conn = await db()
    try:
        # Convert to format PageIndex understands
        pi_path, pi_arg = prepare_for_pageindex(file_path, file_type, CONVERTED_DIR)

        result = subprocess.run(
            [
                sys.executable, "run_pageindex.py",
                pi_arg, pi_path,
                "--model", OLLAMA_MODEL,
            ],
            cwd=PAGEINDEX_DIR,
            capture_output=True,
            text=True,
            timeout=1800,
            env={**os.environ},  # pass OPENAI_BASE_URL etc.
        )

        if result.returncode != 0:
            raw = (result.stderr or result.stdout or "Unknown error").strip()
            err = raw[-2000:] if len(raw) > 2000 else raw  # keep the tail (actual exception)
            await conn.execute(
                "UPDATE documents SET status='error', error_message=$1, updated_at=NOW() WHERE id=$2",
                err, doc_id,
            )
            return

        # Locate PageIndex output file
        import os as _os
        base_name   = _os.path.splitext(_os.path.basename(pi_path))[0]
        output_json = f"{RESULTS_DIR}/{base_name}_structure.json"

        if not _os.path.exists(output_json):
            await conn.execute(
                "UPDATE documents SET status='error', error_message=$1, updated_at=NOW() WHERE id=$2",
                f"Expected output not found: {output_json}", doc_id,
            )
            return

        with open(output_json, "r", encoding="utf-8") as f:
            tree = json.load(f)

        await conn.execute(
            "UPDATE documents SET status='indexed', tree_structure=$1, error_message=NULL, updated_at=NOW() WHERE id=$2",
            json.dumps(tree), doc_id,
        )

    except subprocess.TimeoutExpired:
        await conn.execute(
            "UPDATE documents SET status='error', error_message='Indexing timed out (>30 min)', updated_at=NOW() WHERE id=$1",
            doc_id,
        )
    except Exception as exc:
        await conn.execute(
            "UPDATE documents SET status='error', error_message=$1, updated_at=NOW() WHERE id=$2",
            str(exc)[:1000], doc_id,
        )
    finally:
        await conn.close()


# ── Routes ────────────────────────────────────────────────────────────────────
@app.post("/index")
async def index_document(req: IndexRequest, background_tasks: BackgroundTasks):
    conn = await db()
    try:
        row = await conn.fetchrow("SELECT id, status FROM documents WHERE id=$1", req.doc_id)
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        # Mark as indexing immediately so the UI can reflect it
        await conn.execute(
            "UPDATE documents SET status='indexing', error_message=NULL, updated_at=NOW() WHERE id=$1",
            req.doc_id,
        )
    finally:
        await conn.close()

    background_tasks.add_task(run_indexing, req.doc_id, req.file_path, req.file_type)
    return {"status": "indexing", "doc_id": req.doc_id}


@app.post("/search")
async def search(req: SearchRequest):
    conn = await db()
    try:
        if req.doc_ids:
            rows = await conn.fetch(
                "SELECT id, filename, tree_structure FROM documents WHERE id = ANY($1) AND status='indexed'",
                req.doc_ids,
            )
        else:
            rows = await conn.fetch(
                "SELECT id, filename, tree_structure FROM documents WHERE status='indexed'"
            )
    finally:
        await conn.close()

    if not rows:
        return {"results": [], "message": "No indexed documents to search."}

    results = []
    for row in rows:
        if not row["tree_structure"]:
            continue
        tree = (
            json.loads(row["tree_structure"])
            if isinstance(row["tree_structure"], str)
            else dict(row["tree_structure"])
        )
        result = await search_document(req.query, tree, row["filename"])
        results.append({
            "doc_id":   row["id"],
            "filename": row["filename"],
            "answer":   result["answer"],
            "sources":  result["sources"],
        })

    return {"results": results}


@app.get("/health")
async def health():
    return {"status": "ok"}
