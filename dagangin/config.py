"""Konfigurasi path dan konstanta lingkungan untuk Dagangin."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"
SCHEMA_PATH = BASE_DIR / "sql" / "schema.sql"

IS_VERCEL = bool(os.getenv("VERCEL"))
OUTPUT_BASE = Path("/tmp/dagangin") if IS_VERCEL else BASE_DIR
RECEIPTS_DIR = OUTPUT_BASE / "receipts"
REPORTS_DIR = OUTPUT_BASE / "reports"
UPLOAD_DIR = STATIC_DIR / "uploads" / "products"

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
