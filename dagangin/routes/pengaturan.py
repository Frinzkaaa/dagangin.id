"""Route pengaturan toko, pembayaran, struk, & ganti password akun."""

from __future__ import annotations

from flask import Flask, flash, redirect, render_template, request, session, url_for

from dagangin.db import ALL_PAYMENT_METHODS, DatabaseError
from dagangin.routes import get_app_settings, get_db, login_required
from dagangin.services import midtrans_config


def register(app: Flask) -> None:
    @app.get("/pengaturan")
    @login_required("settings")
    def pengaturan():
        settings = get_app_settings()
        db_ok, db_msg = get_db().test_connection()
        return render_template(
            "pengaturan.html",
            settings=settings,
            all_payment_methods=ALL_PAYMENT_METHODS,
            midtrans=midtrans_config(),
            db_ok=db_ok,
            db_msg=db_msg,
        )

    @app.post("/pengaturan/simpan")
    @login_required("settings")
    def pengaturan_simpan():
        selected_payments = [
            p for p in request.form.getlist("enabled_payments") if p in ALL_PAYMENT_METHODS
        ] or ["Tunai"]

        updates = {
            "store_name": request.form.get("store_name", "").strip() or "DAGANGIN F&B POS",
            "store_address": request.form.get("store_address", "").strip(),
            "store_phone": request.form.get("store_phone", "").strip(),
            "store_tagline": request.form.get("store_tagline", "").strip(),
            "tax_enabled": "1" if request.form.get("tax_enabled") == "1" else "0",
            "tax_percent": request.form.get("tax_percent", "10").strip() or "10",
            "enabled_payments": ",".join(selected_payments),
            "receipt_footer": request.form.get("receipt_footer", "").strip(),
            "receipt_show_cashier": "1" if request.form.get("receipt_show_cashier") == "1" else "0",
            "receipt_show_customer": "1" if request.form.get("receipt_show_customer") == "1" else "0",
            "low_stock_threshold": request.form.get("low_stock_threshold", "10").strip() or "10",
            "default_lang": request.form.get("default_lang", "id").strip() or "id",
        }
        try:
            saved = get_db().save_settings(updates)
            session["lang"] = saved["default_lang"]
            flash("Pengaturan toko berhasil disimpan.", "success")
        except Exception as exc:
            flash(f"Gagal menyimpan pengaturan: {exc}", "error")
        return redirect(url_for("pengaturan"))

    @app.post("/pengaturan/password")
    @login_required()
    def pengaturan_password():
        old_pw = request.form.get("old_password", "")
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")
        if new_pw != confirm_pw:
            flash("Konfirmasi password baru tidak cocok.", "error")
            return redirect(url_for("pengaturan"))
        try:
            get_db().change_own_password(session["user"]["id"], old_pw, new_pw)
            flash("Password akun Anda berhasil diperbarui.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Gagal mengubah password: {exc}", "error")
        return redirect(url_for("pengaturan"))
