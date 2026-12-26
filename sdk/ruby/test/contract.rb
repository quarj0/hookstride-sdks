# frozen_string_literal: true

require "hookstride"

def equal(actual, expected, description)
  raise "Failed: #{description}" unless actual == expected
end

def raises(type)
  yield
rescue type => error
  error
else
  raise "Expected #{type}"
end

fixture_payload = { "amount" => 250 }
arguments = { endpoint: "destination-42", event_type: "order.completed", payload: fixture_payload, idempotency_key: "order-42" }
calls = 0
client = Hookstride::Client.new(api_key: "fixture-key", transport: lambda { |uri, headers, body|
  equal(uri.to_s, "https://api.hookstride.com/api/v2/events/", "canonical endpoint")
  equal(headers, { "Authorization" => "Bearer fixture-key", "Content-Type" => "application/json", "Idempotency-Key" => "order-42", "X-Hookstride-Accept-Held-Events" => "1" }, "header contract")
  equal(JSON.parse(body), { "endpoint" => "destination-42", "event_type" => "order.completed", "payload" => fixture_payload }, "payload contract")
  calls += 1
  [calls == 1 ? 201 : 200, '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"pending"}']
})
accepted = { "id" => "58323a05-0abe-4d01-956e-d97f6e0b62bd", "status" => "pending" }
equal(client.send_event(**arguments), { event: accepted, created: true }, "first acceptance")
equal(client.send_event(**arguments), { event: accepted, created: false }, "reused acceptance")
equal(client.inspect.include?("fixture-key"), false, "redacted inspection")
raises(ArgumentError) { client.send_event(**arguments.merge(idempotency_key: "wrong\r\nheader")) }
raises(ArgumentError) { client.send_event(**arguments.merge(payload: Float::INFINITY)) }
equal(calls, 2, "invalid requests never reach transport")
raises(ArgumentError) { Hookstride::Client.new(api_key: "fixture-key", base_url: "https://wrong.invalid/path") }
raises(ArgumentError) { Hookstride::Client.new(api_key: "fixture-key", base_url: "https://wrong.invalid:99999") }
held = { "id" => "8ab23a05-0abe-4d01-956e-d97f6e0b62bd", "status" => "held_for_credits", "credit_hold_expires_at" => "2026-12-22T00:00:00Z" }
[202, 200].each do |code|
  hold_client = Hookstride::Client.new(api_key: "fixture-key", api_version: "v2", transport: ->(*) { [code, JSON.generate(held)] })
  equal(hold_client.send_event(**arguments), { event: held, created: code == 202 }, "negotiated credit hold")
end
nano = held.merge("credit_hold_expires_at" => "2026-12-22T00:00:00.123456789+01:00")
nano_client = Hookstride::Client.new(api_key: "fixture-key", api_version: "v2", transport: ->(*) { [202, JSON.generate(nano)] })
equal(nano_client.send_event(**arguments)[:event], nano, "valid nanosecond hold deadline")
invalid_hold = Hookstride::Client.new(api_key: "fixture-key", api_version: "v2", transport: ->(*) { [202, '{"id":"event","status":"pending"}'] })
raises(Hookstride::ResponseError) { invalid_hold.send_event(**arguments) }
conflict = Hookstride::Client.new(api_key: "fixture-key", transport: ->(*) { [409, "private provider detail"] })
error = raises(Hookstride::HttpError) { conflict.send_event(**arguments) }
equal(error.status, 409, "HTTP status")
equal(error.message.include?("private provider detail"), false, "no body in error")
bad_response = Hookstride::Client.new(api_key: "fixture-key", transport: ->(*) { [201, "private invalid JSON"] })
error = raises(Hookstride::ResponseError) { bad_response.send_event(**arguments) }
equal(error.cause, nil, "malformed response not retained")

[
  ["https://API.HOOKSTRIDE.COM:443/", nil, "v2"],
  ["https://api.hookstride.com:00443", nil, "v1"],
  ["https://api.hookstride.com:8443", nil, "v1"],
  ["https://api.hookstride.com", "v1", "v1"],
  ["https://API-DEV.HOOKSTRIDE.COM:443/", nil, "v2"],
  ["https://api-dev.hookstride.com:444", nil, "v1"],
  ["https://api-dev.hookstride.com:00443", nil, "v1"],
  ["https://api-dev.hookstride.com", "v1", "v1"],
  ["https://other.example", "v2", "v2"],
  ["https://other.example", nil, "v1"]
].each do |origin, override, version|
  requests = 0
  sdk = Hookstride::Client.new(api_key: "fixture-key", base_url: origin, api_version: override, transport: lambda { |uri, headers, _|
    requests += 1
    equal(uri.path, "/api/#{version}/events/", "selected API version")
    equal(headers["X-Hookstride-Accept-Held-Events"], version == "v2" ? "1" : nil, "version-specific hold header")
    equal(headers["Idempotency-Key"], "order-42", "stable supplied key")
    [201, version == "v2" ? '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"pending"}' : '{"id":"event","status":"PENDING"}']
  })
  limit = (version == "v2" ? 256 : 64) * 1024
  sdk.send_event(**arguments.merge(payload: "a" * (limit - 2)))
  raises(ArgumentError) { sdk.send_event(**arguments.merge(payload: "a" * (limit - 1))) }
  equal(requests, 1, "exact payload byte boundary")
