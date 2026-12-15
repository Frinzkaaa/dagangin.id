"""Pengujian integrasi PostgreSQL (psycopg 3) untuk lapisan database Dagangin."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import unittest
import uuid

try:
    from dagangin.db import Database, DatabaseError
    HAS_DB_DEPS = True
except ModuleNotFoundError:
    HAS_DB_DEPS = False


class TestDatabaseIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not HAS_DB_DEPS:
            raise unittest.SkipTest("Dependensi psycopg/dotenv belum terpasang.")
        cls.db = Database()
        ok, msg = cls.db.test_connection()
        if not ok:
            raise unittest.SkipTest(f"PostgreSQL belum aktif: {msg}")
        cls.db.init_schema()

    def test_authenticate_default_users(self) -> None:
        admin = self.db.authenticate_user("admin", "admin123")
        self.assertIsNotNone(admin)
        assert admin is not None
        self.assertEqual(admin["role"], "admin")

        kasir = self.db.authenticate_user("kasir", "kasir123")
        self.assertIsNotNone(kasir)
        assert kasir is not None
        self.assertEqual(kasir["role"], "kasir")

        self.assertIsNone(self.db.authenticate_user("kasir", "wrong"))

    def test_product_crud_and_transaction_flow(self) -> None:
        sku = f"TST-{uuid.uuid4().hex[:6].upper()}"
        created = self.db.create_product(
            sku=sku,
            name="Es Matcha Uji",
            category="Minuman",
            price=20000,
            stock=10,
        )
        self.assertEqual(created["sku"], sku)
        self.assertEqual(created["stock"], 10)

        updated = self.db.update_product(
            product_id=created["id"],
            sku=sku,
            name="Es Matcha Uji Premium",
            category="Minuman",
            price=22000,
            stock=8,
        )
        self.assertEqual(updated["name"], "Es Matcha Uji Premium")
        self.assertEqual(updated["stock"], 8)

        kasir = self.db.authenticate_user("kasir", "kasir123")
        assert kasir is not None

        # Stok tidak cukup harus gagal dan tidak memotong stok
        with self.assertRaises(ValueError):
            self.db.create_transaction(
                user_id=kasir["id"],
                cart_items=[{"product_id": created["id"], "quantity": 99}],
                cash_received=5000000,
            )
        after_fail = self.db.get_product(created["id"])
        assert after_fail is not None
        self.assertEqual(after_fail["stock"], 8)

        # Transaksi valid: 2 x 22.000 = 44.000, pajak 10% = 4.400, total = 48.400
        tx = self.db.create_transaction(
            user_id=kasir["id"],
            cart_items=[{"product_id": created["id"], "quantity": 2}],
            cash_received=50000,
        )
        self.assertEqual(tx["subtotal"], Decimal("44000"))
        self.assertEqual(tx["tax_amount"], Decimal("4400"))
        self.assertEqual(tx["total"], Decimal("48400"))
        self.assertEqual(tx["change_amount"], Decimal("1600"))

        after_sale = self.db.get_product(created["id"])
        assert after_sale is not None
        self.assertEqual(after_sale["stock"], 6)

        detail = self.db.get_transaction_detail(tx["id"])
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["invoice_number"], tx["invoice_number"])
        self.assertEqual(len(detail["items"]), 1)

        report = self.db.get_daily_report(date.today())
        self.assertGreaterEqual(report["transaction_count"], 1)
        self.assertTrue(
            any(row["invoice_number"] == tx["invoice_number"] for row in report["transactions"])
        )

        # Produk yang sudah dipakai transaksi akan diarsipkan saat dihapus
        mode = self.db.delete_product(created["id"])
        self.assertEqual(mode, "archived")

        # Produk baru yang belum pernah dipakai transaksi dihapus permanen
        unused_sku = f"DEL-{uuid.uuid4().hex[:6].upper()}"
        unused = self.db.create_product(unused_sku, "Snack Sementara", "Camilan", 5000, 3)
        self.assertEqual(self.db.delete_product(unused["id"]), "deleted")
        self.assertIsNone(self.db.get_product(unused["id"]))

        # Duplikasi SKU harus menghasilkan DatabaseError
        with self.assertRaises(DatabaseError):
            self.db.create_product(sku, "Duplikat", "Minuman", 10000, 1)


if __name__ == "__main__":
    unittest.main()
