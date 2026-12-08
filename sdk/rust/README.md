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

## Verify a delivery

Pass the unmodified HTTP body and the exact values of `X-Webhook-Timestamp` and `X-Webhook-Signature` to `verify_signature`, using the destination signing secret and your current Unix time in seconds. Use `DEFAULT_TOLERANCE_SECONDS` for a five-minute window. Reject a request with missing, duplicate, malformed, or unverifiable signature headers before processing it.

For the standard envelope, `verify_delivery` also checks that the signed event ID matches `X-Webhook-Id` and exposes the event type from the signed body. Deduplicate that signed ID in your receiver before triggering side effects. For mapped or raw JSON, use `verify_signature` and validate your body's own fields. Do not rely on unsigned headers as proof of event identity.

## Check locally

Run `cargo test --manifest-path sdk/rust/Cargo.toml` from the repository root. The tests use synthetic data and do not contact Hookstride.
