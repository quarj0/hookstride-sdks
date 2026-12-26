import assert from "node:assert/strict";
import { test } from "node:test";
import { Hookstride, HookstrideError, verifyDelivery, verifySignature } from "./index.js";

const timestamp = "1796515200";
const bytes = (value) => Buffer.from(value, "utf8");
// Golden bytes follow apps/ingress/delivery_contracts.py; digests generated with Python hmac.
const body = bytes('{"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"}');
const signature = "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864";
const fixture = { body, signature, signingSecret: "test-secret", timestamp,
  nowSeconds: Number(timestamp), webhookId: "test-event" };

test("sends the documented request and distinguishes initial acceptance and idempotent response", async () => {
  const request = { endpoint: "destination-id", eventType: "payment.completed",
    payload: { amount: 250 }, idempotencyKey: "payment-order-123" };
  let count = 0;
  const client = new Hookstride({ apiKey: "test-api-key", fetch: async (url, init) => {
    assert.equal(url, "https://api.hookstride.com/api/v2/events/");
    assert.equal(init.method, "POST");
    assert.equal(init.redirect, "error");
    assert(init.signal instanceof AbortSignal);
    assert.deepEqual(init.headers, { Authorization: "Bearer test-api-key",
      "Content-Type": "application/json", "Idempotency-Key": "payment-order-123", "X-Hookstride-Accept-Held-Events": "1" });
    assert.deepEqual(JSON.parse(init.body), { endpoint: "destination-id",
      event_type: "payment.completed", payload: { amount: 250 } });
    return Response.json({ id: "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status: "pending" }, { status: count++ ? 200 : 201 });
  } });
  assert.deepEqual(await client.sendEvent(request), { event: { id: "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status: "pending" }, created: true });
  assert.deepEqual(await client.sendEvent(request), { event: { id: "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status: "pending" }, created: false });
});

test("negotiates 202 held receipts and preserves idempotency and rejection", async () => {
  const input = { endpoint: "fixture", eventType: "test", payload: {}, idempotencyKey: "one" };
  const held = { id: "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status: "held_for_credits", credit_hold_expires_at: "2026-12-22T00:00:00Z" };
  for (const code of [202, 200, 429]) {
    const client = new Hookstride({ apiKey: "fixture", baseUrl: "https://api-dev.hookstride.com", fetch: async (_, req) => {
      assert.equal(req.headers["X-Hookstride-Accept-Held-Events"], "1");
      assert.equal(req.headers["Idempotency-Key"], "one");
      return Response.json(held, { status: code });
    } });
    if (code === 429) await assert.rejects(client.sendEvent(input), e => e.status === 429);
    else assert.deepEqual(await client.sendEvent(input), { event: held, created: code === 202 });
  }
  for (const body of [{ id: "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status: "pending" }, { id: "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status: "held_for_credits" }]) {
    const invalid = new Hookstride({ apiKey: "fixture", apiVersion: "v2", fetch: async () => Response.json(body, { status: 202 }) });
    await assert.rejects(invalid.sendEvent(input), TypeError);
  }
});

test("dual-version defaults, explicit override, and exact UTF-8 payload caps", async () => {
  const input = { endpoint: "dest", eventType: "test", idempotencyKey: "one" };
  for (const [options, version] of [
    [{}, "v2"],
    [{baseUrl: "https://API.HOOKSTRIDE.COM:443/"}, "v2"],
    [{baseUrl: "https://api.hookstride.com:8443"}, "v1"],
    [{baseUrl: "https://api.hookstride.com:0443"}, "v1"],
    [{baseUrl: "https://%61pi.hookstride.com"}, "v1"],
    [{apiVersion: "v1"}, "v1"],
    [{baseUrl: "https://API-DEV.HOOKSTRIDE.COM:443/"}, "v2"],
    [{baseUrl: "https://api-dev.hookstride.com:8443"}, "v1"],
    [{baseUrl: "https://api-dev.hookstride.com:0443"}, "v1"],
    [{baseUrl: "https://%61pi-dev.hookstride.com"}, "v1"],
    [{baseUrl: "https://fixture.invalid", apiVersion: "v2"}, "v2"],
    [{baseUrl: "https://api-dev.hookstride.com", apiVersion: "v1"}, "v1"],
  ]) {
    let sent = 0;
    const limit = (version === "v1" ? 64 : 256) * 1024;
    const payload = "é".repeat((limit - 2) / 2);
    const client = new Hookstride({ apiKey: "fixture", ...options, fetch: async (url, req) => {
      sent++;
      assert.equal(new URL(url).pathname, "/api/" + version + "/events/");
      assert.equal(req.headers["X-Hookstride-Accept-Held-Events"], version === "v2" ? "1" : undefined);
      assert.equal(JSON.parse(req.body).payload, payload);
      return Response.json({id:"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status:"pending"}, {status:201});
    }});
    await client.sendEvent({...input, payload});
    await assert.rejects(client.sendEvent({...input, payload: payload + "x"}), TypeError);
    assert.equal(sent, 1);
  }
  assert.throws(() => new Hookstride({apiKey:"fixture", apiVersion:"v3"}), TypeError);
});

test("malformed, cross-version or impossible held receipts do not trigger a second POST", async () => {
  const input = {endpoint:"dest", eventType:"test", payload:{}, idempotencyKey:"same"};
  const held = {id:"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status:"held_for_credits", credit_hold_expires_at:"2026-12-22T00:00:00Z"};
  const cases = [
    ["v1", 202, held], ["v1", 200, held], ["v2", 201, held],
    ["v2", 202, {...held, status:"expired_for_credits"}],
    ["v2", 202, {...held, credit_hold_expires_at:"2026-02-30T00:00:00Z"}],
    ["v2", 202, {...held, credit_hold_expires_at:"2026-12-22T00:00:00"}],
    ["v2", 200, {id:"", status:"pending"}],
    ["v2", 201, {id:"not-an-event", status:"pending"}],
    ["v2", 201, {id:"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status:"unknown"}],
    ["v2", 202, {...held, id:"not-an-event"}],
    ["v2", 200, {id:"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", status:[]}],
  ];
  for (const [apiVersion, code, data] of cases) {
    let sent = 0;
    const client = new Hookstride({apiKey:"fixture", apiVersion, fetch:async (_,req) => {
      sent++;
      assert.equal(req.headers["Idempotency-Key"], "same");
      return Response.json(data,{status:code});
    }});
    await assert.rejects(client.sendEvent(input));
    assert.equal(sent, 1);
  }
  const expired = {...held,status:"expired_for_credits"};
  const client = new Hookstride({apiKey:"fixture", apiVersion:"v2", fetch:async () => Response.json(expired,{status:200})});
  assert.deepEqual(await client.sendEvent(input), {event:expired, created:false});
});

test("reports conflict without leaking response text and rejects invalid input before sending", async () => {
  const input = { endpoint: "destination-id", eventType: "test", payload: {}, idempotencyKey: "one" };
  let count = 0;
  const client = new Hookstride({ apiKey: "test", fetch: async () => {
    count++;
    return new Response("server detail", { status: 409 });
  } });
  await assert.rejects(client.sendEvent(input), (err) => err instanceof HookstrideError &&
    err.status === 409 && !err.message.includes("server detail"));
  await assert.rejects(client.sendEvent({ ...input, idempotencyKey: "x".repeat(256) }), TypeError);
  await assert.rejects(client.sendEvent({ ...input, payload: { n: Infinity } }), TypeError);
  assert.equal(count, 1);
});

test("validates the canonical envelope and binds the unsigned header to the signed ID", () => {
  assert.deepEqual(verifyDelivery(fixture), {
    created_at: "2026-12-06T00:00:00+00:00", data: { message: "café" },
    id: "test-event", type: "payment.completed",
  });
  assert.equal(verifyDelivery({ ...fixture, webhookId: "other" }), null);
  assert.equal(verifyDelivery({ ...fixture, webhookId: undefined }), null);
  assert.equal(verifySignature({ ...fixture, nowSeconds: Number(timestamp) + 300 }), true);
});

test("authenticates raw and mapped bodies without assuming the default envelope", () => {
  for (const [payload, digest] of [
    ['{"message":"café"}', "af5455b06b2e10bc07ac12c300f8027ab1f8608df54aa15f7c474ff6d84a3915"],
    ['{"v":"test-event"}', "49be88f6e8ed025b56290fe5fcc0495c9aa3ed8dcd656f3d48d4cd427820985b"],
  ]) {
    const options = { ...fixture, body: bytes(payload), signature: "v1=" + digest };
    assert.equal(verifySignature(options), true);
    assert.equal(verifyDelivery(options), null);
  }
});

test("rejects staleness, future timestamps, malformed headers and altered bytes or secrets", () => {
  for (const options of [
    { nowSeconds: Number(timestamp) + 301 }, { nowSeconds: Number(timestamp) - 301 },
    { timestamp: timestamp + "," + timestamp }, { timestamp: " " + timestamp },
    { signature: signature + "\n" }, { signature: signature + "," + signature }, { signature: signature.slice(0, -1) },
    { signature: "v2=" + signature.slice(3) }, { signature: "v1=" + "z".repeat(64) },
    { body: bytes(JSON.stringify(JSON.parse(body), null, 2)) }, { signingSecret: "other" },
  ]) assert.equal(verifySignature({ ...fixture, ...options }), false);
});
