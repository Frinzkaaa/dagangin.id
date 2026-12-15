"""Helper bersama dan registrasi semua route Flask per domain."""

from __future__ import annotations

from datetime import date, datetime
from functools import wraps
from typing import Callable

from flask import Flask, current_app, g, jsonify, redirect, request, session, url_for

from dagangin.db import Database, normalize_settings, parse_permissions


def get_db() -> Database:
    return current_app.config["DB"]


def get_app_settings() -> dict:
    cached = getattr(g, "app_settings", None)
    if cached is not None:
        return cached
    db = get_db()
    settings = db.get_settings() if hasattr(db, "get_settings") else normalize_settings()
    g.app_settings = settings
    return settings


def role_home(user: dict) -> str:
    perms = parse_permissions(user.get("permissions"), user.get("role", "kasir"))
    route_by_perm = {
        "kasir": "kasir",
        "laporan": "laporan",
        "produk": "produk",
        "pelanggan": "pelanggan",
        "pesanan": "pesanan",
        "reports": "reports",
        "karyawan": "karyawan",
        "settings": "pengaturan",
    }
    for perm in perms:
        if perm in route_by_perm:
            return url_for(route_by_perm[perm])
    return url_for("kasir")


def login_required(perm: str | None = None) -> Callable:
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = session.get("user")
            if not user:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Sesi habis, silakan login ulang."}), 401
                return redirect(url_for("login"))
            if perm:
                perms = parse_permissions(user.get("permissions"), user.get("role", "kasir"))
                allowed = (perm in perms) or (perm == "admin" and user.get("role") == "admin")
                if not allowed:
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "Akses ditolak."}), 403
                    return redirect(role_home(user))
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def parse_date_arg(raw: str | None) -> date:
    if not raw:
        return date.today()
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return date.today()


def parse_period_arg(raw: str | None) -> str:
    val = (raw or "day").strip()
    return val if val in ("day", "7d", "1m", "1y") else "day"


def register_routes(app: Flask) -> None:
    from dagangin.routes import (
        auth,
        karyawan,
        kasir,
        laporan,
        pelanggan,
        pengaturan,
        pesanan,
        produk,
    )

    for module in (auth, kasir, produk, pelanggan, pesanan, laporan, karyawan, pengaturan):
        module.register(app)
