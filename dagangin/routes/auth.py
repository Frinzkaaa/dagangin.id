"""Route autentikasi, landing redirect, & ganti bahasa."""

from __future__ import annotations

from flask import Flask, redirect, render_template, request, session, url_for

from dagangin.i18n import SUPPORTED_LANGS
from dagangin.routes import get_db, role_home


def register(app: Flask) -> None:
    @app.get("/lang/<code>")
    def set_language(code: str):
        if code in SUPPORTED_LANGS:
            session["lang"] = code
        return redirect(request.referrer or url_for("index"))

    @app.get("/")
    def index():
        user = session.get("user")
        return redirect(role_home(user) if user else url_for("login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if session.get("user"):
            return redirect(role_home(session["user"]))

        db = get_db()
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not username or not password:
                error = "Username dan password wajib diisi."
            else:
                try:
                    user = db.authenticate_user(username, password)
                except Exception as exc:
                    error = f"Tidak dapat terhubung ke PostgreSQL: {exc}"
                    user = None
                else:
                    if user:
                        session["user"] = user
                        return redirect(role_home(user))
                    error = "Username/password salah atau akun sedang dinonaktifkan."

        # Jika migrasi & koneksi sudah aktif saat request ini, hindari ping ganda.
        if getattr(db, "_schema_ready", False) and error is None:
            db_ok, db_msg = True, ""
        else:
            db_ok, db_msg = db.test_connection()
        return render_template("login.html", error=error, db_ok=db_ok, db_msg=db_msg)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))
