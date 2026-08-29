from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path


class CheckoutHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary_directory = tempfile.TemporaryDirectory()
        database_path = str(Path(cls._temporary_directory.name) / "checkout.db")
        cls.port = 18088
        environment = os.environ.copy()
        environment.update(
            {
                "CHECKOUT_DATABASE_PATH": database_path,
                "CHECKOUT_DB_ROUND_TRIP_MS": "2",
                "CHECKOUT_REQUEST_OVERHEAD_MS": "5",
                "CHECKOUT_DEADLINE_MS": "20",
                "CHECKOUT_PORT": str(cls.port),
                "CHECKOUT_DEPLOY_ID": "test-deploy",
            }
        )
        cls.process = subprocess.Popen(
            [sys.executable, "-m", "checkout_service.app"],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/health"):
                    return
            except urllib.error.URLError:
                time.sleep(0.02)
        stdout, stderr = cls.process.communicate(timeout=1)
        raise RuntimeError(f"service did not start\nstdout={stdout}\nstderr={stderr}")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.process.terminate()
        cls.process.wait(timeout=5)
        if cls.process.stdout is not None:
            cls.process.stdout.close()
        if cls.process.stderr is not None:
            cls.process.stderr.close()
        cls._temporary_directory.cleanup()

    def _json_request(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> tuple[int, dict[str, object]]:
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    def test_checkout_health_metrics_and_deploy_metadata(self) -> None:
        payload = {
            "order_id": "http-order",
            "items": [{"sku": f"sku-{index:03d}", "quantity": 1} for index in range(200)],
        }
        status, checkout = self._json_request("POST", "/checkout/complete", payload)
        health_status, health = self._json_request("GET", "/health")
        metrics_status, metrics = self._json_request("GET", "/metrics")
        deploy_status, deploy = self._json_request("GET", "/deploy")

        self.assertEqual(status, 201)
        self.assertEqual(checkout["status"], "completed")
        self.assertEqual(checkout["item_count"], 200)
        self.assertLess(checkout["latency_ms"], 20)
        self.assertEqual(health_status, 200)
        self.assertEqual(health["status"], "healthy")
        self.assertEqual(metrics_status, 200)
        self.assertEqual(metrics["checkout_requests_total"], 1)
        self.assertEqual(metrics["checkout_errors_total"], 0)
        self.assertLess(metrics["checkout_p99_ms"], 20)
        self.assertEqual(deploy_status, 200)
        self.assertEqual(deploy["deploy_id"], "test-deploy")
        self.assertRegex(deploy["commit"], r"^(unversioned|[0-9a-f]{40})$")


if __name__ == "__main__":
    unittest.main()