end
raises(ArgumentError) { Hookstride::Client.new(api_key: "fixture-key", api_version: "") }
[
  ["v1", 202, held, Hookstride::HttpError],
  ["v1", 200, held, Hookstride::ResponseError],
  ["v2", 201, held, Hookstride::ResponseError],
  ["v2", 202, held.merge("status" => "expired_for_credits"), Hookstride::ResponseError],
  ["v2", 202, held.merge("credit_hold_expires_at" => "2026-02-30T00:00:00Z"), Hookstride::ResponseError],
  ["v2", 202, held.merge("credit_hold_expires_at" => "2026-12-22T00:00:00"), Hookstride::ResponseError],
  ["v2", 202, held.merge("credit_hold_expires_at" => "2026-12-22T00:00:00.1234567890Z"), Hookstride::ResponseError],
  ["v2", 429, held, Hookstride::HttpError]
].each do |version, code, receipt, type|
  requests = 0
  sdk = Hookstride::Client.new(api_key: "fixture-key", api_version: version, transport: lambda { |*|
    requests += 1
    [code, JSON.generate(receipt)]
  })
  raises(type) { sdk.send_event(**arguments) }
  equal(requests, 1, "reject response without retry")
end

[
  {"id" => "event", "status" => "pending"},
  {"id" => "58323a05-0abe-4d01-956e-d97f6e0b62bd", "status" => "PENDING"},
  {"id" => "58323a05-0abe-4d01-956e-d97f6e0b62bd", "status" => "unknown"},
  {"id" => 9223372036854775808, "status" => "pending"},
  {"id" => "58323a05-0abe-4d01-956e-d97f6e0b62bd", "status" => 9223372036854775808},
  {"id" => "58323a05-0abe-4d01-956e-d97f6e0b62bd", "status" => "held_for_credits", "credit_hold_expires_at" => 9223372036854775808}
].each do |receipt|
  requests = 0
  sdk = Hookstride::Client.new(api_key: "fixture-key", api_version: "v2", transport: lambda { |*|
    requests += 1
    [200, JSON.generate(receipt)]
  })
  raises(Hookstride::ResponseError) { sdk.send_event(**arguments) }
  equal(requests, 1, "invalid receipt never rePOSTs")
end

body = '{"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"}'
timestamp = "1796515200"
signature = "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864"
signed = { body: body.b, timestamp: timestamp, signature: signature, signing_secret: "test-secret", now_seconds: timestamp.to_i }
equal(Hookstride::Verifier.verify_delivery(webhook_id: "test-event", **signed).dig("data", "message"), "café", "signed UTF-8 body")
equal(Hookstride::Verifier.verify_delivery(webhook_id: "other", **signed), nil, "bind ID to signed bytes")
equal(Hookstride::Verifier.verify_signature(**signed.merge(body: body + " ")), false, "changed bytes fail")
equal(Hookstride::Verifier.verify_signature(**signed.merge(now_seconds: timestamp.to_i + 301)), false, "stale signatures fail")
equal(Hookstride::Verifier.verify_signature(**signed.merge(now_seconds: timestamp.to_i - 301)), false, "future signatures fail")
equal(Hookstride::Verifier.verify_signature(**signed.merge(timestamp: "0" + timestamp)), false, "malformed timestamp fails")
equal(Hookstride::Verifier.verify_signature(**signed.merge(signature: signature + "," + signature)), false, "combined signature values fail")
mapped_body = '{"message":"mapped"}'
mapped = signed.merge(body: mapped_body, signature: "v1=" + OpenSSL::HMAC.hexdigest("SHA256", "test-secret", "#{timestamp}.#{mapped_body}"))
equal(Hookstride::Verifier.verify_signature(**mapped), true, "signed mapped delivery")
equal(Hookstride::Verifier.verify_delivery(webhook_id: "test-event", **mapped), nil, "mapped data is not the default envelope")

if ARGV.first
  legacy = Hookstride::Client.new(api_key: "fixture-key", base_url: ARGV.first)
  equal(legacy.send_event(**arguments), { event: { "id" => "event-42", "status" => "PENDING" }, created: true }, "built-in TLS v1 transport")
  error = raises(Hookstride::HttpError) { legacy.send_event(**arguments.merge(idempotency_key: "hold")) }
  equal(error.status, 202, "built-in TLS v1 rejects 202")
  actual = Hookstride::Client.new(api_key: "fixture-key", base_url: ARGV.first, api_version: "v2")
  equal(actual.send_event(**arguments), { event: { "id" => "58323a05-0abe-4d01-956e-d97f6e0b62bd", "status" => "pending" }, created: true }, "built-in TLS v2 transport")
  equal(actual.send_event(**arguments.merge(idempotency_key: "hold")), { event: held, created: true }, "built-in TLS held receipt")
  error = raises(Hookstride::HttpError) { actual.send_event(**arguments.merge(idempotency_key: "capacity")) }
  equal(error.status, 429, "built-in TLS rate limit without retry")
  error = raises(Hookstride::HttpError) { actual.send_event(**arguments.merge(idempotency_key: "redirect")) }
  equal(error.status, 307, "redirect is not followed")
  equal(actual.send_event(**arguments.merge(idempotency_key: "assert-count")).dig(:event, "status"), "pending", "exact TLS request sequence without extra POSTs")
end

puts "Ruby SDK contracts passed."
