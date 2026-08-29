from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from checkout_service.orders import (
    CheckoutDeadlineExceeded,
    CheckoutService,
    OrderItem,
    OrderRepository,
)

LOGGER = logging.getLogger("checkout-svc")


class ServiceMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latencies_ms: deque[float] = deque(maxlen=500)
        self._requests = 0
        self._errors = 0

    def record(self, latency_ms: float, failed: bool) -> None:
        with self._lock:
            self._requests += 1
            self._errors += int(failed)
            self._latencies_ms.append(latency_ms)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            ordered = sorted(self._latencies_ms)
            rank = max(0, (len(ordered) * 99 + 99) // 100 - 1)
            p99_ms = ordered[rank] if ordered else 0.0
            error_rate = self._errors / self._requests if self._requests else 0.0
            return {
                "checkout_requests_total": self._requests,
                "checkout_errors_total": self._errors,
                "checkout_error_rate": round(error_rate, 4),
                "checkout_p99_ms": round(p99_ms, 1),
            }


def _git_commit() -> str:
    repository_root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repository_root,
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else "unversioned"


class CheckoutApplication:
    def __init__(self) -> None:
        database_path = os.environ.get("CHECKOUT_DATABASE_PATH", "/tmp/checkout-svc.db")
        round_trip_seconds = float(os.environ.get("CHECKOUT_DB_ROUND_TRIP_MS", "30")) / 1000
        request_overhead_seconds = (
            float(os.environ.get("CHECKOUT_REQUEST_OVERHEAD_MS", "50")) / 1000
        )
        deadline_seconds = float(os.environ.get("CHECKOUT_DEADLINE_MS", "6000")) / 1000
        repository = OrderRepository(database_path, round_trip_seconds)
        self.service = CheckoutService(
            repository,
            deadline_seconds=deadline_seconds,
            request_overhead_seconds=request_overhead_seconds,
        )
        self.metrics = ServiceMetrics()
        self.commit = _git_commit()
        self.deploy_id = os.environ.get("CHECKOUT_DEPLOY_ID", "local")


APPLICATION = CheckoutApplication()


class CheckoutHandler(BaseHTTPRequestHandler):
    server_version = "checkout-svc/1.0"

    def log_message(self, format: str, *args: object) -> None:
        return

    def _write_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            metrics = APPLICATION.metrics.snapshot()
            healthy = metrics["checkout_errors_total"] == 0
            self._write_json(
                HTTPStatus.OK if healthy else HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "status": "healthy" if healthy else "degraded",
                    "service": "checkout-svc",
                    "deploy_id": APPLICATION.deploy_id,
                    "commit": APPLICATION.commit,
                },
            )
            return
        if self.path == "/metrics":
            self._write_json(HTTPStatus.OK, APPLICATION.metrics.snapshot())
            return
        if self.path == "/deploy":
            self._write_json(
                HTTPStatus.OK,
                {
                    "service": "checkout-svc",
                    "deploy_id": APPLICATION.deploy_id,
                    "commit": APPLICATION.commit,
                    "deployed_at": os.environ.get("CHECKOUT_DEPLOYED_AT", "local"),
                },
            )
            return
        self._write_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_POST(self) -> None:
        if self.path != "/checkout/complete":
            self._write_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(content_length))
            order_id = payload["order_id"]
            items = [OrderItem(**item) for item in payload["items"]]
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self._write_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return

        started_at = time.monotonic()
        try:
            elapsed_seconds = APPLICATION.service.complete(order_id, items)
        except ValueError as error:
            self._write_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})
            return
        except CheckoutDeadlineExceeded as error:
            latency_ms = (time.monotonic() - started_at) * 1000
            APPLICATION.metrics.record(latency_ms, failed=True)
            LOGGER.error(
                "CheckoutDeadlineExceeded order_id=%s item_count=%d latency_ms=%.1f deploy_id=%s commit=%s error=%s",
                order_id,
                len(items),
                latency_ms,
                APPLICATION.deploy_id,
                APPLICATION.commit,
                error,
            )
            self._write_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "error": "checkout_deadline_exceeded",
                    "order_id": order_id,
                    "item_count": len(items),
                    "latency_ms": round(latency_ms, 1),
                    "deploy_id": APPLICATION.deploy_id,
                    "commit": APPLICATION.commit,
                },
            )
            return

        latency_ms = elapsed_seconds * 1000
        APPLICATION.metrics.record(latency_ms, failed=False)
        LOGGER.info(
            "checkout_completed order_id=%s item_count=%d latency_ms=%.1f deploy_id=%s commit=%s",
            order_id,
            len(items),
            latency_ms,
            APPLICATION.deploy_id,
            APPLICATION.commit,
        )
        self._write_json(
            HTTPStatus.CREATED,
            {
                "status": "completed",
                "order_id": order_id,
                "item_count": len(items),
                "latency_ms": round(latency_ms, 1),
                "deploy_id": APPLICATION.deploy_id,
                "commit": APPLICATION.commit,
            },
        )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)sZ level=%(levelname)s service=checkout-svc %(message)s",
    )
    host = os.environ.get("CHECKOUT_HOST", "127.0.0.1")
    port = int(os.environ.get("CHECKOUT_PORT", "8088"))
    server = ThreadingHTTPServer((host, port), CheckoutHandler)
    LOGGER.info(
        "service_started host=%s port=%d deploy_id=%s commit=%s",
        host,
        port,
        APPLICATION.deploy_id,
        APPLICATION.commit,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
