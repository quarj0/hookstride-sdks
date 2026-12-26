# Hookstride Ruby SDK

Send events from a Ruby server and verify deliveries on a webhook receiver. Requires Ruby 3.2 or later. For setup, see the [Hookstride developer quickstart](https://hookstride.com/docs#quickstart).

## Build and install the unreleased candidate locally

```sh
cd sdk/ruby
gem build hookstride.gemspec
gem install --local hookstride-0.2.0.pre.1.gem
```

In a Bundler project, use a local path dependency until publication.

## Send an event

Load a project delivery API key from your server's secret store. A Control API token and a destination signing secret are not interchangeable with this key.

```ruby
require "hookstride"

client = Hookstride::Client.new(api_key: ENV.fetch("HOOKSTRIDE_API_KEY"))
result = client.send_event(
  endpoint: ENV.fetch("HOOKSTRIDE_DESTINATION_ID"),
  event_type: "order.completed",
  payload: { order_id: "order-42" },
  idempotency_key: "order-42-completed"
)
puts result.fetch(:event).fetch("id")
```

The SDK sends one request. If you retry an uncertain request, reuse the same idempotency key and event data. `result[:created]` distinguishes a new durable acceptance (HTTP 201 or 202) from an existing event (HTTP 200). Confirm delivery separately in Delivery Logs. `Hookstride::HttpError#status` exposes the HTTP status without returning the response body in its error message.

## Verify a delivery

Pass the original request body, before JSON decoding, and the secret for that destination. For example, in a Rack handler:

```ruby
require "hookstride"

def verify_hookstride(env)
  Hookstride::Verifier.verify_delivery(
    body: env.fetch("rack.input").read,
    timestamp: env["HTTP_X_WEBHOOK_TIMESTAMP"],
    signature: env["HTTP_X_WEBHOOK_SIGNATURE"],
    webhook_id: env["HTTP_X_WEBHOOK_ID"],
    signing_secret: ENV.fetch("HOOKSTRIDE_SIGNING_SECRET")
  )
end
```

Reject a `nil` result. For a valid default envelope, use its signed `id` for deduplication and process its `data`. If the destination uses raw or mapped JSON, use `verify_signature` with the raw body instead, then validate your own schema and use an authenticated identifier. Don’t trust unsigned ID or event-type headers for those formats. The default timestamp tolerance is five minutes.

See the [receiving guide](https://hookstride.com/docs#receive-webhooks) for the signing contract. The Ruby SDK is licensed under MIT.

### API version compatibility

The candidate defaults to API v2 (256 KiB serialized JSON payload maximum)
for canonical production and development. Other trusted HTTPS origins default
to API v1 (64 KiB). Explicitly select v1 or v2 only when the intended origin supports it;
there is no automatic fallback or retry. For example, `Hookstride::Client.new(api_key: key, base_url: "https://api-dev.hookstride.com", api_version: "v2")`.
Use credentials for the selected environment. Production v2 availability must be
confirmed independently; SDK compatibility does not activate it.

### Credit exhaustion receipts

Only API v2 advertises `X-Hookstride-Accept-Held-Events: 1`. A new HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; never generate a different key merely because the request was
uncertain. `created` is true for new 201/202 receipts, not proof of delivery.
