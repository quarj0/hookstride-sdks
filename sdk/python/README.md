# Hookstride SDK for Python

Send webhook events from a Python backend and verify signed Hookstride deliveries. The SDK supports Python 3.11 and later, has no runtime dependencies, and uses the proposed distribution name `hookstride`. It is separate from the [Hookstride CLI](https://pypi.org/project/hookstride-cli/).

## Install the unreleased candidate locally

```sh
python -m pip install /path/to/hookstride-sdks/sdk/python
```

The import name is `hookstride`. See the [developer quickstart](https://hookstride.com/docs#quickstart) to create a project delivery API key and a destination.

## Send an event

```python
import os

from hookstride import Hookstride

client = Hookstride(os.environ["HOOKSTRIDE_API_KEY"])
result = client.send_event(
    endpoint=os.environ["HOOKSTRIDE_DESTINATION_ID"],
    event_type="order.paid",
    payload={"order_id": "ord_123"},
    idempotency_key="order-paid:ord_123",
)

print(result.event["id"])
```

Use a destination from the same project as the API key. A returned event ID means Hookstride accepted the event, not that your destination received it. `result.created` is false when the same event was already accepted. If a submission times out, retry with the same idempotency key and unchanged data; conflicting reuse raises `HookstrideError` with HTTP status 409. The client is synchronous and does not retry automatically.

## API version selection

The candidate defaults to API v2 for canonical production and development. It
must not be published or used against production before the v2 cutover is
verified. To select v2 explicitly, use the development key and origin:

```python
dev = Hookstride(os.environ["HOOKSTRIDE_DEV_API_KEY"],
                  base_url="https://api-dev.hookstride.com", api_version="v2")
```

Other trusted HTTPS origins default to v1 unless `api_version` is explicitly
set to `"v1"` or `"v2"`. The SDK limits serialized UTF-8 JSON payloads to
64 KiB for v1 and 256 KiB for v2. After an uncertain request, reuse the same
origin, API version, idempotency key and unchanged data. It never follows
redirects, switches API versions or automatically resubmits.

## Verify a signed webhook

Verify the original body bytes before decoding or re-serializing JSON. This FastAPI example authenticates the default Hookstride envelope. FastAPI is a dependency of the example, not of the SDK.

```python
import os

from fastapi import FastAPI, HTTPException, Request, Response
from hookstride import verify_delivery

app = FastAPI()


@app.post("/webhooks/hookstride", status_code=204)
async def receive_hookstride(request: Request) -> Response:
    event = verify_delivery(
        body=await request.body(),
        timestamp=request.headers.get("X-Webhook-Timestamp"),
        signature=request.headers.get("X-Webhook-Signature"),
        webhook_id=request.headers.get("X-Webhook-Id"),
        signing_secret=os.environ["HOOKSTRIDE_SIGNING_SECRET"],
    )
    if event is None:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    # In your application, record event["id"] and apply the change atomically.
    return Response(status_code=204)
```

The verifier accepts timestamps within five minutes by default. Use the destination signing secret on the receiver, not the project delivery API key. For raw or mapped payloads, use `verify_signature` to authenticate the bytes. If your handler needs an event ID for deduplication, include `event.id` in the signed payload mapping; the ID header alone is not authenticated for raw or mapped payloads.

Read the [receiving guide](https://hookstride.com/docs#receive-webhooks) for header details and payload formats. The Python SDK is licensed under MIT.

### Credit exhaustion receipts

Only API v2 advertises `X-Hookstride-Accept-Held-Events: 1`. API v1 accepts
200/201 and does not negotiate held receipts. A new v2 HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; never generate a different key merely because the request was
uncertain. `created` is true for new 201/202 receipts, not proof of delivery.
