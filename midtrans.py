"""Integrasi Midtrans Snap API (stdlib Python tanpa dependensi tambahan)."""

from __future__ import annotations

import base64
from decimal import Decimal
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SANDBOX_SNAP_API = "https://app.sandbox.midtrans.com/snap/v1/transactions"
PROD_SNAP_API = "https://app.midtrans.com/snap/v1/transactions"
SANDBOX_SNAP_JS = "https://app.sandbox.midtrans.com/snap/snap.js"
PROD_SNAP_JS = "https://app.midtrans.com/snap/snap.js"


class MidtransError(Exception):
    """Error ramah pengguna saat menghubungi Midtrans."""


def midtrans_config() -> dict:
    is_prod = os.getenv("MIDTRANS_IS_PRODUCTION", "false").strip().lower() == "true"
    server_key = os.getenv("MIDTRANS_SERVER_KEY", "").strip()
    client_key = os.getenv("MIDTRANS_CLIENT_KEY", "").strip()
    return {
        "is_production": is_prod,
        "server_key": server_key,
        "client_key": client_key,
        "configured": bool(server_key and client_key),
        "api_url": PROD_SNAP_API if is_prod else SANDBOX_SNAP_API,
        "snap_js_url": PROD_SNAP_JS if is_prod else SANDBOX_SNAP_JS,
    }


def build_snap_payload(
    order_id: str,
    items: list[dict],
    tax_amount: Decimal | int,
    total: Decimal | int,
    customer_name: str = "Pelanggan",
) -> dict:
    item_details = [
        {
            "id": str(item["sku"]),
            "price": int(item["unit_price"]),
            "quantity": int(item["quantity"]),
            "name": str(item["product_name"])[:50],
        }
        for item in items
    ]
    if int(tax_amount) > 0:
        item_details.append(
            {
                "id": "TAX-10",
                "price": int(tax_amount),
                "quantity": 1,
                "name": "Pajak (10%)",
            }
        )

    return {
        "transaction_details": {
            "order_id": order_id,
            "gross_amount": int(total),
        },
        "item_details": item_details,
        "customer_details": {
            "first_name": (customer_name.strip() or "Pelanggan")[:50],
        },
    }


def create_snap_token(
    order_id: str,
    items: list[dict],
    tax_amount: Decimal | int,
    total: Decimal | int,
    customer_name: str = "Pelanggan",
) -> dict:
    cfg = midtrans_config()
    if not cfg["configured"]:
        raise MidtransError(
            "Midtrans belum dikonfigurasi. Isi MIDTRANS_SERVER_KEY dan MIDTRANS_CLIENT_KEY di file .env."
        )

    payload = build_snap_payload(order_id, items, tax_amount, total, customer_name)
    auth = base64.b64encode(f"{cfg['server_key']}:".encode("utf-8")).decode("ascii")
    req = Request(
        cfg["api_url"],
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Basic {auth}",
        },
        method="POST",
    )

    try:
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_msg = ", ".join(json.loads(body).get("error_messages", [])) or body
        except ValueError:
            err_msg = body
        raise MidtransError(f"Midtrans menolak transaksi ({exc.code}): {err_msg}") from exc
    except URLError as exc:
        raise MidtransError(f"Tidak dapat menghubungi server Midtrans: {exc.reason}") from exc

    return {
        "token": data["token"],
        "redirect_url": data.get("redirect_url", ""),
        "order_id": order_id,
        "total": int(total),
    }
