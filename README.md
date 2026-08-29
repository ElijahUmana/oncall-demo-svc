# checkout-svc rollback target

A zero-dependency Python checkout service with a reproducible performance regression. The healthy revision writes a cart in one database round trip. The incident revision changes that path to one round trip per item, so a 205-item cart crosses the six-second request deadline.

## Endpoints

- `POST /checkout/complete` persists an order and reports request latency.
- `GET /health` is healthy until a checkout deadline failure is observed.
- `GET /metrics` reports request count, error count, error rate, and measured p99.
- `GET /deploy` reports deploy ID, deployment time, and the checked-out git commit.

## Run

```bash
CHECKOUT_DEPLOY_ID=9921 \
CHECKOUT_DEPLOYED_AT=2026-08-29T14:30:00Z \
python3 -m checkout_service.app
```

## Test

```bash
./run-tests.sh
```

The regression test is intentionally present before the incident commit: it passes on the healthy revision, fails on the bad revision, and passes again after `git revert` applies the real remediation.
