# Hookstride Ruby SDK

Send events from a Ruby server and verify deliveries on a webhook receiver. Ruby 3.2 or later is required. This pre-release gem is not published to RubyGems.

## Try from a checkout

```sh
cd sdk/ruby
gem build hookstride.gemspec
gem install --local ./hookstride-0.1.0.pre.1.gem
ruby test/contract.rb
```

## Send an event

Load a project delivery API key from your server's secret store. A Control API token and a destination signing secret are not interchangeable with this key.

```ruby
require "hookstride"

client = Hookstride::Client.new(api_key: ENV.fetch("HOOKSTRIDE_API_KEY"))
result = client.send_event(
  endpoint: "DESTINATION_UUID",
  event_type: "order.completed",
  payload: { order_id: "order-42" },
  idempotency_key: "order-42-completed"
)
puts result.fetch(:event).fetch("id")
```

The SDK sends one request. If you retry an uncertain request, reuse the same idempotency key and event data. `result[:created]` distinguishes a new acceptance (HTTP 201) from an existing event (HTTP 200). Confirm delivery separately in Delivery Logs. `Hookstride::HttpError#status` exposes the HTTP status without returning the response body in its error message.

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

See the [Hookstride docs](https://hookstride.com/docs#webhook-security) for the signing contract.
