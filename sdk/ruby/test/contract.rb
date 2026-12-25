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
  [calls == 1 ? 201 : 200, '{"id":"event-42","status":"PENDING"}']
})
accepted = { "id" => "event-42", "status" => "PENDING" }
equal(client.send_event(**arguments), { event: accepted, created: true }, "first acceptance")
equal(client.send_event(**arguments), { event: accepted, created: false }, "reused acceptance")
equal(client.inspect.include?("fixture-key"), false, "redacted inspection")
raises(ArgumentError) { client.send_event(**arguments.merge(idempotency_key: "wrong\r\nheader")) }
raises(ArgumentError) { client.send_event(**arguments.merge(payload: Float::INFINITY)) }
equal(calls, 2, "invalid requests never reach transport")
raises(ArgumentError) { Hookstride::Client.new(api_key: "fixture-key", base_url: "https://wrong.invalid/path") }
raises(ArgumentError) { Hookstride::Client.new(api_key: "fixture-key", base_url: "https://wrong.invalid:99999") }
held = { "id" => "event-42", "status" => "held_for_credits", "credit_hold_expires_at" => "2026-12-22T00:00:00Z" }
[202, 200].each do |code|
  hold_client = Hookstride::Client.new(api_key: "fixture-key", transport: ->(*) { [code, JSON.generate(held)] })
  equal(hold_client.send_event(**arguments), { event: held, created: code == 202 }, "negotiated credit hold")
end
invalid_hold = Hookstride::Client.new(api_key: "fixture-key", transport: ->(*) { [202, '{"id":"event","status":"pending"}'] })
raises(Hookstride::ResponseError) { invalid_hold.send_event(**arguments) }
conflict = Hookstride::Client.new(api_key: "fixture-key", transport: ->(*) { [409, "private provider detail"] })
error = raises(Hookstride::HttpError) { conflict.send_event(**arguments) }
equal(error.status, 409, "HTTP status")
equal(error.message.include?("private provider detail"), false, "no body in error")
bad_response = Hookstride::Client.new(api_key: "fixture-key", transport: ->(*) { [201, "private invalid JSON"] })
error = raises(Hookstride::ResponseError) { bad_response.send_event(**arguments) }
equal(error.cause, nil, "malformed response not retained")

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
  actual = Hookstride::Client.new(api_key: "fixture-key", base_url: ARGV.first)
  equal(actual.send_event(**arguments), { event: accepted, created: true }, "built-in TLS transport")
  equal(actual.send_event(**arguments.merge(idempotency_key: "hold")), { event: held, created: true }, "built-in TLS held receipt")
  error = raises(Hookstride::HttpError) { actual.send_event(**arguments.merge(idempotency_key: "redirect")) }
  equal(error.status, 307, "redirect is not followed")
end

puts "Ruby SDK contracts passed."
