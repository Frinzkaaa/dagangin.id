"""Aplikasi web Flask untuk POS desktop Dagangin (dibungkus pywebview)."""

from __future__ import annotations

import base64
from datetime import date, datetime, timedelta
from functools import wraps
import os
from pathlib import Path
import secrets
from typing import Callable
import uuid

from flask import Flask
from flask import (
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

# Top-level Flask instance untuk deteksi otomatis Vercel
app = Flask(__name__)

from database import (
    ALL_PAYMENT_METHODS,
    ALL_PERMISSIONS,
    ROLE_DEFAULT_PERMISSIONS,
    Database,
    DatabaseError,
    normalize_settings,
    parse_permissions,
)
from i18n import SUPPORTED_LANGS, get_translations
from logic import (
    calculate_totals,
    evaluate_member_progress,
    format_rupiah,
    parse_rupiah,
    round_rupiah,
)
from midtrans import MidtransError, create_snap_token, midtrans_config
from struk import (
    render_receipt_text,
    save_daily_report_csv,
    save_daily_report_docx,
    save_daily_report_pdf,
    save_full_report_csv,
    save_full_report_docx,
    save_full_report_pdf,
    save_receipt_docx,
    save_receipt_pdf,
)


BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "static" / "uploads" / "products"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _save_product_photo(file_storage) -> str | None:
    if not file_storage or not file_storage.filename:
        return None
    ext = Path(file_storage.filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError("Format foto harus PNG, JPG, WEBP, atau GIF.")
    if os.getenv("VERCEL"):
        raw = file_storage.read()
        if len(raw) > 1_500_000:
            raise ValueError("Ukuran foto maksimal 1.5 MB pada mode cloud.")
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:{MIME_BY_EXT[ext]};base64,{b64}"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    file_storage.save(UPLOAD_DIR / filename)
    return f"/static/uploads/products/{filename}"


def _configure_app(app: Flask, db: Database | None = None) -> Flask:
    app.secret_key = os.getenv("FLASK_SECRET_KEY", secrets.token_hex(32))
    app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
    database = db or Database()
    app.config["DB"] = database
    migrated = False

    @app.before_request
    def _ensure_db_ready() -> None:
        nonlocal migrated
        if migrated or not hasattr(database, "ensure_migrations"):
            return
        try:
            database.ensure_migrations()
            migrated = True
        except Exception:
            pass

    app.jinja_env.filters["rupiah"] = format_rupiah

    def _settings() -> dict:
        if hasattr(database, "get_settings"):
            return database.get_settings()
        return normalize_settings()

    @app.context_processor
    def inject_globals() -> dict:
        user = session.get("user")
        app_settings = _settings()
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
        }

    @app.get("/lang/<code>")
    def set_language(code: str):
        if code in SUPPORTED_LANGS:
            session["lang"] = code
        return redirect(request.referrer or url_for("index"))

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
        }
        for p in perms:
            if p in route_by_perm:
                return url_for(route_by_perm[p])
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

    # --- Autentikasi ---

    @app.get("/")
    def index():
        user = session.get("user")
        return redirect(role_home(user) if user else url_for("login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if session.get("user"):
            return redirect(role_home(session["user"]))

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
                        return redirect(role_home(user))
                    error = "Username/password salah atau akun sedang dinonaktifkan."

        db_ok, db_msg = database.test_connection()
        return render_template("login.html", error=error, db_ok=db_ok, db_msg=db_msg)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # --- Kasir ---

    @app.get("/kasir")
    @login_required("kasir")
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
                "image_path": p.get("image_path") or "",
            }
            for p in products
        ]
        selected_customer = None
        sel_id = session.get("selected_customer_id")
        if sel_id:
            selected_customer = database.get_customer(int(sel_id))
            if selected_customer:
                selected_customer["progress"] = evaluate_member_progress(
                    selected_customer["total_spent"],
                    selected_customer["rewards_claimed"],
                )
            else:
                session.pop("selected_customer_id", None)

        return render_template(
            "kasir.html",
            products=serialized,
            categories=categories,
            midtrans=midtrans_config(),
            selected_customer=selected_customer,
        )

    @app.post("/api/midtrans/token")
    @login_required("kasir")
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

        settings = _settings()
        _, tax_amount, total = calculate_totals(
            (i["line_total"] for i in prepared), settings["tax_rate"]
        )
        order_id = f"DGN-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
        try:
            snap = create_snap_token(order_id, prepared, tax_amount, total, customer_name)
        except MidtransError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(snap)

    @app.post("/api/checkout")
    @login_required("kasir")
    def api_checkout():
        payload = request.get_json(silent=True) or {}
        items = payload.get("items") or []
        raw_cash = str(payload.get("cash_received", "")).strip()
        raw_customer_id = payload.get("customer_id")
        customer_id = int(raw_customer_id) if raw_customer_id else None

        customer_name = str(payload.get("customer_name") or "").strip()
        table_number = str(payload.get("table_number") or "").strip()
        order_type = str(payload.get("order_type") or "Dine In").strip()
        payment_method = str(payload.get("payment_method") or "Tunai").strip()
        note = str(payload.get("note") or "").strip()

        settings = _settings()
        try:
            cash = parse_rupiah(raw_cash)
            tx = database.create_transaction(
                session["user"]["id"],
                items,
                cash,
                tax_rate=settings["tax_rate"],
                customer_id=customer_id,
                customer_name=customer_name,
                table_number=table_number,
                order_type=order_type,
                payment_method=payment_method,
                note=note,
            )
        except (ValueError, DatabaseError) as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Gagal menyimpan transaksi: {exc}"}), 500

        session.pop("selected_customer_id", None)
        pdf_path = save_receipt_pdf(tx, settings=settings)
        updated_stocks = {
            p["id"]: int(p["stock"]) for p in database.list_products()
        }
        return jsonify(
            {
                "id": tx["id"],
                "invoice_number": tx["invoice_number"],
                "receipt_text": render_receipt_text(tx, settings=settings),
                "pdf_name": pdf_path.name,
                "pdf_url": url_for("download_receipt", tx_id=tx["id"], ext="pdf"),
                "docx_url": url_for("download_receipt", tx_id=tx["id"], ext="docx"),
                "stocks": updated_stocks,
            }
        )

    # --- Kelola Produk (Admin) ---

    @app.get("/produk")
    @login_required("produk")
    def produk():
        search = request.args.get("q", "").strip()
        category = request.args.get("category", "Semua").strip() or "Semua"
        status_filter = request.args.get("status", "Semua").strip() or "Semua"

        low_limit = _settings()["low_stock_threshold"]
        all_products = database.list_products()
        filtered = database.list_products(search=search, category=category)
        if status_filter == "in_stock":
            filtered = [p for p in filtered if int(p["stock"]) > low_limit]
        elif status_filter == "low_stock":
            filtered = [p for p in filtered if 0 < int(p["stock"]) <= low_limit]
        elif status_filter == "out_of_stock":
            filtered = [p for p in filtered if int(p["stock"]) == 0]

        categories = database.list_categories()
        cat_counts: dict[str, int] = {}
        for p in all_products:
            cat_counts[p["category"]] = cat_counts.get(p["category"], 0) + 1
        category_summary = [{"name": k, "count": v} for k, v in sorted(cat_counts.items())]

        stock_alerts = sorted(
            [p for p in all_products if int(p["stock"]) <= low_limit],
            key=lambda p: int(p["stock"]),
        )[:5]

        stats = {
            "total": len(all_products),
            "total_stock": sum(int(p["stock"]) for p in all_products),
            "low": sum(1 for p in all_products if 0 < int(p["stock"]) <= low_limit),
            "empty": sum(1 for p in all_products if int(p["stock"]) == 0),
        }
        return render_template(
            "produk.html",
            products=filtered,
            total_all=len(all_products),
            categories=categories,
            category_summary=category_summary,
            stock_alerts=stock_alerts,
            low_threshold=low_limit,
            selected_category=category,
            selected_status=status_filter,
            search=search,
            stats=stats,
        )

    @app.post("/produk/simpan")
    @login_required("produk")
    def produk_simpan():
        product_id = request.form.get("product_id", "").strip()
        sku = request.form.get("sku", "").strip()
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip() or "Umum"
        raw_price = request.form.get("price", "").strip()
        raw_stock = request.form.get("stock", "").strip()
        remove_photo = request.form.get("remove_photo") == "1"

        try:
            price = parse_rupiah(raw_price)
            if not raw_stock.isdigit():
                raise ValueError("Stok harus berupa angka bulat 0 atau lebih.")
            stock = int(raw_stock)
            uploaded_path = _save_product_photo(request.files.get("photo"))

            if product_id:
                new_image = uploaded_path if uploaded_path else ("" if remove_photo else None)
                database.update_product(
                    int(product_id), sku, name, category, price, stock, image_path=new_image
                )
                flash(f"Produk '{name}' berhasil diperbarui.", "success")
            else:
                database.create_product(
                    sku, name, category, price, stock, image_path=uploaded_path or ""
                )
                flash(f"Produk '{name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")

        return redirect(url_for("produk"))

    @app.post("/produk/<int:product_id>/hapus")
    @login_required("produk")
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

    # --- Pelanggan / Member ---

    @app.get("/pelanggan")
    @login_required("pelanggan")
    def pelanggan():
        search = request.args.get("q", "").strip()
        tier_filter = request.args.get("tier", "all").strip() or "all"
        raw_customers = database.list_customers(search=search)

        enriched = []
        for cust in raw_customers:
            prog = evaluate_member_progress(cust["total_spent"], cust["rewards_claimed"])
            parts = cust["name"].strip().split()
            cust["initials"] = "".join(p[0].upper() for p in parts[:2]) or "M"
            cust["progress"] = prog
            if tier_filter == "reward" and prog["rewards_available"] <= 0:
                continue
            if tier_filter in ("500000", "1000000", "3000000", "5000000", "max") and prog["group_key"] != tier_filter:
                continue
            enriched.append(cust)

        group_order = ["500000", "1000000", "3000000", "5000000", "max"]
        grouped: list[dict] = []
        for key in group_order:
            members = [c for c in enriched if c["progress"]["group_key"] == key]
            if members:
                grouped.append({"key": key, "members": members})

        return render_template(
            "pelanggan.html",
            grouped=grouped,
            total_members=len(raw_customers),
            search=search,
            tier_filter=tier_filter,
            selected_customer_id=session.get("selected_customer_id"),
        )

    @app.post("/pelanggan/simpan")
    @login_required("pelanggan")
    def pelanggan_simpan():
        customer_id = request.form.get("customer_id", "").strip()
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        try:
            if customer_id:
                database.update_customer(int(customer_id), name, phone)
                flash(f"Member '{name}' berhasil diperbarui.", "success")
            else:
                database.create_customer(name, phone)
                flash(f"Member '{name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")
        return redirect(url_for("pelanggan"))

    @app.post("/pelanggan/<int:customer_id>/hapus")
    @login_required("pelanggan")
    def pelanggan_hapus(customer_id: int):
        try:
            database.delete_customer(customer_id)
            if session.get("selected_customer_id") == customer_id:
                session.pop("selected_customer_id", None)
            flash("Member berhasil dihapus.", "success")
        except Exception as exc:
            flash(f"Gagal menghapus member: {exc}", "error")
        return redirect(url_for("pelanggan"))

    @app.post("/pelanggan/<int:customer_id>/klaim")
    @login_required("pelanggan")
    def pelanggan_klaim(customer_id: int):
        try:
            cust = database.claim_customer_reward(customer_id)
            flash(
                f"Reward Free 1 Kopi & 1 Makanan untuk '{cust['name']}' berhasil diklaim.",
                "success",
            )
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Gagal mengklaim reward: {exc}", "error")
        return redirect(url_for("pelanggan"))

    @app.post("/pelanggan/<int:customer_id>/pilih")
    @login_required()
    def pelanggan_pilih(customer_id: int):
        cust = database.get_customer(customer_id)
        if not cust:
            flash("Member tidak ditemukan.", "error")
            return redirect(url_for("pelanggan"))
        session["selected_customer_id"] = customer_id
        return redirect(url_for("kasir"))

    @app.post("/pelanggan/batal-pilih")
    @login_required()
    def pelanggan_batal_pilih():
        session.pop("selected_customer_id", None)
        return redirect(url_for("kasir"))

    # --- Monitoring Pesanan (Orders) ---

    @app.get("/pesanan")
    @login_required("pesanan")
    def pesanan():
        status_filter = request.args.get("status", "all").strip() or "all"
        if status_filter not in ("all", "in_progress", "completed", "cancelled"):
            status_filter = "all"
        search = request.args.get("q", "").strip()
        orders = database.list_orders(status=status_filter, search=search)
        counts = database.count_orders_by_status()
        return render_template(
            "pesanan.html",
            orders=orders,
            counts=counts,
            status_filter=status_filter,
            search=search,
        )

    @app.post("/pesanan/<int:tx_id>/status")
    @login_required("pesanan")
    def pesanan_update_status(tx_id: int):
        new_status = request.form.get("status", "").strip()
        current_filter = request.form.get("current_filter", "all").strip() or "all"
        try:
            updated = database.update_order_status(tx_id, new_status)
            if new_status == "completed":
                flash(f"Pesanan #{updated['invoice_number']} ditandai selesai.", "success")
            elif new_status == "cancelled":
                flash(f"Pesanan #{updated['invoice_number']} dibatalkan & stok dikembalikan.", "info")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Gagal memperbarui status pesanan: {exc}", "error")
        return redirect(url_for("pesanan", status=current_filter))

    # --- Laporan Penjualan ---

    def _parse_date(raw: str | None) -> date:
        if not raw:
            return date.today()
        try:
            return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
        except ValueError:
            return date.today()

    def _parse_period(raw: str | None) -> str:
        val = (raw or "day").strip()
        return val if val in ("day", "7d", "1m", "1y") else "day"

    @app.get("/laporan")
    @login_required("laporan")
    def laporan():
        selected = _parse_date(request.args.get("date"))
        period = _parse_period(request.args.get("period"))
        report = database.get_sales_report(period, selected)
        tx_count = report["transaction_count"]
        avg_order = int(report["total_revenue"] / tx_count) if tx_count else 0
        series = report["series"]
        max_rev = max((pt["revenue"] for pt in series), default=0)
        max_qty = max((int(p["qty_sold"]) for p in report["top_products"]), default=1)
        return render_template(
            "laporan.html",
            report=report,
            period=period,
            series=series,
            max_rev=max_rev,
            max_qty=max_qty,
            avg_order=avg_order,
            selected_date=selected.strftime("%Y-%m-%d"),
            prev_date=(selected - timedelta(days=1)).strftime("%Y-%m-%d"),
            next_date=(selected + timedelta(days=1)).strftime("%Y-%m-%d"),
            today_date=date.today().strftime("%Y-%m-%d"),
        )

    @app.get("/reports")
    @login_required("reports")
    def reports():
        selected = _parse_date(request.args.get("date"))
        period = _parse_period(request.args.get("period"))
        active_tab = request.args.get("tab", "sales").strip() or "sales"
        if active_tab not in ("sales", "inventory", "orders", "cashiers", "members"):
            active_tab = "sales"
        data = database.get_comprehensive_report(period, selected)
        return render_template(
            "reports.html",
            data=data,
            period=period,
            active_tab=active_tab,
            selected_date=selected.strftime("%Y-%m-%d"),
            prev_date=(selected - timedelta(days=1)).strftime("%Y-%m-%d"),
            next_date=(selected + timedelta(days=1)).strftime("%Y-%m-%d"),
            today_date=date.today().strftime("%Y-%m-%d"),
        )

    @app.get("/reports/ekspor.<ext>")
    @login_required("reports")
    def reports_ekspor(ext: str):
        exporters = {
            "pdf": save_full_report_pdf,
            "csv": save_full_report_csv,
            "docx": save_full_report_docx,
        }
        if ext not in exporters:
            return "Format tidak didukung.", 400
        selected = _parse_date(request.args.get("date"))
        period = _parse_period(request.args.get("period"))
        data = database.get_comprehensive_report(period, selected)
        path = exporters[ext](data)
        return send_file(path, as_attachment=True, download_name=path.name)

    # --- Kelola Karyawan & Hak Akses ---

    @app.get("/karyawan")
    @login_required("karyawan")
    def karyawan():
        search = request.args.get("q", "").strip()
        role_filter = request.args.get("role", "all").strip() or "all"
        all_users = database.list_users()
        filtered = database.list_users(search=search, role=role_filter)
        for u in filtered:
            parts = u["full_name"].strip().split()
            u["initials"] = "".join(p[0].upper() for p in parts[:2]) or "U"

        stats = {
            "total": len(all_users),
            "active": sum(1 for u in all_users if u["is_active"]),
            "admin_manager": sum(1 for u in all_users if u["role"] in ("admin", "manager")),
            "kasir": sum(1 for u in all_users if u["role"] == "kasir"),
        }
        return render_template(
            "karyawan.html",
            employees=filtered,
            stats=stats,
            search=search,
            role_filter=role_filter,
            all_permissions=ALL_PERMISSIONS,
            role_defaults={k: list(v) for k, v in ROLE_DEFAULT_PERMISSIONS.items()},
        )

    @app.post("/karyawan/simpan")
    @login_required("karyawan")
    def karyawan_simpan():
        user_id = request.form.get("user_id", "").strip()
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "kasir").strip()
        selected_perms = request.form.getlist("permissions")
        is_active = request.form.get("is_active", "1") == "1"

        try:
            if user_id:
                uid = int(user_id)
                if uid == session["user"]["id"]:
                    if not is_active:
                        raise ValueError("Anda tidak dapat menonaktifkan akun sendiri.")
                    if "karyawan" not in selected_perms:
                        selected_perms.append("karyawan")
                updated = database.update_user(
                    uid, username, full_name, role, selected_perms, password=password, is_active=is_active
                )
                if uid == session["user"]["id"]:
                    session["user"] = {
                        "id": updated["id"],
                        "username": updated["username"],
                        "full_name": updated["full_name"],
                        "role": updated["role"],
                        "permissions": parse_permissions(updated["permissions"], updated["role"]),
                    }
                flash(f"Karyawan '{full_name}' berhasil diperbarui.", "success")
            else:
                database.create_user(
                    username, password, full_name, role, permissions=selected_perms, is_active=is_active
                )
                flash(f"Karyawan '{full_name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")
        return redirect(url_for("karyawan"))

    @app.post("/karyawan/<int:user_id>/toggle")
    @login_required("karyawan")
    def karyawan_toggle(user_id: int):
        if user_id == session["user"]["id"]:
            flash("Anda tidak dapat menonaktifkan akun yang sedang dipakai.", "error")
            return redirect(url_for("karyawan"))
        target = database.get_user(user_id)
        if not target:
            flash("Karyawan tidak ditemukan.", "error")
            return redirect(url_for("karyawan"))
        new_state = not target["is_active"]
        database.set_user_active(user_id, new_state)
        flash(
            f"Akun '{target['full_name']}' {'diaktifkan' if new_state else 'dinonaktifkan'}.",
            "success" if new_state else "info",
        )
        return redirect(url_for("karyawan"))

    @app.post("/karyawan/<int:user_id>/hapus")
    @login_required("karyawan")
    def karyawan_hapus(user_id: int):
        if user_id == session["user"]["id"]:
            flash("Anda tidak dapat menghapus akun sendiri.", "error")
            return redirect(url_for("karyawan"))
        try:
            mode = database.delete_user(user_id)
            if mode == "deactivated":
                flash("Karyawan memiliki histori transaksi, sehingga akun dinonaktifkan agar laporan tetap utuh.", "info")
            else:
                flash("Karyawan berhasil dihapus.", "success")
        except Exception as exc:
            flash(f"Gagal menghapus karyawan: {exc}", "error")
        return redirect(url_for("karyawan"))

    # --- Pengaturan Toko & Sistem ---

    @app.get("/pengaturan")
    @login_required("settings")
    def pengaturan():
        settings = _settings()
        db_ok, db_msg = database.test_connection()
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
        ]
        if not selected_payments:
            selected_payments = ["Tunai"]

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
            saved = database.save_settings(updates)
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
            database.change_own_password(session["user"]["id"], old_pw, new_pw)
            flash("Password akun Anda berhasil diperbarui.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Gagal mengubah password: {exc}", "error")
        return redirect(url_for("pengaturan"))

    @app.get("/menu/<section>")
    @login_required()
    def coming_soon(section: str):
        _, t = get_translations(session.get("lang"))
        key = f"nav_{section}"
        if key not in t:
            return redirect(url_for("kasir"))
        return render_template("coming_soon.html", section=section, title=t[key])

    @app.get("/laporan/ekspor.<ext>")
    @login_required("laporan")
    def laporan_ekspor(ext: str):
        exporters = {
            "pdf": save_daily_report_pdf,
            "csv": save_daily_report_csv,
            "docx": save_daily_report_docx,
        }
        if ext not in exporters:
            return "Format tidak didukung.", 400
        selected = _parse_date(request.args.get("date"))
        period = _parse_period(request.args.get("period"))
        report = database.get_sales_report(period, selected)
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
                "receipt_text": render_receipt_text(tx, settings=_settings()),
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
        settings = _settings()
        path = (
            save_receipt_pdf(tx, settings=settings)
            if ext == "pdf"
            else save_receipt_docx(tx, settings=settings)
        )
        return send_file(path, as_attachment=True, download_name=path.name)

    return app


def create_app(db: Database | None = None) -> Flask:
    return _configure_app(Flask(__name__), db=db)


_configure_app(app)
