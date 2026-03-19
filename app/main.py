"""
RAG App — main web service.

Routes:
  GET  /                    — UI
  GET  /api/documents       — list all documents
  POST /api/upload          — upload a file
  POST /api/index/{doc_id}  — trigger indexing
  DELETE /api/documents/{doc_id} — delete a document
  POST /api/search          — search across indexed docs
"""

import json
import mimetypes
import os
import re
import uuid
from pathlib import Path
from typing import Any

import aiofiles
import asyncpg
import docker as docker_sdk
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

# ── Config ────────────────────────────────────────────────────────────────────
DATABASE_URL   = os.getenv("DATABASE_URL")
PAGEINDEX_URL  = os.getenv("PAGEINDEX_URL", "http://pageindex-svc:8001")
DOCUMENTS_DIR  = Path("/documents")
DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE    = Path("/config/llama_settings.json")
CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {"pdf", "md", "txt", "docx", "html", "htm"}
LLAMA_CONTAINER    = "rag_llama"
DEFAULT_SETTINGS   = {"n_gpu_layers": 0, "n_threads": 9, "n_ctx": 4096}

app = FastAPI(title="RAG App")
templates = Jinja2Templates(directory="templates")


class InferenceSettings(BaseModel):
    n_gpu_layers: int = 0
    n_threads: int = 9
    n_ctx: int = 4096


@app.on_event("startup")
async def ensure_settings_table():
    conn = await db()
    try:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS settings (key VARCHAR(100) PRIMARY KEY, value TEXT NOT NULL)"
        )
    finally:
        await conn.close()


# ── Helpers ───────────────────────────────────────────────────────────────────
async def db() -> asyncpg.Connection:
    return await asyncpg.connect(DATABASE_URL)


def safe_filename(original: str) -> str:
    stem = Path(original).stem
    ext  = Path(original).suffix.lower().lstrip(".")
    slug = re.sub(r"[^\w\-]", "_", stem)[:80]
    return f"{slug}_{uuid.uuid4().hex[:8]}.{ext}"


