from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from checkout_service.orders import CheckoutService, OrderItem, OrderRepository


class CheckoutServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary_directory.cleanup)
        self.database_path = str(Path(self._temporary_directory.name) / "checkout.db")
        self.round_trips: list[float] = []
        self.repository = OrderRepository(
            self.database_path,
            round_trip_seconds=0.002,
            sleep=self.round_trips.append,
        )
        self.service = CheckoutService(
            self.repository,
            deadline_seconds=0.020,
            request_overhead_seconds=0.005,
        )

    def test_large_cart_completes_with_one_database_round_trip(self) -> None:
        items = [OrderItem(sku=f"sku-{index:03d}", quantity=1) for index in range(200)]

        elapsed_seconds = self.service.complete("order-large", items)

        self.assertLess(elapsed_seconds, 0.020)
        self.assertEqual(self.round_trips, [0.002])
        self.assertEqual(self.repository.count_items("order-large"), 200)

    def test_exact_retry_is_idempotent(self) -> None:
        items = [OrderItem(sku="sku-001", quantity=1), OrderItem(sku="sku-002", quantity=2)]

        self.service.complete("order-retry", items)
        self.service.complete("order-retry", items)

        self.assertEqual(self.repository.count_items("order-retry"), 2)

    def test_changed_retry_is_rejected_without_modifying_items(self) -> None:
        original = [OrderItem(sku="sku-001", quantity=1)]
        self.service.complete("order-changed", original)

        with self.assertRaisesRegex(ValueError, "order_id already exists"):
            self.service.complete("order-changed", [OrderItem(sku="sku-001", quantity=2)])

        with closing(sqlite3.connect(self.database_path)) as connection:
            quantity = connection.execute(
                "SELECT quantity FROM order_items WHERE order_id = ?",
                ("order-changed",),
            ).fetchone()[0]
        self.assertEqual(quantity, 1)

    def test_bulk_write_rolls_back_on_insert_failure(self) -> None:
        items = [OrderItem(sku=f"sku-{index:03d}", quantity=1) for index in range(200)]
        with closing(self.repository._connect()) as connection, connection:
            connection.execute(
                """
                CREATE TRIGGER fail_bulk_insert
                BEFORE INSERT ON order_items
                WHEN NEW.sku = 'sku-100'
                BEGIN
                    SELECT RAISE(ABORT, 'injected bulk failure');
                END
                """
            )

        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected bulk failure"):
            self.service.complete("order-failed", items)

        self.assertEqual(self.repository.count_items("order-failed"), 0)

    def test_empty_cart_is_rejected_without_writes(self) -> None:
        with self.assertRaisesRegex(ValueError, "items must not be empty"):
            self.service.complete("order-empty", [])
        self.assertEqual(self.repository.count_items("order-empty"), 0)

    def test_duplicate_skus_are_rejected_without_partial_writes(self) -> None:
        items = [OrderItem(sku="same", quantity=1), OrderItem(sku="same", quantity=2)]
        with self.assertRaisesRegex(ValueError, "item skus must be unique"):
            self.service.complete("order-duplicate", items)
        self.assertEqual(self.repository.count_items("order-duplicate"), 0)


if __name__ == "__main__":
    unittest.main()
