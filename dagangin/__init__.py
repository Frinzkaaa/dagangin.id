"""App factory Flask untuk POS Dagangin (Desktop pywebview & Web Vercel)."""

from __future__ import annotations

import hashlib
import os
import secrets

from flask import Flask, request, session

from dagangin.config import STATIC_DIR, TEMPLATES_DIR
from dagangin.db import Database, parse_permissions
from dagangin.i18n import get_translations
from dagangin.logic import format_rupiah
from dagangin.routes import get_app_settings, register_routes


def _compute_asset_version() -> str:
    css_file = STATIC_DIR / "css" / "app.css"
    if css_file.exists():
        return hashlib.sha1(css_file.read_bytes()).hexdigest()[:8]
    return "1"


def create_app(db: Database | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(TEMPLATES_DIR),
        static_folder=str(STATIC_DIR),
    )
    app.secret_key = os.getenv("FLASK_SECRET_KEY", secrets.token_hex(32))
    app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
    # Cache aset statis 1 tahun (karena sudah memakai query cache-busting ?v=...).
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 31_536_000

    database = db or Database()
    app.config["DB"] = database
    asset_v = _compute_asset_version()

    @app.before_request
    def _ensure_db_ready() -> None:
        # Lewati pengecekan DB untuk file statis (CSS, logo, gambar) agar nol latensi DB.
        if request.endpoint == "static" or request.path.startswith("/static/"):
            return
        if not hasattr(database, "ensure_migrations") or getattr(database, "_schema_ready", False):
            return
        try:
            database.ensure_migrations()
        except Exception:
            pass

    app.jinja_env.filters["rupiah"] = format_rupiah

    @app.context_processor
    def inject_globals() -> dict:
        user = session.get("user")
        app_settings = get_app_settings()
        lang, t = get_translations(session.get("lang") or app_settings["default_lang"])
        initials = ""
        perms: list[str] = []
        if user:
            if user.get("full_name"):
                parts = user["full_name"].strip().split()
                initials = "".join(p[0].upper() for p in parts[:2])
            perms = parse_permissions(user.get("permissions"), user.get("role", "kasir"))
        return {
            "current_user": user,
            "user_initials": initials or "U",
            "user_perms": perms,
            "app_settings": app_settings,
            "store_name": app_settings["store_name"],
            "lang": lang,
            "t": t,
            "asset_v": asset_v,
        }

    register_routes(app)
    return app