def detect_type(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    return ext if ext in ALLOWED_EXTENSIONS else "unknown"


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# ── Routes ────────────────────────────────────────────────────────────────────
@app.get("/")
async def index(request: Request):
    response = templates.TemplateResponse("index.html", {"request": request})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/documents")
async def list_documents():
    conn = await db()
    try:
        rows = await conn.fetch(
            "SELECT id, original_name, filename, file_type, file_size, status, error_message, created_at "
            "FROM documents ORDER BY created_at DESC"
        )
    finally:
        await conn.close()

    return [
        {
            "id":            r["id"],
            "original_name": r["original_name"],
            "filename":      r["filename"],
            "file_type":     r["file_type"],
            "file_size":     human_size(r["file_size"] or 0),
            "status":        r["status"],
            "error_message": r["error_message"],
            "created_at":    r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]


@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    original_name = file.filename or "unknown"
    ext = Path(original_name).suffix.lower().lstrip(".")

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '.{ext}'. Allowed: {', '.join(ALLOWED_EXTENSIONS)}",
        )

    storage_name = safe_filename(original_name)
    file_path    = DOCUMENTS_DIR / storage_name
    file_type    = detect_type(original_name)

    # Stream to disk
    async with aiofiles.open(file_path, "wb") as f:
        while chunk := await file.read(1024 * 1024):  # 1 MB chunks
            await f.write(chunk)

    file_size = file_path.stat().st_size

    conn = await db()
    try:
        row = await conn.fetchrow(
            """INSERT INTO documents (filename, original_name, file_path, file_type, file_size)
               VALUES ($1, $2, $3, $4, $5)
               RETURNING id""",
            storage_name, original_name, str(file_path), file_type, file_size,
        )
    finally:
        await conn.close()

    return {"id": row["id"], "original_name": original_name, "status": "uploaded"}


@app.post("/api/index/{doc_id}")
async def trigger_index(doc_id: int):
    conn = await db()
    try:
        row = await conn.fetchrow(
            "SELECT file_path, file_type, status FROM documents WHERE id=$1", doc_id
        )
    finally:
        await conn.close()

    if not row:
        raise HTTPException(status_code=404, detail="Document not found")

    if row["status"] == "indexing":
        return {"message": "Already indexing", "doc_id": doc_id}
    # Allow re-indexing (e.g. after switching models)

    async with httpx.AsyncClient(timeout=30) as client:
        try:
            resp = await client.post(
                f"{PAGEINDEX_URL}/index",
                json={
                    "doc_id":    doc_id,
                    "file_path": row["file_path"],
                    "file_type": row["file_type"],
                },
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"PageIndex service error: {exc}")

    return resp.json()


@app.get("/api/documents/{doc_id}/file")
async def view_document(doc_id: int):
    conn = await db()
    try:
        row = await conn.fetchrow(
            "SELECT file_path, original_name, file_type FROM documents WHERE id=$1", doc_id
        )
    finally:
        await conn.close()

    if not row:
        raise HTTPException(status_code=404, detail="Document not found")

    path = Path(row["file_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk")

    media_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(
        path=str(path),
        media_type=media_type,
        filename=row["original_name"],
        headers={"Content-Disposition": f'inline; filename="{row["original_name"]}"'},
    )


@app.delete("/api/documents/{doc_id}")
async def delete_document(doc_id: int):
    conn = await db()
    try:
        row = await conn.fetchrow(
            "DELETE FROM documents WHERE id=$1 RETURNING file_path", doc_id
        )
    finally:
        await conn.close()

    if not row:
        raise HTTPException(status_code=404, detail="Document not found")

    # Remove from disk (best-effort)
    try:
        Path(row["file_path"]).unlink(missing_ok=True)
    except Exception:
        pass

    return {"deleted": doc_id}


@app.post("/api/search")
async def search(
    query:   str           = Form(...),
    doc_ids: str           = Form(""),   # comma-separated IDs or empty = all
):
    parsed_ids: list[int] | None = None
    if doc_ids.strip():
        try:
            parsed_ids = [int(x) for x in doc_ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid doc_ids")

    async with httpx.AsyncClient(timeout=1200) as client:
        try:
            resp = await client.post(
                f"{PAGEINDEX_URL}/search",
                json={"query": query, "doc_ids": parsed_ids},
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"PageIndex service error: {exc}")

    return resp.json()


# ── Settings ──────────────────────────────────────────────────────────────────
async def _load_settings_from_db(conn) -> dict:
    rows = await conn.fetch("SELECT key, value FROM settings")
    s = dict(DEFAULT_SETTINGS)
    for r in rows:
        if r["key"] in s:
            s[r["key"]] = int(r["value"])
    return s


@app.get("/api/settings")
async def get_settings():
    conn = await db()
    try:
        return await _load_settings_from_db(conn)
    finally:
        await conn.close()


@app.post("/api/settings")
async def update_settings(body: InferenceSettings):
    updates = {
        "n_gpu_layers": body.n_gpu_layers,
        "n_threads":    body.n_threads,
        "n_ctx":        body.n_ctx,
    }
    conn = await db()
    try:
        for k, v in updates.items():
            await conn.execute(
                "INSERT INTO settings (key, value) VALUES ($1, $2) "
                "ON CONFLICT (key) DO UPDATE SET value=$2",
                k, str(v),
            )
        settings = await _load_settings_from_db(conn)
    finally:
        await conn.close()

    # Write config file for llama-cpp entrypoint
    CONFIG_FILE.write_text(json.dumps(settings))

    # Restart llama-cpp container
    try:
        client = docker_sdk.from_env()
        container = client.containers.get(LLAMA_CONTAINER)
        container.restart()
        return {"status": "restarting", "settings": settings}
    except Exception as e:
        return {"status": "saved", "settings": settings, "warning": str(e)}
