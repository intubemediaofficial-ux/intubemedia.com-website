import os
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.auth import get_current_admin
from app.database import DB_PATH

router = APIRouter()

UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR") or Path(DB_PATH).parent / "uploads")
MAX_UPLOAD_BYTES = 6 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
SAFE_FILENAME = re.compile(r"^[a-f0-9]{24}\.(?:jpg|png|webp|gif)$")


def _matches_content_type(head: bytes, content_type: str) -> bool:
    if content_type == "image/jpeg":
        return head.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if content_type == "image/webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


@router.post("/api/uploads")
async def upload_image(file: UploadFile = File(...), admin=Depends(get_current_admin)):
    content_type = file.content_type or ""
    extension = ALLOWED_TYPES.get(content_type)
    if not extension:
        raise HTTPException(status_code=400, detail="Only JPG, PNG, WEBP or GIF images are allowed")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Image must be 6 MB or smaller")
    if not _matches_content_type(data[:16], content_type):
        raise HTTPException(status_code=400, detail="File is not a valid image")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(12)}{extension}"
    (UPLOAD_DIR / name).write_bytes(data)
    return {"path": f"/uploads/{name}"}


@router.get("/uploads/{name}")
async def get_upload(name: str):
    if not SAFE_FILENAME.match(name):
        raise HTTPException(status_code=404, detail="Not found")
    path = (UPLOAD_DIR / name).resolve()
    if path.parent != UPLOAD_DIR.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        path,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
