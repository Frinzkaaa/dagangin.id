"""Seeder data demo realistis (skala kedai kopi & dapur UMKM) untuk Dagangin POS.

Jalankan dari root project:
    .venv/bin/python sql/seed_demo.py
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
import random
import sys
from zoneinfo import ZoneInfo

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from dagangin.db import Database, ROLE_DEFAULT_PERMISSIONS, SCHEMA_VERSION
from dagangin.logic import calculate_totals, hash_password, round_rupiah

WIB = ZoneInfo("Asia/Jakarta")

STORE_SETTINGS = {
    "store_name": "Kopi & Dapur Dagangin",
    "store_tagline": "Kopi Nusantara & Hidangan Rumahan",
    "store_address": "Jl. Kemang Raya No. 42, Jakarta Selatan",
    "store_phone": "021-7192-4880",
    "tax_enabled": "1",
    "tax_percent": "10",
    "enabled_payments": "Tunai,QRIS,Debit,Midtrans",
    "receipt_footer": "Terima kasih! Tunjukkan struk untuk kumpulkan poin member.",
    "receipt_show_cashier": "1",
    "receipt_show_customer": "1",
    "low_stock_threshold": "10",
    "default_lang": "id",
    "schema_version": SCHEMA_VERSION,
}

USERS = [
    ("admin", "admin123", "Raka Pratama", "admin", True),
    ("manager", "manager123", "Nadia Kusuma", "manager", True),
    ("kasir", "kasir123", "Dina Anggraini", "kasir", True),
    ("kasir2", "kasir123", "Bagas Saputra", "kasir", True),
    ("kasir3", "kasir123", "Putri Wulandari", "kasir", False),
]

# (sku, name, category, price, stock, popularity_weight)
PRODUCTS = [
    ("KPI-001", "Kopi Susu Gula Aren", "Kopi", 22000, 38, 18),
    ("KPI-002", "Americano Iced", "Kopi", 18000, 45, 13),
    ("KPI-003", "Caffe Latte", "Kopi", 26000, 29, 12),
    ("KPI-004", "Caramel Macchiato", "Kopi", 29000, 8, 9),
    ("KPI-005", "Cappuccino Hot", "Kopi", 25000, 24, 8),
    ("KPI-006", "V60 Gayo Wine", "Kopi", 32000, 5, 4),
    ("MNM-001", "Matcha Latte", "Non-Kopi", 27000, 26, 11),
    ("MNM-002", "Es Teh Leci", "Non-Kopi", 18000, 34, 10),
    ("MNM-003", "Cokelat Belgia Iced", "Non-Kopi", 26000, 7, 8),
    ("MNM-004", "Es Jeruk Peras", "Non-Kopi", 15000, 40, 7),
    ("MKN-001", "Nasi Goreng Kampung", "Makanan", 32000, 22, 12),
    ("MKN-002", "Rice Bowl Ayam Sambal Matah", "Makanan", 34000, 19, 13),
    ("MKN-003", "Mie Goreng Jawa", "Makanan", 28000, 16, 9),
    ("MKN-004", "Chicken Katsu Curry", "Makanan", 38000, 6, 8),
    ("MKN-005", "Spaghetti Aglio Olio Tuna", "Makanan", 36000, 14, 6),
    ("MKN-006", "Nasi Ayam Geprek Mozzarella", "Makanan", 33000, 0, 7),
    ("CML-001", "Croissant Butter", "Camilan", 22000, 9, 10),
    ("CML-002", "Kentang Goreng Truffle", "Camilan", 24000, 31, 11),
    ("CML-003", "Pisang Goreng Gula Aren", "Camilan", 18000, 25, 9),
    ("CML-004", "Dimsum Ayam Udang (4 pcs)", "Camilan", 26000, 0, 7),
]

# (name, phone, base_historical_spent, rewards_claimed)
CUSTOMERS = [
    ("Andi Pratama", "0812-3456-7890", 210000, 0),
    ("Fajar Nugroho", "0857-2201-8843", 340000, 0),
    ("Rina Oktaviani", "0813-4490-1120", 430000, 0),
    ("Siti Rahma", "0813-9876-5432", 640000, 0),
    ("Dimas Mahendra", "0821-7788-3310", 790000, 1),
    ("Larasati Putri", "0812-6671-9045", 920000, 0),
    ("Budi Santoso", "0856-1122-3344", 1480000, 1),
    ("Kevin Wijaya", "0878-4120-9918", 2150000, 2),
    ("Nabila Azzahra", "0811-9034-5521", 2780000, 1),
    ("Hendra Gunawan", "0812-8810-4477", 3480000, 2),
    ("Maya Kartika", "0815-7702-6619", 4620000, 3),
    ("Dewi Lestari", "0878-5566-7788", 5640000, 3),
]

WALKIN_NAMES = [
    "Bapak Hendro",
    "Mba Clara",
    "Mas Gilang",
    "Ibu Ratna",
    "Kak Reza",
    "Tamu Meja",
    "Pak Agus",
    "Mba Sinta",
    "Mas Yoga",
    "Kak Tari",
    "Umum",
    "",
]

TABLES = ["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4", "C1", "C2", "VIP-1"]
NOTES_DINE = ["", "", "", "Es sedikit", "Less sugar", "Sambal dipisah", "Tanpa bawang goreng", "Sajikan hangat"]
NOTES_TAKEAWAY = ["", "", "Sedotan terpisah", "Minta sendok plastik", "Less ice", "Bungkus rapat"]
NOTES_ONLINE = ["GoFood #GF-", "GrabFood #GR-", "ShopeeFood #SF-"]


def _realistic_cash(total: Decimal, payment_method: str, rng: random.Random) -> Decimal:
    if payment_method != "Tunai":
        return total
    amt = int(total)
    candidates = [c for c in (20000, 50000, 100000, 150000, 200000, 250000, 300000, 500000) if c >= amt]
    if not candidates:
        return Decimal(((amt + 49999) // 50000) * 50000)
    # 30% uang pas, 70% lembar pecahan realistis
    if rng.random() < 0.30:
        return total
    return Decimal(candidates[0] if rng.random() < 0.75 else candidates[min(1, len(candidates) - 1)])


def seed_demo() -> dict:
    rng = random.Random(20261215)
    db = Database()
    db.ensure_migrations()

    # Gunakan jam aktual server Neon agar "Hari Ini" cocok di Vercel & lokal.
    with db._cursor() as cur:
        cur.execute("SELECT NOW() AS now_ts")
        now_utc: datetime = cur.fetchone()["now_ts"].astimezone(timezone.utc)
    now_wib = now_utc.astimezone(WIB)

    with db._cursor(transactional=True, direct=True) as cur:
        cur.execute(
            "TRUNCATE transaction_items, transactions, customers, products, users RESTART IDENTITY CASCADE"
        )

        # 1. Pengaturan toko
        for key, value in STORE_SETTINGS.items():
            cur.execute(
                """
                INSERT INTO store_settings (key, value, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                """,
                (key, value),
            )

        # 2. Karyawan (users)
        user_ids: dict[str, int] = {}
        for username, password, full_name, role, is_active in USERS:
            perms = ",".join(ROLE_DEFAULT_PERMISSIONS[role])
            cur.execute(
                """
                INSERT INTO users (username, password_hash, full_name, role, permissions, is_active)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (username, hash_password(password), full_name, role, perms, is_active),
            )
            user_ids[username] = cur.fetchone()["id"]

        # 3. Produk
        product_rows: list[dict] = []
        product_weights: list[int] = []
        for sku, name, category, price, stock, weight in PRODUCTS:
            cur.execute(
                """
                INSERT INTO products (sku, name, category, price, stock, image_path, is_active)
                VALUES (%s, %s, %s, %s, %s, '', TRUE)
                RETURNING id
                """,
                (sku, name, category, Decimal(price), stock),
            )
            product_rows.append({
                "id": cur.fetchone()["id"],
                "sku": sku,
                "name": name,
                "category": category,
                "price": Decimal(price),
            })
            product_weights.append(weight)

        # 4. Pelanggan / Member
        customer_rows: list[dict] = []
        for name, phone, base_spent, claimed in CUSTOMERS:
            cur.execute(
                """
                INSERT INTO customers (name, phone, total_spent, rewards_claimed)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (name, phone, Decimal(base_spent), claimed),
            )
            customer_rows.append({
                "id": cur.fetchone()["id"],
                "name": name,
                "phone": phone,
                "base_spent": Decimal(base_spent),
                "added_spent": Decimal("0"),
            })

        # 5. Bangkitkan jadwal timestamp transaksi realistis (12 bulan terakhir hingga sekarang)
        tx_specs: list[tuple[datetime, str]] = []  # (created_at_utc, forced_status)

        # 5a. Bulan ke-11 s/d ke-2 lalu (untuk grafik 1 Tahun yang bertumbuh realistis)
        for months_ago in range(11, 1, -1):
            anchor = now_utc - timedelta(days=months_ago * 30)
            # Tren bertumbuh perlahan dari ~14 tx/bln ke ~26 tx/bln
            count = 14 + (11 - months_ago) + rng.randint(-2, 3)
            for _ in range(count):
                day_offset = rng.randint(-12, 12)
                dt_wib = (anchor + timedelta(days=day_offset)).astimezone(WIB).replace(
                    hour=rng.choices([9, 10, 12, 13, 15, 16, 17, 19, 20], weights=[6, 8, 14, 15, 11, 12, 12, 13, 9])[0],
                    minute=rng.randint(0, 59),
                    second=rng.randint(0, 59),
                    microsecond=0,
                )
                dt_utc = dt_wib.astimezone(timezone.utc)
                if dt_utc < now_utc - timedelta(days=30):
                    tx_specs.append((dt_utc, "cancelled" if rng.random() < 0.04 else "completed"))

        # 5b. Hari ke-30 s/d ke-2 lalu (untuk grafik 1 Bulan & 7 Hari)
        for days_ago in range(29, 0, -1):
            day_wib = (now_wib - timedelta(days=days_ago)).date()
            is_weekend = day_wib.weekday() >= 5
            if days_ago <= 6:
                count = rng.randint(11, 15) if is_weekend else rng.randint(8, 12)
            else:
                count = rng.randint(7, 11) if is_weekend else rng.randint(5, 8)
            for _ in range(count):
                hour = rng.choices(
                    [8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21],
                    weights=[5, 7, 8, 9, 15, 16, 11, 10, 12, 13, 11, 14, 12, 7],
                )[0]
                dt_wib = datetime(
                    day_wib.year, day_wib.month, day_wib.day,
                    hour, rng.randint(0, 59), rng.randint(0, 59), tzinfo=WIB,
                )
                dt_utc = dt_wib.astimezone(timezone.utc)
                if dt_utc < now_utc - timedelta(hours=18):
                    tx_specs.append((dt_utc, "cancelled" if rng.random() < 0.05 else "completed"))

        # 5c. 18 jam terakhir (meliputi Hari Ini UTC di Vercel & Hari Ini WIB di lokal!)
        # - 11 transaksi selesai di rentang 2–17 jam lalu
        for idx, mins_ago in enumerate([1020, 945, 870, 780, 710, 625, 540, 460, 385, 290, 215]):
            dt_utc = (now_utc - timedelta(minutes=mins_ago)).replace(second=rng.randint(5, 55), microsecond=0)
            st = "cancelled" if idx == 4 else "completed"
            tx_specs.append((dt_utc, st))

        # - 3 transaksi selesai dalam 2 jam terakhir (masuk jendela Hari Ini UTC & WIB sekaligus)
        for mins_ago in (110, 78, 52):
            dt_utc = (now_utc - timedelta(minutes=mins_ago)).replace(second=rng.randint(5, 55), microsecond=0)
            tx_specs.append((dt_utc, "completed"))

        # - 1 transaksi dibatalkan 40 menit lalu (audit pembatalan hari ini)
        tx_specs.append(((now_utc - timedelta(minutes=40)).replace(second=18, microsecond=0), "cancelled"))

        # - 4 pesanan aktif (in_progress) 3–28 menit lalu untuk monitoring dapur di /pesanan
        for mins_ago in (28, 19, 11, 4):
            dt_utc = (now_utc - timedelta(minutes=mins_ago)).replace(second=rng.randint(5, 55), microsecond=0)
            tx_specs.append((dt_utc, "in_progress"))

        tx_specs.sort(key=lambda pair: pair[0])

        # 6. Susun & simpan transaksi + item secara batch
        active_cashier_ids = [user_ids["kasir"], user_ids["kasir2"], user_ids["manager"], user_ids["admin"]]
        cashier_weights = [42, 34, 15, 9]
        invoice_seq_by_day: dict[str, int] = {}
        all_item_rows: list[tuple] = []
        status_counts = {"completed": 0, "in_progress": 0, "cancelled": 0}
        total_valid_revenue = Decimal("0")

        tx_params: list[tuple] = []
        tx_items_per_order: list[list[tuple]] = []

        for dt_utc, status in tx_specs:
            day_key = dt_utc.astimezone(WIB).strftime("%Y%m%d")
            seq = invoice_seq_by_day.get(day_key, 0) + 1
            invoice_seq_by_day[day_key] = seq
            invoice = f"INV-{day_key}-{seq:04d}"

            cashier_id = rng.choices(active_cashier_ids, weights=cashier_weights)[0]
            order_type = rng.choices(["Dine In", "Take Away", "Ojek Online"], weights=[52, 28, 20])[0]
            payment_method = rng.choices(["QRIS", "Tunai", "Debit", "Midtrans"], weights=[42, 35, 15, 8])[0]

            # 42% transaksi menggunakan member
            cust = rng.choice(customer_rows) if rng.random() < 0.42 else None
            customer_id = cust["id"] if cust else None
            customer_name = cust["name"] if cust else rng.choice(WALKIN_NAMES)
            table_number = rng.choice(TABLES) if order_type == "Dine In" else ""

            if order_type == "Dine In":
                note = rng.choice(NOTES_DINE)
            elif order_type == "Take Away":
                note = rng.choice(NOTES_TAKEAWAY)
            else:
                note = f"{rng.choice(NOTES_ONLINE)}{rng.randint(1000, 9999)}"

            # Pilih 1–4 item menu realistis
            item_count = rng.choices([1, 2, 3, 4], weights=[24, 42, 24, 10])[0]
            chosen_prods = []
            seen_ids: set[int] = set()
            while len(chosen_prods) < item_count:
                p = rng.choices(product_rows, weights=product_weights)[0]
                if p["id"] not in seen_ids:
                    seen_ids.add(p["id"])
                    chosen_prods.append(p)

            line_items = []
            for p in chosen_prods:
                qty = rng.choices([1, 2, 3], weights=[72, 22, 6])[0]
                line_total = round_rupiah(p["price"] * qty)
                line_items.append((p["id"], p["name"], p["price"], qty, line_total))

            subtotal, tax_amount, total = calculate_totals((i[4] for i in line_items), Decimal("0.10"))
            cash_received = _realistic_cash(total, payment_method, rng)
            change_amount = round_rupiah(cash_received - total)

            tx_params.append(
                (
                    invoice,
                    cashier_id,
                    customer_id,
                    customer_name,
                    table_number,
                    order_type,
                    payment_method,
                    note,
                    status,
                    subtotal,
                    Decimal("0.10"),
                    tax_amount,
                    total,
                    cash_received,
                    change_amount,
                    dt_utc,
                )
            )
            tx_items_per_order.append(line_items)

            status_counts[status] += 1
            if status != "cancelled":
                total_valid_revenue += total
                if cust is not None:
                    cust["added_spent"] += total

        cur.executemany(
            """
            INSERT INTO transactions
                (invoice_number, user_id, customer_id, customer_name, table_number,
                 order_type, payment_method, note, status,
                 subtotal, tax_rate, tax_amount, total, cash_received, change_amount, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            tx_params,
            returning=True,
        )
        tx_ids: list[int] = []
        while True:
            row = cur.fetchone()
            if row:
                tx_ids.append(row["id"])
            if not cur.nextset():
                break

        for tx_id, line_items in zip(tx_ids, tx_items_per_order):
            for pid, pname, uprice, qty, ltotal in line_items:
                all_item_rows.append((tx_id, pid, pname, uprice, qty, ltotal))

        cur.executemany(
            """
            INSERT INTO transaction_items
                (transaction_id, product_id, product_name, unit_price, quantity, line_total)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            all_item_rows,
        )

        # Pastikan total_spent member selalu >= akumulasi belanja periodenya
        for cust in customer_rows:
            final_spent = max(cust["base_spent"], cust["added_spent"])
            cur.execute(
                "UPDATE customers SET total_spent = %s, updated_at = NOW() WHERE id = %s",
                (final_spent, cust["id"]),
            )

    db.close()
    return {
        "users": len(USERS),
        "products": len(PRODUCTS),
        "customers": len(CUSTOMERS),
        "transactions": len(tx_specs),
        "transaction_items": len(all_item_rows),
        "status_counts": status_counts,
        "total_valid_revenue": int(total_valid_revenue),
        "anchor_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
    }


if __name__ == "__main__":
    summary = seed_demo()
    print("SEED_DEMO_OK:", summary)
