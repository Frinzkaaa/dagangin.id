"""Route halaman Kasir POS, checkout, Midtrans Snap, & struk."""

from __future__ import annotations

from datetime import datetime
import uuid

from flask import Flask, jsonify, render_template, request, send_file, session, url_for

from dagangin.db import DatabaseError
from dagangin.logic import calculate_totals, evaluate_member_progress, parse_rupiah, round_rupiah
from dagangin.routes import get_app_settings, get_db, login_required
from dagangin.services import (
    MidtransError,
    create_snap_token,
    midtrans_config,
    render_receipt_text,
    save_receipt_docx,
    save_receipt_pdf,
)


def register(app: Flask) -> None:
    @app.get("/kasir")
    @login_required("kasir")
    def kasir():
        db = get_db()
        products = db.list_products()
        # Ambil daftar kategori langsung dari products (hemat 1 query ke PostgreSQL).
        categories = sorted({p["category"] for p in products if p.get("category")})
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
            selected_customer = db.get_customer(int(sel_id))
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
        db = get_db()
        payload = request.get_json(silent=True) or {}
        raw_items = payload.get("items") or []
        customer_name = str(payload.get("customer_name") or "Pelanggan")
        if not raw_items:
            return jsonify({"error": "Keranjang transaksi tidak boleh kosong."}), 400

        pids = [int(entry["product_id"]) for entry in raw_items]
        products_map = (
            db.get_products_by_ids(pids)
            if hasattr(db, "get_products_by_ids")
            else {pid: db.get_product(pid) for pid in set(pids)}
        )

        prepared = []
        for entry in raw_items:
            pid, qty = int(entry["product_id"]), int(entry["quantity"])
            if qty <= 0:
                return jsonify({"error": "Jumlah item harus lebih dari 0."}), 400
            prod = products_map.get(pid)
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

        settings = get_app_settings()
        _, tax_amount, total = calculate_totals((i["line_total"] for i in prepared), settings["tax_rate"])
        order_id = f"DGN-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
        try:
            snap = create_snap_token(order_id, prepared, tax_amount, total, customer_name)
        except MidtransError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(snap)

    @app.post("/api/checkout")
    @login_required("kasir")
    def api_checkout():
        db = get_db()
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

        settings = get_app_settings()
        try:
            cash = parse_rupiah(raw_cash)
            tx = db.create_transaction(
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
        updated_stocks = {p["id"]: int(p["stock"]) for p in db.list_products()}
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

    @app.get("/api/transaksi/<int:tx_id>/struk")
    @login_required()
    def api_receipt(tx_id: int):
        tx = get_db().get_transaction_detail(tx_id)
        if not tx:
            return jsonify({"error": "Transaksi tidak ditemukan."}), 404
        return jsonify(
            {
                "invoice_number": tx["invoice_number"],
                "receipt_text": render_receipt_text(tx, settings=get_app_settings()),
                "pdf_url": url_for("download_receipt", tx_id=tx_id, ext="pdf"),
                "docx_url": url_for("download_receipt", tx_id=tx_id, ext="docx"),
            }
        )

    @app.get("/struk/<int:tx_id>.<ext>")
    @login_required()
    def download_receipt(tx_id: int, ext: str):
        if ext not in ("pdf", "docx"):
            return "Format tidak didukung.", 400
        tx = get_db().get_transaction_detail(tx_id)
        if not tx:
            return "Transaksi tidak ditemukan.", 404
        settings = get_app_settings()
        path = (
            save_receipt_pdf(tx, settings=settings)
            if ext == "pdf"
            else save_receipt_docx(tx, settings=settings)
        )
        return send_file(path, as_attachment=True, download_name=path.name)
