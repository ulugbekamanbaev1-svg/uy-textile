"""
Clear all orders and order items (test data cleanup).

Usage:
  python backend/scripts/clear_orders.py --yes

Safety:
- Requires explicit --yes flag.
- Prints counts before/after.
- Intended for removing test orders. Do NOT run on production without a backup/confirmation.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from sqlalchemy import func, select, text

# Allow running as: python backend/scripts/clear_orders.py
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import Order, OrderItem  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description="Clear all orders/order_items.")
    parser.add_argument("--yes", action="store_true", help="Actually delete data")
    args = parser.parse_args()

    async with AsyncSessionLocal() as db:
        orders_count = (await db.execute(select(func.count(Order.id)))).scalar() or 0
        items_count = (await db.execute(select(func.count(OrderItem.id)))).scalar() or 0
        print(f"Orders: {orders_count}")
        print(f"Order items: {items_count}")

        if not args.yes:
            print("Dry run. Re-run with --yes to delete all orders and order items.")
            return 1

        # Delete child rows first for DBs without FK cascade.
        await db.execute(text("DELETE FROM order_items"))
        await db.execute(text("DELETE FROM orders"))
        await db.commit()

        orders_after = (await db.execute(select(func.count(Order.id)))).scalar() or 0
        items_after = (await db.execute(select(func.count(OrderItem.id)))).scalar() or 0
        print(f"Deleted. Orders now: {orders_after}, order items now: {items_after}")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
