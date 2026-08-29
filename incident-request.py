#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

item_count = int(sys.argv[1]) if len(sys.argv) > 1 else 200
order_id = sys.argv[2] if len(sys.argv) > 2 else "INC-4821-large-cart"
payload = {
    "order_id": order_id,
    "items": [{"sku": f"sku-{index:03d}", "quantity": 1} for index in range(item_count)],
}
request = urllib.request.Request(
    "http://127.0.0.1:8088/checkout/complete",
    data=json.dumps(payload).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    response = urllib.request.urlopen(request)
except urllib.error.HTTPError as error:
    response = error
with response:
    print(response.status)
    print(response.read().decode())
