"""Penanganan upload foto produk (disk lokal atau data URI pada mode cloud Vercel)."""

from __future__ import annotations

import base64
from pathlib import Path
import uuid

from dagangin.config import ALLOWED_IMAGE_EXTS, IS_VERCEL, MIME_BY_EXT, UPLOAD_DIR


def save_product_photo(file_storage) -> str | None:
    if not file_storage or not file_storage.filename:
        return None
    ext = Path(file_storage.filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError("Format foto harus PNG, JPG, WEBP, atau GIF.")
    if IS_VERCEL:
        raw = file_storage.read()
        if len(raw) > 1_500_000:
            raise ValueError("Ukuran foto maksimal 1.5 MB pada mode cloud.")
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:{MIME_BY_EXT[ext]};base64,{b64}"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    file_storage.save(UPLOAD_DIR / filename)
    return f"/static/uploads/products/{filename}"
