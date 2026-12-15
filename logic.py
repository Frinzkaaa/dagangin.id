from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import hmac
import re
import secrets
from typing import Iterable

TAX_RATE = Decimal("0.10")
PBKDF2_ITERATIONS = 200_000
MEMBER_TIERS: tuple[tuple[int, str], ...] = (
    (500_000, "500rb"),
    (1_000_000, "1Jt"),
    (3_000_000, "3Jt"),
    (5_000_000, "5Jt"),
)


def evaluate_member_progress(
    total_spent: Decimal | int | float | str,
    rewards_claimed: int = 0,
) -> dict:
    """Hitung progres milestone member secara berjenjang (500rb -> 1Jt -> 3Jt -> 5Jt)."""
    spent = max(0, int(round_rupiah(total_spent)))
    claimed = max(0, int(rewards_claimed))

    unlocked_count = sum(1 for threshold, _ in MEMBER_TIERS if spent >= threshold)
    rewards_available = max(0, unlocked_count - claimed)

    next_target: int | None = None
    next_short: str | None = None
    milestones: list[dict] = []
    for idx, (threshold, short) in enumerate(MEMBER_TIERS):
        if idx < unlocked_count:
            status = "unlocked"
        elif idx == unlocked_count:
            status = "active"
            next_target = threshold
            next_short = short
        else:
            status = "locked"
        milestones.append({"threshold": threshold, "short": short, "status": status})

    if next_target is None:
        progress_pct = 100
        remaining = 0
        group_key = "max"
    else:
        progress_pct = min(100, int(round((spent / next_target) * 100)))
        remaining = max(0, next_target - spent)
        group_key = str(next_target)

    return {
        "total_spent": spent,
        "unlocked_count": unlocked_count,
        "rewards_claimed": claimed,
        "rewards_available": rewards_available,
        "next_target": next_target,
        "next_short": next_short,
        "progress_pct": progress_pct,
        "remaining": remaining,
        "group_key": group_key,
        "milestones": milestones,
    }


def round_rupiah(amount: Decimal | int | float | str) -> Decimal:
    return Decimal(str(amount)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def format_rupiah(amount: Decimal | int | float | str) -> str:
    value = int(round_rupiah(amount))
    sign = "-" if value < 0 else ""
    return f"{sign}Rp{abs(value):,}".replace(",", ".")


def parse_rupiah(raw: str) -> Decimal:
    cleaned = re.sub(r"(?i)^rp\.?\s*", "", raw.strip())
    cleaned = cleaned.replace(".", "").replace(",", "").replace(" ", "")
    if not cleaned.isdigit():
        raise ValueError("Nominal harus berupa angka bulat positif.")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError("Format nominal tidak valid.") from exc


def hash_password(password: str, salt_hex: str | None = None) -> str:
    if not password:
        raise ValueError("Password tidak boleh kosong.")
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iters, salt_hex, expected = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iters)
        )
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def calculate_totals(
    line_totals: Iterable[Decimal | int | str],
    tax_rate: Decimal = TAX_RATE,
) -> tuple[Decimal, Decimal, Decimal]:
    subtotal = round_rupiah(sum((Decimal(str(v)) for v in line_totals), Decimal("0")))
    tax = round_rupiah(subtotal * Decimal(str(tax_rate)))
    return subtotal, tax, subtotal + tax


def calculate_change(total: Decimal | int | str, cash_received: Decimal | int | str) -> Decimal:
    total_dec = round_rupiah(total)
    cash_dec = round_rupiah(cash_received)
    if cash_dec < total_dec:
        raise ValueError(f"Uang diterima kurang {format_rupiah(total_dec - cash_dec)}.")
    return cash_dec - total_dec


@dataclass
class CartItem:
    product_id: int
    sku: str
    name: str
    unit_price: Decimal
    quantity: int
    available_stock: int

    @property
    def line_total(self) -> Decimal:
        return round_rupiah(self.unit_price * self.quantity)


class Cart:
    """Keranjang belanja kasir dengan batas stok dan pajak 10%."""

    def __init__(self, tax_rate: Decimal = TAX_RATE) -> None:
        self.tax_rate = Decimal(str(tax_rate))
        self._items: dict[int, CartItem] = {}

    @property
    def items(self) -> list[CartItem]:
        return list(self._items.values())

    @property
    def is_empty(self) -> bool:
        return not self._items

    @property
    def item_count(self) -> int:
        return sum(i.quantity for i in self._items.values())

    def totals(self) -> tuple[Decimal, Decimal, Decimal]:
        return calculate_totals((i.line_total for i in self._items.values()), self.tax_rate)

    @property
    def subtotal(self) -> Decimal:
        return self.totals()[0]

    @property
    def tax_amount(self) -> Decimal:
        return self.totals()[1]

    @property
    def total(self) -> Decimal:
        return self.totals()[2]

    def add_product(self, product: dict, quantity: int = 1) -> CartItem:
        if quantity <= 0:
            raise ValueError("Jumlah harus lebih dari 0.")

        pid = int(product["id"])
        stock = int(product["stock"])
        if stock <= 0:
            raise ValueError(f"Stok '{product['name']}' sedang habis.")

        existing = self._items.get(pid)
        new_qty = (existing.quantity if existing else 0) + quantity
        if new_qty > stock:
            raise ValueError(f"Stok '{product['name']}' hanya tersisa {stock}.")

        price = round_rupiah(product["price"])
        if existing:
            existing.quantity = new_qty
            existing.available_stock = stock
            existing.unit_price = price
            return existing

        item = CartItem(pid, str(product["sku"]), str(product["name"]), price, quantity, stock)
        self._items[pid] = item
        return item

    def set_quantity(self, product_id: int, quantity: int) -> None:
        item = self._items.get(product_id)
        if not item:
            return
        if quantity <= 0:
            del self._items[product_id]
            return
        if quantity > item.available_stock:
            raise ValueError(f"Stok '{item.name}' hanya tersisa {item.available_stock}.")
        item.quantity = quantity

    def remove_item(self, product_id: int) -> None:
        self._items.pop(product_id, None)

    def clear(self) -> None:
        self._items.clear()

    def calculate_change(self, cash_received: Decimal | int | str) -> Decimal:
        if self.is_empty:
            raise ValueError("Keranjang masih kosong.")
        cash = parse_rupiah(cash_received) if isinstance(cash_received, str) else cash_received
        return calculate_change(self.total, cash)

    def to_payload(self) -> list[dict]:
        return [{"product_id": i.product_id, "quantity": i.quantity} for i in self._items.values()]
