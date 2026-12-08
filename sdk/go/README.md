# Hookstride SDK for Go

Submit events and verify signed Hookstride deliveries from a Go service. The SDK uses the Go standard library and requires Go 1.23 or later.

## Install

From your application module, run:

```sh
go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0
```

To test local changes to an SDK checkout, add a temporary replacement in your application module:

```sh
go mod edit -replace github.com/quarj0/hookstride-sdks/sdk/go=/path/to/checkout/sdk/go
go mod edit -require github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0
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
