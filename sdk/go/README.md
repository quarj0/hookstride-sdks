# Hookstride SDK for Go

Submit events and verify signed Hookstride deliveries from a Go service. The SDK uses the Go standard library and requires Go 1.23 or later. The v0.2.0 candidate is not published; the existing v0.1.0 uses the legacy API. To use an app checkout locally, run this in your application module:

```sh
go mod edit -replace github.com/quarj0/hookstride-sdks/sdk/go=/path/to/checkout/sdk/go
go mod edit -require github.com/quarj0/hookstride-sdks/sdk/go@v0.0.0
```

## Send an event

```go
import (
    "context"
    "os"

    hookstride "github.com/quarj0/hookstride-sdks/sdk/go"
)

client, err := hookstride.New(hookstride.Config{
    APIKey: os.Getenv("HOOKSTRIDE_API_KEY"),
})
if err != nil {
    return err
}
result, err := client.SendEvent(context.Background(), hookstride.EventInput{
    Endpoint:       os.Getenv("HOOKSTRIDE_DESTINATION_ID"),
    EventType:      "order.paid",
    Payload:        map[string]string{"order_id": "123"},
    IdempotencyKey: "order-123-paid",
})
if err != nil {
    return err
}
// result.Event.ID identifies the accepted event. Created is false for a replay.
```

Use a project delivery API key and a destination from that project. Acceptance is not a delivery receipt. If you retry a failed submission, reuse the same idempotency key and event data. A conflicting payload returns an `*hookstride.APIError` with `StatusCode` 409.

## Verify a delivery

In an HTTP handler, limit the body size for your application and verify the original bytes before parsing. For the default delivery envelope:

```go
body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1<<20))
if err != nil {
    http.Error(w, "Could not read webhook", http.StatusBadRequest)
    return
}
event, ok := hookstride.VerifyDelivery(hookstride.Verification{
    Body:          body,
    Timestamp:     r.Header.Get("X-Webhook-Timestamp"),
    Signature:     r.Header.Get("X-Webhook-Signature"),
    WebhookID:     r.Header.Get("X-Webhook-ID"),
    SigningSecret: os.Getenv("HOOKSTRIDE_SIGNING_SECRET"),
})
if !ok {
    http.Error(w, "Invalid webhook", http.StatusUnauthorized)
    return
}
// Deduplicate on event.ID before applying side effects.
```

`VerifyDelivery` validates the HMAC, checks timestamp freshness (five minutes by default), and matches the header ID to the signed envelope. For raw or mapped JSON, use `VerifySignature` instead. It authenticates the body, not the event headers. If you need a verified event ID with mapped JSON, include `event.id` in the signed body and deduplicate using that field.

Run `go test ./...` from this directory. The tests use a local TLS server and fixed signature vectors, with no production requests.

### Credit exhaustion receipts

The SDK advertises `X-Hookstride-Accept-Held-Events: 1`. A new HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; never generate a different key merely because the request was
uncertain. `created` is true for new 201/202 receipts, not proof of delivery.
