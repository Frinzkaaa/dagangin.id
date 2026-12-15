"""Aplikasi web Flask untuk POS desktop Dagangin (dibungkus pywebview)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import wraps
import os
import secrets
from typing import Callable
import uuid

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from database import Database, DatabaseError
from logic import calculate_totals, format_rupiah, parse_rupiah, round_rupiah
from midtrans import MidtransError, create_snap_token, midtrans_config
from struk import (
    render_receipt_text,
    save_daily_report_csv,
    save_daily_report_docx,
    save_daily_report_pdf,
    save_receipt_docx,
    save_receipt_pdf,
)


def create_app(db: Database | None = None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.getenv("FLASK_SECRET_KEY", secrets.token_hex(32))
    database = db or Database()
    app.config["DB"] = database

    app.jinja_env.filters["rupiah"] = format_rupiah

    @app.context_processor
    def inject_globals() -> dict:
        return {
            "current_user": session.get("user"),
            "store_name": os.getenv("STORE_NAME", "DAGANGIN"),
        }

    def role_home(_role: str) -> str:
        return url_for("kasir")

    def login_required(role: str | None = None) -> Callable:
        def decorator(fn: Callable) -> Callable:
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = session.get("user")
                if not user:
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "Sesi habis, silakan login ulang."}), 401
                    return redirect(url_for("login"))
                if role == "admin" and user["role"] != "admin":
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "Akses ditolak."}), 403
                    return redirect(role_home(user["role"]))
                return fn(*args, **kwargs)

            return wrapper

        return decorator

    # --- Autentikasi ---

    @app.get("/")
    def index():
        user = session.get("user")
        return redirect(role_home(user["role"]) if user else url_for("login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if session.get("user"):
            return redirect(role_home(session["user"]["role"]))

        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not username or not password:
                error = "Username dan password wajib diisi."
            else:
                try:
                    user = database.authenticate_user(username, password)
                except Exception as exc:
                    error = f"Tidak dapat terhubung ke PostgreSQL: {exc}"
                    user = None
                else:
                    if user:
                        session["user"] = user
                        return redirect(role_home(user["role"]))
                    error = "Username atau password salah."

        db_ok, db_msg = database.test_connection()
        return render_template("login.html", error=error, db_ok=db_ok, db_msg=db_msg)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # --- Kasir ---

    @app.get("/kasir")
    @login_required()
    def kasir():
        products = database.list_products()
        categories = database.list_categories()
        serialized = [
            {
                "id": p["id"],
                "sku": p["sku"],
                "name": p["name"],
                "category": p["category"],
                "price": int(p["price"]),
                "stock": int(p["stock"]),
            }
            for p in products
        ]
        return render_template(
            "kasir.html",
            products=serialized,
            categories=categories,
            midtrans=midtrans_config(),
        )

    @app.post("/api/midtrans/token")
    @login_required()
    def api_midtrans_token():
        payload = request.get_json(silent=True) or {}
        raw_items = payload.get("items") or []
        customer_name = str(payload.get("customer_name") or "Pelanggan")
        if not raw_items:
            return jsonify({"error": "Keranjang transaksi tidak boleh kosong."}), 400

        prepared = []
        for entry in raw_items:
            pid, qty = int(entry["product_id"]), int(entry["quantity"])
            if qty <= 0:
                return jsonify({"error": "Jumlah item harus lebih dari 0."}), 400
            prod = database.get_product(pid)
            if not prod or not prod["is_active"]:
                return jsonify({"error": f"Produk ID {pid} tidak tersedia."}), 400
            if int(prod["stock"]) < qty:
                return jsonify({"error": f"Stok '{prod['name']}' tidak cukup (sisa {prod['stock']})."}), 400
            unit_price = round_rupiah(prod["price"])
            prepared.append(
                {
                    "sku": prod["sku"],
                    "product_name": prod["name"],
                    "unit_price": unit_price,
                    "quantity": qty,
                    "line_total": round_rupiah(unit_price * qty),
                }
            )

        _, tax_amount, total = calculate_totals(i["line_total"] for i in prepared)
        order_id = f"DGN-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
        try:
            snap = create_snap_token(order_id, prepared, tax_amount, total, customer_name)
        except MidtransError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(snap)

    @app.post("/api/checkout")
    @login_required()
    def api_checkout():
        payload = request.get_json(silent=True) or {}
        items = payload.get("items") or []
        raw_cash = str(payload.get("cash_received", "")).strip()

        try:
            cash = parse_rupiah(raw_cash)
            tx = database.create_transaction(session["user"]["id"], items, cash)
        except (ValueError, DatabaseError) as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Gagal menyimpan transaksi: {exc}"}), 500

        pdf_path = save_receipt_pdf(tx)
        updated_stocks = {
            p["id"]: int(p["stock"]) for p in database.list_products()
        }
        return jsonify(
            {
                "id": tx["id"],
                "invoice_number": tx["invoice_number"],
                "receipt_text": render_receipt_text(tx),
                "pdf_name": pdf_path.name,
                "pdf_url": url_for("download_receipt", tx_id=tx["id"], ext="pdf"),
                "docx_url": url_for("download_receipt", tx_id=tx["id"], ext="docx"),
                "stocks": updated_stocks,
            }
        )

    # --- Kelola Produk (Admin) ---

    @app.get("/produk")
    @login_required("admin")
    def produk():
        search = request.args.get("q", "").strip()
        category = request.args.get("category", "Semua").strip() or "Semua"

        all_products = database.list_products()
        filtered = database.list_products(search=search, category=category)
        categories = database.list_categories()
        stats = {
            "total": len(all_products),
            "low": sum(1 for p in all_products if 0 < int(p["stock"]) <= 5),
            "empty": sum(1 for p in all_products if int(p["stock"]) == 0),
        }
        return render_template(
            "produk.html",
            products=filtered,
            categories=categories,
            selected_category=category,
            search=search,
            stats=stats,
        )

    @app.post("/produk/simpan")
    @login_required("admin")
    def produk_simpan():
        product_id = request.form.get("product_id", "").strip()
        sku = request.form.get("sku", "").strip()
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip() or "Umum"
        raw_price = request.form.get("price", "").strip()
        raw_stock = request.form.get("stock", "").strip()

        try:
            price = parse_rupiah(raw_price)
            if not raw_stock.isdigit():
                raise ValueError("Stok harus berupa angka bulat 0 atau lebih.")
            stock = int(raw_stock)

            if product_id:
                database.update_product(int(product_id), sku, name, category, price, stock)
                flash(f"Produk '{name}' berhasil diperbarui.", "success")
            else:
                database.create_product(sku, name, category, price, stock)
                flash(f"Produk '{name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")

        return redirect(url_for("produk"))

    @app.post("/produk/<int:product_id>/hapus")
    @login_required("admin")
    def produk_hapus(product_id: int):
        try:
            mode = database.delete_product(product_id)
            if mode == "archived":
                flash("Produk pernah masuk transaksi, sehingga diarsipkan agar histori laporan tetap utuh.", "info")
            else:
                flash("Produk berhasil dihapus.", "success")
        except Exception as exc:
            flash(f"Gagal menghapus produk: {exc}", "error")
        return redirect(url_for("produk"))

    # --- Laporan Harian (Admin) ---

    def _parse_date(raw: str | None) -> date:
        if not raw:
            return date.today()
        try:
            return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
        except ValueError:
            return date.today()

    @app.get("/laporan")
    @login_required("admin")
    def laporan():
        selected = _parse_date(request.args.get("date"))
        report = database.get_daily_report(selected)
        return render_template(
            "laporan.html",
            report=report,
            selected_date=selected.strftime("%Y-%m-%d"),
            prev_date=(selected - timedelta(days=1)).strftime("%Y-%m-%d"),
            next_date=(selected + timedelta(days=1)).strftime("%Y-%m-%d"),
            today_date=date.today().strftime("%Y-%m-%d"),
        )

    @app.get("/laporan/ekspor.<ext>")
    @login_required("admin")
    def laporan_ekspor(ext: str):
        exporters = {
            "pdf": save_daily_report_pdf,
            "csv": save_daily_report_csv,
            "docx": save_daily_report_docx,
        }
        if ext not in exporters:
            return "Format tidak didukung.", 400
        selected = _parse_date(request.args.get("date"))
        report = database.get_daily_report(selected)
        path = exporters[ext](report)
        return send_file(path, as_attachment=True, download_name=path.name)

    # --- Struk (Pratinjau & Unduh PDF / DOCX) ---

    @app.get("/api/transaksi/<int:tx_id>/struk")
    @login_required()
    def api_receipt(tx_id: int):
        tx = database.get_transaction_detail(tx_id)
        if not tx:
            return jsonify({"error": "Transaksi tidak ditemukan."}), 404
        return jsonify(
            {
                "invoice_number": tx["invoice_number"],
                "receipt_text": render_receipt_text(tx),
                "pdf_url": url_for("download_receipt", tx_id=tx_id, ext="pdf"),
                "docx_url": url_for("download_receipt", tx_id=tx_id, ext="docx"),
            }
        )

    @app.get("/struk/<int:tx_id>.<ext>")
    @login_required()
    def download_receipt(tx_id: int, ext: str):
        if ext not in ("pdf", "docx"):
            return "Format tidak didukung.", 400
        tx = database.get_transaction_detail(tx_id)
        if not tx:
            return "Transaksi tidak ditemukan.", 404
        path = save_receipt_pdf(tx) if ext == "pdf" else save_receipt_docx(tx)
        return send_file(path, as_attachment=True, download_name=path.name)

    return app
