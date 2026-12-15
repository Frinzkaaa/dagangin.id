"""Pengujian unit untuk logika bisnis, password hash, dan ekspor PDF/CSV/DOCX."""

from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from dagangin.logic import (
    Cart,
    calculate_change,
    calculate_totals,
    evaluate_member_progress,
    format_rupiah,
    hash_password,
    parse_rupiah,
    verify_password,
)
from dagangin.services import (
    MidtransError,
    build_snap_payload,
    create_snap_token,
    render_daily_report_text,
    render_receipt_text,
    save_daily_report_csv,
    save_daily_report_docx,
    save_daily_report_pdf,
    save_receipt_docx,
    save_receipt_pdf,
)

ROOT = Path(__file__).resolve().parent.parent


class TestLogic(unittest.TestCase):
    def test_format_and_parse_rupiah(self) -> None:
        self.assertEqual(format_rupiah(15000), "Rp15.000")
        self.assertEqual(format_rupiah(Decimal("1250000")), "Rp1.250.000")
        self.assertEqual(format_rupiah(-5000), "-Rp5.000")
        self.assertEqual(parse_rupiah("Rp 25.000"), Decimal("25000"))
        self.assertEqual(parse_rupiah("Rp25.000"), Decimal("25000"))
        self.assertEqual(parse_rupiah("50000"), Decimal("50000"))
        with self.assertRaises(ValueError):
            parse_rupiah("abc")
        with self.assertRaises(ValueError):
            parse_rupiah("")

    def test_password_hashing_and_schema_seed_hashes(self) -> None:
        hashed = hash_password("rahasia123")
        self.assertTrue(verify_password("rahasia123", hashed))
        self.assertFalse(verify_password("salah", hashed))

        schema_sql = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
        hashes = re.findall(r"pbkdf2_sha256\$\d+\$[0-9a-f]+\$[0-9a-f]+", schema_sql)
        self.assertEqual(len(hashes), 2)
        self.assertTrue(verify_password("admin123", hashes[0]))
        self.assertTrue(verify_password("kasir123", hashes[1]))

    def test_cart_totals_tax_and_change(self) -> None:
        cart = Cart()
        kopi = {"id": 1, "sku": "MNM-001", "name": "Kopi Susu", "price": Decimal("18000"), "stock": 3}
        nasi = {"id": 2, "sku": "MKN-001", "name": "Nasi Goreng", "price": Decimal("25000"), "stock": 5}

        cart.add_product(kopi, 2)
        cart.add_product(nasi, 1)

        self.assertEqual(cart.item_count, 3)
        self.assertEqual(cart.subtotal, Decimal("61000"))
        self.assertEqual(cart.tax_amount, Decimal("6100"))
        self.assertEqual(cart.total, Decimal("67100"))
        self.assertEqual(cart.calculate_change("100000"), Decimal("32900"))

        with self.assertRaises(ValueError):
            cart.calculate_change("50000")

        with self.assertRaises(ValueError):
            cart.add_product(kopi, 2)

        cart.set_quantity(1, 0)
        self.assertEqual(cart.item_count, 1)
        self.assertEqual(cart.subtotal, Decimal("25000"))

    def test_calculate_totals_and_change(self) -> None:
        subtotal, tax, total = calculate_totals([Decimal("12500"), Decimal("7500")])
        self.assertEqual(subtotal, Decimal("20000"))
        self.assertEqual(tax, Decimal("2000"))
        self.assertEqual(total, Decimal("22000"))
        self.assertEqual(calculate_change(total, Decimal("25000")), Decimal("3000"))

    def test_member_milestone_progression(self) -> None:
        # Di bawah 500rb: 500rb aktif, sisanya terkunci
        p0 = evaluate_member_progress(350_000, 0)
        self.assertEqual(p0["unlocked_count"], 0)
        self.assertEqual(p0["next_target"], 500_000)
        self.assertEqual(p0["progress_pct"], 70)
        self.assertEqual(p0["rewards_available"], 0)
        self.assertEqual([m["status"] for m in p0["milestones"]], ["active", "locked", "locked", "locked"])

        # Tembus 500rb: 500rb terbuka (1 reward), 1Jt menjadi target aktif, 3Jt & 5Jt tetap terkunci
        p1 = evaluate_member_progress(750_000, 0)
        self.assertEqual(p1["unlocked_count"], 1)
        self.assertEqual(p1["next_target"], 1_000_000)
        self.assertEqual(p1["rewards_available"], 1)
        self.assertEqual([m["status"] for m in p1["milestones"]], ["unlocked", "active", "locked", "locked"])

        # Tembus 1Jt dan sudah klaim 1: 2 terbuka -> 1 reward tersisa, target aktif 3Jt
        p2 = evaluate_member_progress(2_100_000, 1)
        self.assertEqual(p2["unlocked_count"], 2)
        self.assertEqual(p2["next_target"], 3_000_000)
        self.assertEqual(p2["rewards_available"], 1)
        self.assertEqual([m["status"] for m in p2["milestones"]], ["unlocked", "unlocked", "active", "locked"])

        # Tembus 5Jt: semua terbuka
        p4 = evaluate_member_progress(5_200_000, 3)
        self.assertEqual(p4["unlocked_count"], 4)
        self.assertIsNone(p4["next_target"])
        self.assertEqual(p4["progress_pct"], 100)
        self.assertEqual(p4["rewards_available"], 1)
        self.assertEqual([m["status"] for m in p4["milestones"]], ["unlocked", "unlocked", "unlocked", "unlocked"])


