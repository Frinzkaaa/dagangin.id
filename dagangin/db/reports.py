"""Operasi database untuk laporan penjualan & laporan komprehensif."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import psycopg

from dagangin.logic import evaluate_member_progress, round_rupiah


class ReportsMixin:
    def get_daily_report(self, target_date: date | None = None) -> dict:
        return self.get_sales_report("day", target_date)

    def get_sales_report(self, period: str = "day", target_date: date | None = None) -> dict:
        with self._cursor() as cur:
            return self._fetch_sales_report(cur, period=period, target_date=target_date)

    def _fetch_sales_report(
        self, cur: psycopg.Cursor, period: str = "day", target_date: date | None = None
    ) -> dict:
        end_date = target_date or date.today()
        if period not in ("day", "7d", "1m", "1y"):
            period = "day"

        if period == "day":
            start_date = end_date
        elif period == "7d":
            start_date = end_date - timedelta(days=6)
        elif period == "1m":
            start_date = end_date - timedelta(days=29)
        else:
            end_ym = end_date.year * 12 + (end_date.month - 1)
            start_ym = end_ym - 11
            start_date = date(start_ym // 12, start_ym % 12 + 1, 1)

        start_dt = datetime.combine(start_date, time.min).astimezone()
        end_dt = datetime.combine(end_date + timedelta(days=1), time.min).astimezone()

        cur.execute(
            """
            SELECT COUNT(id) AS transaction_count,
                   COALESCE(SUM(subtotal), 0) AS total_subtotal,
                   COALESCE(SUM(tax_amount), 0) AS total_tax,
                   COALESCE(SUM(total), 0) AS total_revenue
            FROM transactions
            WHERE created_at >= %s AND created_at < %s AND status != 'cancelled'
            """,
            (start_dt, end_dt),
        )
        summary = dict(cur.fetchone())

        cur.execute(
            """
            SELECT t.id, t.invoice_number, t.created_at, u.full_name AS cashier_name,
                   t.status, t.payment_method,
                   COALESCE(SUM(ti.quantity), 0) AS item_count, t.total
            FROM transactions t
            JOIN users u ON u.id = t.user_id
            LEFT JOIN transaction_items ti ON ti.transaction_id = t.id
            WHERE t.created_at >= %s AND t.created_at < %s
            GROUP BY t.id, u.full_name
            ORDER BY t.created_at DESC
            """,
            (start_dt, end_dt),
        )
        transactions = [dict(r) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT ti.product_name, SUM(ti.quantity) AS qty_sold, SUM(ti.line_total) AS revenue
            FROM transaction_items ti
            JOIN transactions t ON t.id = ti.transaction_id
            WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
            GROUP BY ti.product_name
            ORDER BY qty_sold DESC, revenue DESC
            """,
            (start_dt, end_dt),
        )
        top_products = [dict(r) for r in cur.fetchall()]

        # Total item terjual dihitung langsung dari top_products (hemat 1 round-trip SQL!)
        total_items = sum(int(p["qty_sold"]) for p in top_products)
        active_txs = [tx for tx in transactions if tx.get("status") != "cancelled"]
        series = self._build_sales_series(period, start_date, end_date, active_txs)
        range_label = (
            end_date.strftime("%d/%m/%Y")
            if period == "day"
            else f"{start_date.strftime('%d/%m/%Y')} - {end_date.strftime('%d/%m/%Y')}"
        )

        return {
            "period": period,
            "date": end_date,
            "start_date": start_date,
            "end_date": end_date,
            "range_label": range_label,
            "transaction_count": int(summary["transaction_count"]),
            "total_items_sold": total_items,
            "total_subtotal": round_rupiah(summary["total_subtotal"]),
            "total_tax": round_rupiah(summary["total_tax"]),
            "total_revenue": round_rupiah(summary["total_revenue"]),
            "transactions": transactions,
            "top_products": top_products,
            "series": series,
        }

    @staticmethod
    def _build_sales_series(
        period: str, start_date: date, end_date: date, transactions: list[dict]
    ) -> list[dict]:
        month_abbr = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        day_abbr = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

        buckets: dict[object, list[int]] = {}
        for tx in transactions:
            dt = tx["created_at"].astimezone() if tx["created_at"].tzinfo else tx["created_at"]
            rev = int(round_rupiah(tx["total"]))
            if period == "day":
                key: object = (dt.hour // 3) * 3
            elif period == "1y":
                key = (dt.year, dt.month)
            else:
                key = dt.date()
            entry = buckets.setdefault(key, [0, 0])
            entry[0] += rev
            entry[1] += 1

        series: list[dict] = []
        if period == "day":
            for hour in range(0, 24, 3):
                rev, cnt = buckets.get(hour, [0, 0])
                series.append({
                    "label": f"{hour:02d}:00",
                    "tooltip": f"{hour:02d}:00-{hour + 3:02d}:00",
                    "revenue": rev,
                    "tx_count": cnt,
                })
        elif period == "1y":
            end_ym = end_date.year * 12 + (end_date.month - 1)
            for offset in range(11, -1, -1):
                ym = end_ym - offset
                y, m = ym // 12, ym % 12 + 1
                rev, cnt = buckets.get((y, m), [0, 0])
                series.append({
                    "label": month_abbr[m - 1],
                    "tooltip": f"{month_abbr[m - 1]} {y}",
                    "revenue": rev,
                    "tx_count": cnt,
                })
        else:
            total_days = (end_date - start_date).days + 1
            for offset in range(total_days):
                d = start_date + timedelta(days=offset)
                rev, cnt = buckets.get(d, [0, 0])
                label = day_abbr[d.weekday()] if period == "7d" else f"{d.day} {month_abbr[d.month - 1]}"
                series.append({
                    "label": label,
                    "tooltip": f"{d.day} {month_abbr[d.month - 1]} {d.year}",
                    "revenue": rev,
                    "tx_count": cnt,
                })
        return series

    def get_comprehensive_report(
        self, period: str = "day", target_date: date | None = None
    ) -> dict:
        """Laporan komprehensif: Penjualan, Stok, Pesanan/Pembatalan, Kasir, & Member dalam 1 koneksi."""
        low_limit = self.get_settings()["low_stock_threshold"]

        with self._cursor() as cur:
            sales = self._fetch_sales_report(cur, period=period, target_date=target_date)
            start_dt = datetime.combine(sales["start_date"], time.min).astimezone()
            end_dt = datetime.combine(sales["end_date"] + timedelta(days=1), time.min).astimezone()

            cur.execute(
                """
                SELECT COALESCE(NULLIF(payment_method, ''), 'Tunai') AS method,
                       COUNT(id) AS tx_count,
                       COALESCE(SUM(total), 0) AS revenue
                FROM transactions
                WHERE created_at >= %s AND created_at < %s AND status != 'cancelled'
                GROUP BY method
                ORDER BY revenue DESC
                """,
                (start_dt, end_dt),
            )
            payment_breakdown = [
                {"method": r["method"], "tx_count": int(r["tx_count"]), "revenue": round_rupiah(r["revenue"])}
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT COALESCE(NULLIF(order_type, ''), 'Dine In') AS order_type,
                       COUNT(id) AS tx_count,
                       COALESCE(SUM(total), 0) AS revenue
                FROM transactions
                WHERE created_at >= %s AND created_at < %s AND status != 'cancelled'
                GROUP BY order_type
                ORDER BY revenue DESC
                """,
                (start_dt, end_dt),
            )
            order_type_breakdown = [
                {"order_type": r["order_type"], "tx_count": int(r["tx_count"]), "revenue": round_rupiah(r["revenue"])}
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT COALESCE(p.category, 'Umum') AS category,
                       COALESCE(SUM(ti.quantity), 0) AS qty_sold,
                       COALESCE(SUM(ti.line_total), 0) AS revenue
                FROM transaction_items ti
                JOIN transactions t ON t.id = ti.transaction_id
                LEFT JOIN products p ON p.id = ti.product_id
                WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
                GROUP BY COALESCE(p.category, 'Umum')
                ORDER BY revenue DESC
                """,
                (start_dt, end_dt),
            )
            category_sales = [
                {"category": r["category"], "qty_sold": int(r["qty_sold"]), "revenue": round_rupiah(r["revenue"])}
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT status, COUNT(id) AS cnt, COALESCE(SUM(total), 0) AS amount
                FROM transactions
                WHERE created_at >= %s AND created_at < %s
                GROUP BY status
                """,
                (start_dt, end_dt),
            )
            status_map = {r["status"]: {"count": int(r["cnt"]), "amount": round_rupiah(r["amount"])} for r in cur.fetchall()}
            order_stats = {
                "completed": status_map.get("completed", {"count": 0, "amount": Decimal("0")}),
                "in_progress": status_map.get("in_progress", {"count": 0, "amount": Decimal("0")}),
                "cancelled": status_map.get("cancelled", {"count": 0, "amount": Decimal("0")}),
            }
            total_orders_all = sum(v["count"] for v in order_stats.values())
            order_stats["total_all"] = total_orders_all
            order_stats["cancel_rate"] = (
                round((order_stats["cancelled"]["count"] / total_orders_all) * 100, 1)
                if total_orders_all
                else 0.0
            )

            cur.execute(
                """
                SELECT t.id, t.invoice_number, t.created_at, u.full_name AS cashier_name,
                       t.customer_name, t.table_number, t.order_type, t.payment_method,
                       COALESCE(SUM(ti.quantity), 0) AS item_count, t.total
                FROM transactions t
                JOIN users u ON u.id = t.user_id
                LEFT JOIN transaction_items ti ON ti.transaction_id = t.id
                WHERE t.created_at >= %s AND t.created_at < %s AND t.status = 'cancelled'
                GROUP BY t.id, u.full_name
                ORDER BY t.created_at DESC
                """,
                (start_dt, end_dt),
            )
            cancelled_orders = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT p.id, p.sku, p.name, p.category, p.price, p.stock,
                       (p.price * p.stock) AS stock_value,
                       COALESCE(sold.qty_sold, 0) AS period_sold
                FROM products p
                LEFT JOIN (
                    SELECT ti.product_id, SUM(ti.quantity) AS qty_sold
                    FROM transaction_items ti
                    JOIN transactions t ON t.id = ti.transaction_id
                    WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
                    GROUP BY ti.product_id
                ) sold ON sold.product_id = p.id
                WHERE p.is_active = TRUE
                ORDER BY p.stock ASC, period_sold DESC, p.name ASC
                """,
                (start_dt, end_dt),
            )
            inventory_items = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT u.full_name AS cashier_name, u.role,
                       COUNT(t.id) FILTER (WHERE t.status != 'cancelled') AS valid_count,
                       COUNT(t.id) FILTER (WHERE t.status = 'cancelled') AS cancelled_count,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled' AND t.payment_method = 'Tunai'), 0) AS cash_total,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled' AND t.payment_method != 'Tunai'), 0) AS non_cash_total,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled'), 0) AS total_sales
                FROM users u
                LEFT JOIN transactions t
                  ON t.user_id = u.id AND t.created_at >= %s AND t.created_at < %s
                GROUP BY u.id, u.full_name, u.role
                ORDER BY total_sales DESC, u.full_name ASC
                """,
                (start_dt, end_dt),
            )
            cashier_performance = []
            for r in cur.fetchall():
                vc = int(r["valid_count"])
                tot = round_rupiah(r["total_sales"])
                cashier_performance.append({
                    "cashier_name": r["cashier_name"],
                    "role": r["role"],
                    "valid_count": vc,
                    "cancelled_count": int(r["cancelled_count"]),
                    "cash_total": round_rupiah(r["cash_total"]),
                    "non_cash_total": round_rupiah(r["non_cash_total"]),
                    "total_sales": tot,
                    "avg_ticket": int(tot / vc) if vc else 0,
                })

            cur.execute(
                """
                SELECT c.id, c.name, c.phone, c.total_spent, c.rewards_claimed,
                       COUNT(t.id) FILTER (WHERE t.status != 'cancelled') AS period_tx,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled'), 0) AS period_spent
                FROM customers c
                LEFT JOIN transactions t
                  ON t.customer_id = c.id AND t.created_at >= %s AND t.created_at < %s
                GROUP BY c.id
                ORDER BY period_spent DESC, c.total_spent DESC
                """,
                (start_dt, end_dt),
            )
            member_rows = []
            total_rewards_ready = 0
            total_rewards_claimed = 0
            member_period_tx = 0
            for r in cur.fetchall():
                prog = evaluate_member_progress(r["total_spent"], r["rewards_claimed"])
                total_rewards_ready += prog["rewards_available"]
                total_rewards_claimed += prog["rewards_claimed"]
                member_period_tx += int(r["period_tx"])
                member_rows.append({
                    "id": r["id"],
                    "name": r["name"],
                    "phone": r["phone"],
                    "total_spent": round_rupiah(r["total_spent"]),
                    "period_tx": int(r["period_tx"]),
                    "period_spent": round_rupiah(r["period_spent"]),
                    "progress": prog,
                })

        inventory_summary = {
            "total_sku": len(inventory_items),
            "total_units": sum(int(i["stock"]) for i in inventory_items),
            "total_valuation": round_rupiah(sum((Decimal(str(i["stock_value"])) for i in inventory_items), Decimal("0"))),
            "low_count": sum(1 for i in inventory_items if 0 < int(i["stock"]) <= low_limit),
            "empty_count": sum(1 for i in inventory_items if int(i["stock"]) == 0),
            "low_threshold": low_limit,
        }
        member_summary = {
            "total_members": len(member_rows),
            "period_member_tx": member_period_tx,
            "member_tx_share": round((member_period_tx / sales["transaction_count"]) * 100, 1) if sales["transaction_count"] else 0.0,
            "rewards_ready": total_rewards_ready,
            "rewards_claimed": total_rewards_claimed,
        }

        return {
            "sales": sales,
            "payment_breakdown": payment_breakdown,
            "order_type_breakdown": order_type_breakdown,
            "category_sales": category_sales,
            "order_stats": order_stats,
            "cancelled_orders": cancelled_orders,
            "inventory_summary": inventory_summary,
            "inventory_items": inventory_items,
            "cashier_performance": cashier_performance,
            "member_summary": member_summary,
            "members": member_rows,
        }
