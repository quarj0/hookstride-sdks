# Hookstride SDK for Node.js

Send outbound events from Node.js and authenticate incoming Hookstride deliveries. This module requires Node.js 22 or later and includes TypeScript declarations. It has no runtime dependencies.

This package is not published to npm. To try it from a checkout, run `npm install /path/to/hookstride-sdks/sdk/node` in your application.

## Send an event

```js
import { Hookstride } from "hookstride";

const client = new Hookstride({ apiKey: process.env.HOOKSTRIDE_API_KEY });
const { event, created } = await client.sendEvent({
  endpoint: process.env.HOOKSTRIDE_DESTINATION_ID,
  eventType: "order.paid",
  payload: { orderId: "123" },
  idempotencyKey: "order-123-paid",
});
console.log(event.id, created);
```

Use a project delivery API key and a destination from the same project. The SDK returns `created: true` for a new event and `false` when Hookstride returns the existing event. If a request times out, retry with the same key and event data. Reusing a key for different data produces a `HookstrideError` with status 409. An accepted event can be queued or held for credits; it does not mean the destination has received it.

## API version selection

The candidate defaults to API v2 for canonical production and development.
Production use and publication wait for verified v2 cutover. Specify the version
explicitly for a compatible HTTPS origin:

```js
const dev = new Hookstride({
  apiKey: process.env.HOOKSTRIDE_DEV_API_KEY,
  baseUrl: "https://api-dev.hookstride.com",
  apiVersion: "v2",
});
```

Other trusted HTTPS origins default to v1. The same option is available in
TypeScript. The SDK limits serialized UTF-8 JSON payloads to 64 KiB for v1 and
256 KiB for v2. Retry an uncertain request only with the same origin, API
version, idempotency key and unchanged data. There is no automatic retry,
redirect following or API-version fallback. A supplied custom transport must
honor those guarantees.

## Verify a delivery

Pass the exact request bytes before parsing JSON. For a Fetch API request:

```js
import { verifyDelivery } from "hookstride";

const envelope = verifyDelivery({
  body: new Uint8Array(await request.arrayBuffer()),
  timestamp: request.headers.get("x-webhook-timestamp"),
  signature: request.headers.get("x-webhook-signature"),
  webhookId: request.headers.get("x-webhook-id"),
  signingSecret: process.env.HOOKSTRIDE_SIGNING_SECRET,
});
if (!envelope) return new Response(null, { status: 401 });
// Deduplicate using envelope.id before applying side effects.
```

`verifyDelivery` checks the signature, allows up to five minutes of timestamp skew by default, and matches the header ID to the signed default envelope. If you configured a raw or mapped body, use `verifySignature` with the same bytes, timestamp, signature and secret. It authenticates the bytes only. For mapped bodies, include `event.id` in the signed field map if you need the Hookstride event ID for deduplication; don't rely on unsigned headers alone.

Run the test suite with `npm test` from this directory.

### Credit exhaustion receipts

Only API v2 advertises `X-Hookstride-Accept-Held-Events: 1`. API v1 accepts
200/201 and does not negotiate held receipts. A new v2 HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; never generate a different key merely because the request was
uncertain. `created` is true for new 201/202 receipts, not proof of delivery.