class TestEkspor(unittest.TestCase):
    def _sample_tx(self) -> dict:
        return {
            "invoice_number": "INV-20261215-0001",
            "created_at": datetime(2026, 12, 15, 13, 45, 0),
            "cashier_name": "Kasir Utama",
            "subtotal": Decimal("43000"),
            "tax_rate": Decimal("0.10"),
            "tax_amount": Decimal("4300"),
            "total": Decimal("47300"),
            "cash_received": Decimal("50000"),
            "change_amount": Decimal("2700"),
            "items": [
                {
                    "product_name": "Nasi Goreng & Telur",
                    "unit_price": Decimal("25000"),
                    "quantity": 1,
                    "line_total": Decimal("25000"),
                },
                {
                    "product_name": "Es Teh Manis",
                    "unit_price": Decimal("18000"),
                    "quantity": 1,
                    "line_total": Decimal("18000"),
                },
            ],
        }

    def _sample_report(self) -> dict:
        return {
            "date": date(2026, 12, 15),
            "transaction_count": 1,
            "total_items_sold": 2,
            "total_subtotal": Decimal("43000"),
            "total_tax": Decimal("4300"),
            "total_revenue": Decimal("47300"),
            "transactions": [
                {
                    "invoice_number": "INV-20261215-0001",
                    "created_at": datetime(2026, 12, 15, 13, 45, 0),
                    "cashier_name": "Admin",
                    "item_count": 2,
                    "total": Decimal("47300"),
                }
            ],
            "top_products": [
                {
                    "product_name": "Nasi Goreng Spesial",
                    "qty_sold": 1,
                    "revenue": Decimal("25000"),
                }
            ],
        }

    def _assert_valid_docx(self, path: Path, expected_text: str) -> None:
        self.assertTrue(path.exists())
        with zipfile.ZipFile(path, "r") as zf:
            self.assertIn("[Content_Types].xml", zf.namelist())
            self.assertIn("word/document.xml", zf.namelist())
            xml_bytes = zf.read("word/document.xml")
            ET.fromstring(xml_bytes)  # pastikan XML valid (termasuk karakter &)
            self.assertIn(expected_text, xml_bytes.decode("utf-8"))

    def test_save_receipt_pdf_and_docx(self) -> None:
        tx = self._sample_tx()
        text = render_receipt_text(tx)
        self.assertIn("INV-20261215-0001", text)
        self.assertIn("Pajak (10%)", text)
        self.assertIn("Rp47.300", text)
        self.assertIn("Rp2.700", text)

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = save_receipt_pdf(tx, tmp)
            docx_path = save_receipt_docx(tx, tmp)

            pdf_bytes = pdf_path.read_bytes()
            self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4\n"))
            self.assertIn(b"INV-20261215-0001", pdf_bytes)
            self.assertTrue(pdf_bytes.endswith(b"%%EOF\n"))

            self._assert_valid_docx(docx_path, "INV-20261215-0001")

    def test_save_daily_report_pdf_csv_docx(self) -> None:
        report = self._sample_report()
        self.assertIn("Rp47.300", render_daily_report_text(report))

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = save_daily_report_pdf(report, tmp)
            csv_path = save_daily_report_csv(report, tmp)
            docx_path = save_daily_report_docx(report, tmp)

            pdf_bytes = pdf_path.read_bytes()
            self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4\n"))
            self.assertIn(b"INV-20261215-0001", pdf_bytes)

            with csv_path.open("r", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            self.assertTrue(any("INV-20261215-0001" in r for r in rows))
            self.assertTrue(any("47300" in r for r in rows))

            self._assert_valid_docx(docx_path, "INV-20261215-0001")

    def test_midtrans_payload_and_missing_key(self) -> None:
        payload = build_snap_payload(
            order_id="DGN-TEST-001",
            items=[
                {"sku": "MKN-001", "product_name": "Nasi Goreng", "unit_price": Decimal("25000"), "quantity": 2}
            ],
            tax_amount=Decimal("5000"),
            total=Decimal("55000"),
            customer_name="Meja 4",
        )
        self.assertEqual(payload["transaction_details"]["gross_amount"], 55000)
        self.assertEqual(
            sum(i["price"] * i["quantity"] for i in payload["item_details"]),
            55000,
        )
        self.assertEqual(payload["customer_details"]["first_name"], "Meja 4")
        with self.assertRaises(MidtransError):
            create_snap_token("DGN-TEST-001", [], 0, 0)


if __name__ == "__main__":
    unittest.main()
