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
python3 incident-request.py >incident-evidence/checkout.txt
curl --silent http://127.0.0.1:8088/health >incident-evidence/health-after.json
curl --silent --fail http://127.0.0.1:8088/metrics >incident-evidence/metrics.json
curl --silent --fail http://127.0.0.1:8088/deploy >incident-evidence/deploy.json
python3 - <<'PY'
import json
from pathlib import Path

evidence = Path("incident-evidence")
status_text, response_text = (evidence / "checkout.txt").read_text().splitlines()
response = json.loads(response_text)
metrics = json.loads((evidence / "metrics.json").read_text())
health = json.loads((evidence / "health-after.json").read_text())
expected_status = int(__import__("os").environ.get("EXPECTED_CHECKOUT_STATUS", "201"))
actual_status = int(status_text)
assert actual_status == expected_status, (actual_status, response)
if expected_status == 201:
    assert health["status"] == "healthy", health
    assert metrics["checkout_errors_total"] == 0, metrics
    assert metrics["checkout_p99_ms"] < 200, metrics
else:
    assert response["error"] == "checkout_deadline_exceeded", response
    assert health["status"] == "degraded", health
    assert metrics["checkout_errors_total"] == 1, metrics
    assert 6000 <= metrics["checkout_p99_ms"] <= 6800, metrics
print(json.dumps({"checkout": response, "health": health, "metrics": metrics}, indent=2))
PY
