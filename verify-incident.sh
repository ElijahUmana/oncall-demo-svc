#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
rm -rf incident-evidence
mkdir incident-evidence
CHECKOUT_DATABASE_PATH="$PWD/incident-evidence/checkout.db" \
CHECKOUT_DEPLOY_ID="${CHECKOUT_DEPLOY_ID:-9921}" \
CHECKOUT_DEPLOYED_AT="${CHECKOUT_DEPLOYED_AT:-2026-08-29T14:30:00Z}" \
python3 -m checkout_service.app \
  >incident-evidence/service.stdout.log \
  2>incident-evidence/service.stderr.log &
service_pid=$!
trap 'kill "$service_pid" 2>/dev/null || true; wait "$service_pid" 2>/dev/null || true' EXIT
for _ in {1..100}; do
  if curl --silent --fail http://127.0.0.1:8088/health >incident-evidence/health-before.json; then
    break
  fi
  sleep 0.05
done
for request_number in {1..22}; do
  python3 incident-request.py 1 "INC-4821-normal-$request_number" >>incident-evidence/checkouts.txt
done
for request_number in {1..3}; do
  python3 incident-request.py 200 "INC-4821-large-$request_number" >>incident-evidence/checkouts.txt
done
curl --silent http://127.0.0.1:8088/health >incident-evidence/health-after.json
curl --silent --fail http://127.0.0.1:8088/metrics >incident-evidence/metrics.json
curl --silent --fail http://127.0.0.1:8088/deploy >incident-evidence/deploy.json
python3 - <<'PY'
import json
from pathlib import Path

evidence = Path("incident-evidence")
lines = (evidence / "checkouts.txt").read_text().splitlines()
responses = [json.loads(lines[index + 1]) for index in range(0, len(lines), 2)]
statuses = [int(lines[index]) for index in range(0, len(lines), 2)]
metrics = json.loads((evidence / "metrics.json").read_text())
health = json.loads((evidence / "health-after.json").read_text())
expected_status = int(__import__("os").environ.get("EXPECTED_CHECKOUT_STATUS", "201"))
expected_statuses = [201] * 25 if expected_status == 201 else [201] * 22 + [503] * 3
assert statuses == expected_statuses, (statuses, responses)
assert metrics["checkout_requests_total"] == 25, metrics
if expected_status == 201:
    assert health["status"] == "healthy", health
    assert metrics["checkout_errors_total"] == 0, metrics
    assert metrics["checkout_error_rate"] == 0.0, metrics
    assert metrics["checkout_p99_ms"] < 1000, metrics
else:
    assert all(response["error"] == "checkout_deadline_exceeded" for response in responses[-3:]), responses[-3:]
    assert health["status"] == "degraded", health
    assert metrics["checkout_errors_total"] == 3, metrics
    assert metrics["checkout_error_rate"] == 0.12, metrics
    assert 6200 <= metrics["checkout_p99_ms"] <= 7500, metrics
print(json.dumps({"checkouts": responses, "health": health, "metrics": metrics}, indent=2))
PY
