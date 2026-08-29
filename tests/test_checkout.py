from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from checkout_service.orders import CheckoutService, OrderItem, OrderRepository


class CheckoutServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary_directory.cleanup)
        database_path = str(Path(self._temporary_directory.name) / "checkout.db")
        self.repository = OrderRepository(database_path, round_trip_seconds=0.002)
        self.service = CheckoutService(
            self.repository,
            deadline_seconds=0.020,
            request_overhead_seconds=0.005,
        )

    def test_large_cart_completes_within_deadline(self) -> None:
        items = [OrderItem(sku=f"sku-{index:03d}", quantity=1) for index in range(10)]

        started_at = time.monotonic()
        elapsed_seconds = self.service.complete("order-large", items)
        wall_seconds = time.monotonic() - started_at

        self.assertLess(elapsed_seconds, 0.020)
        self.assertLess(wall_seconds, 0.020)
        self.assertEqual(self.repository.count_items("order-large"), 10)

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
