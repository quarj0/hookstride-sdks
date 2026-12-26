# Hookstride SDK for Rust

This server-side SDK is a development preview and is not published to crates.io. Use a Cargo path dependency on `sdk/rust` in a checkout you control.

## Send an event

From an async Rust service (for example, one using Tokio):

```rust
use hookstride::{Hookstride, SendEvent};
use serde_json::json;

let api_key = std::env::var("HOOKSTRIDE_API_KEY")?;
let destination = std::env::var("HOOKSTRIDE_DESTINATION_ID")?;
let client = Hookstride::new(&api_key)?;
let payload = json!({"order_id": "order_123"});

let accepted = client.send_event(SendEvent {
    endpoint: &destination,
    event_type: "order.completed",
    payload: &payload,
    idempotency_key: "order_123-completed",
}).await?;

println!("Accepted event: {}", accepted.event.id);
```

Use your project's delivery API key, not a Control API token or receiving signing secret. Reuse the same idempotency key and payload if you retry the same business event. A successful call means Hookstride accepted the event; check Delivery Logs for the receiver's result. A 200 indicates an existing idempotent submission; a 201 indicates creation.

`Hookstride::new` defaults to production API v2 in this candidate. Production use and publication await verified v2 cutover. `Hookstride::with_origin(&api_key, "https://api-dev.hookstride.com")` selects API v2 for development. Other trusted HTTPS origins default to v1. Explicitly select a compatible version with `Hookstride::with_origin_and_version(&api_key, origin, ApiVersion::V2)` (import `hookstride::ApiVersion`). No fallback to another version. The serialized UTF-8 JSON payload is limited to 64 KiB on v1 or 256 KiB on v2.

## Verify a delivery

Pass the unmodified HTTP body and the exact values of `X-Webhook-Timestamp` and `X-Webhook-Signature` to `verify_signature`, using the destination signing secret and your current Unix time in seconds. Use `DEFAULT_TOLERANCE_SECONDS` for a five-minute window. Reject a request with missing, duplicate, malformed, or unverifiable signature headers before processing it.

For the standard envelope, `verify_delivery` also checks that the signed event ID matches `X-Webhook-Id` and exposes the event type from the signed body. Deduplicate that signed ID in your receiver before triggering side effects. For mapped or raw JSON, use `verify_signature` and validate your body's own fields. Do not rely on unsigned headers as proof of event identity.

## Check locally

Run `cargo test --manifest-path sdk/rust/Cargo.toml` from the repository root. The tests use synthetic data and do not contact Hookstride.

### Credit exhaustion receipts

Only with API v2, the SDK advertises `X-Hookstride-Accept-Held-Events: 1`. A new HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; expired held events are not delivered or charged. Ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; after an uncertain request, manually retry only with the same origin, API version, idempotency key and unchanged event data. The SDK never changes API versions or automatically resubmits. `created` is true for new 201/202 receipts, not proof of delivery.
