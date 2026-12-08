# Hookstride SDK for Python

Send events to Hookstride and verify signed deliveries in a Python application. The SDK supports Python 3.11 and later and has no runtime dependencies. It is separate from the Hookstride CLI.

The SDK is not published to PyPI. To try it from a repository checkout, run `python -m pip install ./sdk/python` from the repository root.

## Send an event

```python
import os

from hookstride import Hookstride

client = Hookstride(os.environ["HOOKSTRIDE_API_KEY"])
result = client.send_event(
    endpoint=os.environ["HOOKSTRIDE_DESTINATION_ID"],
    event_type="order.paid",
    payload={"order_id": "123"},
    idempotency_key="order-123-paid",
)
print(result.event["id"], result.created)
```

Use a project delivery API key and a destination in that project. `created` is true when an event is newly accepted and false when an earlier submission matches. Acceptance queues delivery; it does not confirm that the destination received the event. If a request times out, retry with the same key and event data. A conflicting reuse raises `HookstrideError` with status 409. The client is synchronous and does not retry automatically.

## Verify a delivery

Pass the request bytes **before** parsing JSON. This example assumes a framework with a case-insensitive header mapping:

```python
import os

from hookstride import verify_delivery

envelope = verify_delivery(
    body=raw_request_body,
    timestamp=headers.get("X-Webhook-Timestamp"),
    signature=headers.get("X-Webhook-Signature"),
    webhook_id=headers.get("X-Webhook-Id"),
    signing_secret=os.environ["HOOKSTRIDE_SIGNING_SECRET"],
)
if envelope is None:
    # Respond with an authentication error and do not process the request.
    ...
else:
    # Record envelope["id"] and apply business changes atomically.
    ...
```

The default tolerance is five minutes. For a raw or mapped body, use `verify_signature` with the same raw bytes, timestamp, signature, and secret. It validates the bytes but not an event ID. For mapped bodies that need a stable Hookstride ID, include `event.id` in the mapping and use that verified value rather than the unsigned header.

To run the offline tests after installation: `python -m unittest discover -s sdk/python/tests -v`.
