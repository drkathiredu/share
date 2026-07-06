"""
SiYuan Notes Share — a self-hosted service that publishes a chosen SiYuan
document as a public, read-only page, with any attached PDFs rendered
inline (via PDF.js) instead of being downloaded or opened in a new tab.

Talks directly to your own SiYuan kernel API (same one your ETAPI
classifier already uses) — no third-party plugin, no external server.
"""

import os
import re
import sqlite3
import secrets
import string
import hashlib
import time
import urllib.parse
import markdown as md_lib
import httpx
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import FastAPI, Form, HTTPException, Request, Depends
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

# ---------------------------------------------------------------------------
# Config (all via env vars, set these in your docker-compose)
# ---------------------------------------------------------------------------
SIYUAN_URL = os.environ.get("SIYUAN_URL", "http://siyuan:6806")
SIYUAN_TOKEN = os.environ.get("SIYUAN_TOKEN", "")  # Settings -> About -> API token
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")  # your own secret, protects /new
DATA_DIR = Path(os.environ.get("DATA_DIR", "/app/data"))
BASE_URL = os.environ.get("BASE_URL", "https://share.drkathiravan.uk")

DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "shares.db"
ASSETS_ROOT = DATA_DIR / "assets"
ASSETS_ROOT.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="SiYuan Notes Share")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shares (
            slug TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            title TEXT,
            html_content TEXT,
            password_hash TEXT,
            created_at TEXT,
            expires_at TEXT,
            revoked INTEGER DEFAULT 0
        )
        """
    )
    conn.commit()
    conn.close()


init_db()


# ---------------------------------------------------------------------------
# SiYuan Kernel API helpers
# ---------------------------------------------------------------------------
async def siyuan_post(path: str, payload: dict) -> dict:
    headers = {"Authorization": f"Token {SIYUAN_TOKEN}"}
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{SIYUAN_URL}{path}", json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            raise HTTPException(500, f"SiYuan API error on {path}: {data.get('msg')}")
        return data["data"]


async def siyuan_get_file(workspace_relative_path: str) -> bytes:
    """Fetch a raw file (e.g. an asset PDF) from the SiYuan workspace."""
    headers = {"Authorization": f"Token {SIYUAN_TOKEN}"}
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{SIYUAN_URL}/api/file/getFile",
            json={"path": workspace_relative_path},
            headers=headers,
        )
        resp.raise_for_status()
        return resp.content


def gen_slug(n: int = 10) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def hash_password(pw: str) -> str:
    return hashlib.sha256(pw.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Core: publish a doc by ID
# ---------------------------------------------------------------------------
ASSET_RE = re.compile(r"!?\[([^\]]*)\]\((assets/[^)\s]+\.pdf)\)", re.IGNORECASE)


async def publish_document(doc_id: str, password: str | None, expiry_days: int) -> str:
    # 1. Export the doc as Markdown via SiYuan's kernel API
    export_data = await siyuan_post("/api/export/exportMdContent", {"id": doc_id})
    md_content = export_data["content"]
    title = export_data.get("hPath", "").split("/")[-1] or "Shared Note"

    slug = gen_slug()
    share_asset_dir = ASSETS_ROOT / slug
    share_asset_dir.mkdir(parents=True, exist_ok=True)

    # 2. Find every PDF asset referenced in the note, fetch it from SiYuan,
    #    save it locally, and rewrite the link to point at our own inline
    #    viewer route instead of the raw SiYuan asset path.
    matches = list(ASSET_RE.finditer(md_content))
    for m in matches:
        alt_text, rel_path = m.group(1), m.group(2)
        # SiYuan's markdown links percent-encode spaces/special chars (e.g. %20).
        # Decode here so the saved filename matches what browsers request
        # (FastAPI auto-decodes the {filename} path param on incoming requests).
        rel_path_decoded = urllib.parse.unquote(rel_path)
        filename = Path(rel_path_decoded).name
        workspace_path = f"/data/{rel_path_decoded}"  # SiYuan stores assets under workspace/data/assets/
        try:
            file_bytes = await siyuan_get_file(workspace_path)
        except Exception:
            continue  # skip assets that fail to fetch rather than breaking the whole share
        (share_asset_dir / filename).write_bytes(file_bytes)

        viewer_link = f"{BASE_URL}/s/{slug}/pdf/{filename}"
        md_content = md_content.replace(
            m.group(0),
            f'\n\n<div class="pdf-embed" data-pdf-url="/s/{slug}/pdf/{filename}" data-pdf-name="{alt_text or filename}"></div>\n\n',
        )

    # 3. Convert remaining Markdown to HTML
    html_content = md_lib.markdown(md_content, extensions=["fenced_code", "tables"])

    # 4. Store in DB
    conn = get_db()
    conn.execute(
        "INSERT INTO shares (slug, doc_id, title, html_content, password_hash, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            slug,
            doc_id,
            title,
            html_content,
            hash_password(password) if password else None,
            datetime.utcnow().isoformat(),
            (datetime.utcnow() + timedelta(days=expiry_days)).isoformat() if expiry_days else None,
        ),
    )
    conn.commit()
    conn.close()
    return slug


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/new", response_class=HTMLResponse)
async def new_share_form(request: Request, token: str = ""):
    if ADMIN_TOKEN and token != ADMIN_TOKEN:
        raise HTTPException(403, "Invalid admin token. Append ?token=YOUR_ADMIN_TOKEN to the URL.")
    return templates.TemplateResponse("new.html", {"request": request, "token": token})


@app.post("/new", response_class=HTMLResponse)
async def create_share(
    request: Request,
    doc_id: str = Form(...),
    password: str = Form(""),
    expiry_days: int = Form(7),
    token: str = Form(""),
):
    if ADMIN_TOKEN and token != ADMIN_TOKEN:
        raise HTTPException(403, "Invalid admin token")
    slug = await publish_document(doc_id.strip(), password or None, expiry_days)
    share_url = f"{BASE_URL}/s/{slug}"
    return templates.TemplateResponse(
        "created.html", {"request": request, "share_url": share_url, "slug": slug}
    )


@app.get("/s/{slug}", response_class=HTMLResponse)
async def view_share(request: Request, slug: str, pw: str = ""):
    conn = get_db()
    row = conn.execute("SELECT * FROM shares WHERE slug = ?", (slug,)).fetchone()
    conn.close()

    if not row or row["revoked"]:
        raise HTTPException(404, "This link doesn't exist or has been revoked.")

    if row["expires_at"] and datetime.utcnow() > datetime.fromisoformat(row["expires_at"]):
        raise HTTPException(410, "This link has expired.")

    if row["password_hash"]:
        if hash_password(pw) != row["password_hash"]:
            return templates.TemplateResponse(
                "password.html", {"request": request, "slug": slug, "error": bool(pw)}
            )

    return templates.TemplateResponse(
        "share.html",
        {"request": request, "title": row["title"], "content": row["html_content"], "slug": slug},
    )


@app.get("/s/{slug}/pdf/{filename}")
async def serve_pdf(slug: str, filename: str):
    file_path = ASSETS_ROOT / slug / filename
    if not file_path.exists():
        raise HTTPException(404, "Asset not found")
    return FileResponse(file_path, media_type="application/pdf")


@app.get("/", response_class=HTMLResponse)
async def root():
    return "<h3>SiYuan Notes Share is running.</h3><p>Use /new?token=YOUR_ADMIN_TOKEN to publish a note.</p>"
