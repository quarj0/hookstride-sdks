import { createHmac, timingSafeEqual } from "node:crypto";

const origin = "https://api.hookstride.com";
const epoch = () => Math.floor(Date.now() / 1000);
const maxResponseBytes = 1 << 20;
const heldStates = new Set(["held_for_credits", "expired_for_credits"]);
const v2States = new Set(["pending", "delivering", "delivered", "failed", ...heldStates]);
const eventIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![\s\S])/i;

function validDeadline(value) {
  if (typeof value !== "string") return false;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.exec(value);
  if (!match || match[0] !== value || !Number.isFinite(Date.parse(value))) return false;
  const [year, month, day, hour, minute, second] = match.slice(1).map(Number);
  const check = new Date(0);
  check.setUTCFullYear(year, month - 1, day);
  check.setUTCHours(hour, minute, second, 0);
  return year > 0 && check.getUTCFullYear() === year && check.getUTCMonth() === month - 1 &&
    check.getUTCDate() === day && check.getUTCHours() === hour &&
    check.getUTCMinutes() === minute && check.getUTCSeconds() === second;
}

async function readReceipt(response) {
  const reader = response.body?.getReader();
  if (!reader) throw new TypeError("Hookstride returned an invalid event response.");
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxResponseBytes) throw new TypeError("Hookstride returned an oversized event response.");
      chunks.push(Buffer.from(value));
    }
    return JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(Buffer.concat(chunks, size)));
  } catch {
    throw new TypeError("Hookstride returned an invalid event response.");
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export class HookstrideError extends Error {
  constructor(status) {
    super("Hookstride event request failed (HTTP " + status + ").");
    this.name = "HookstrideError";
    this.status = status;
  }
}

export class Hookstride {
  #key;
  #events;
  #fetch;
  #version;

  constructor({ apiKey, baseUrl = origin, fetch = globalThis.fetch, apiVersion }) {
    if (typeof apiKey !== "string" || !/^[\x21-\x7e]+(?![\s\S])/.test(apiKey)) {
      throw new TypeError("A project delivery API key is required.");
    }
    const rawOrigin = typeof baseUrl === "string" ? /^https:\/\/([^/?#@\\\s]+)\/?(?![\s\S])/i.exec(baseUrl) : null;
    if (!rawOrigin) throw new TypeError("baseUrl must be an HTTPS origin without credentials or a path.");
    const url = new URL(baseUrl);
    if (url.protocol !== "https:" || url.username || url.password ||
        url.pathname !== "/" || url.search || url.hash) {
      throw new TypeError("baseUrl must be an HTTPS origin without credentials or a path.");
    }
    if (typeof fetch !== "function") throw new TypeError("A fetch function is required.");
    this.#key = apiKey;
    if (apiVersion === undefined) apiVersion = ["api.hookstride.com", "api.hookstride.com:443", "api-dev.hookstride.com", "api-dev.hookstride.com:443"].includes(rawOrigin[1].toLowerCase()) ? "v2" : "v1";
    if (apiVersion !== "v1" && apiVersion !== "v2") throw new TypeError("apiVersion must be v1 or v2.");
    this.#version = apiVersion;
    this.#events = new URL("/api/" + apiVersion + "/events/", url).href;
    this.#fetch = fetch;
  }

  async sendEvent({ endpoint, eventType, payload, idempotencyKey, signal }) {
    if (typeof idempotencyKey !== "string" || !/^[\x21-\x7e]{1,255}(?![\s\S])/.test(idempotencyKey)) {
      throw new TypeError("Idempotency key must be 1–255 printable ASCII characters without spaces.");
    }
    if (typeof endpoint !== "string" || !endpoint ||
        typeof eventType !== "string" || !/^[\x20-\x7e]{1,160}(?![\s\S])/.test(eventType) ||
        payload === undefined) {
      throw new TypeError("A destination ID, event type and JSON payload are required.");
    }

    const encodedPayload = JSON.stringify(payload, (_, value) => {
      if (typeof value === "number" && !Number.isFinite(value)) {
        throw new TypeError("JSON payload numbers must be finite.");
      }
      return value;
    });
    if (typeof encodedPayload !== "string") throw new TypeError("A JSON payload is required.");
    const v2 = this.#version === "v2";
    const limit = (v2 ? 256 : 64) * 1024;
    if (Buffer.byteLength(encodedPayload, "utf8") > limit) throw new TypeError("JSON payload exceeds " + limit + " bytes.");
    const body = JSON.stringify({ endpoint, event_type: eventType }).slice(0, -1) + ',"payload":' + encodedPayload + "}";
    const response = await this.#fetch(this.#events, {
      method: "POST",
      redirect: "error",
      headers: {
        Authorization: "Bearer " + this.#key,
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey,
        ...(v2 ? {"X-Hookstride-Accept-Held-Events": "1"} : {}),
      },
      body,
      signal: signal ?? AbortSignal.timeout(15_000),
    });
    if (response.status !== 200 && response.status !== 201 && !(v2 && response.status === 202)) {
      await response.body?.cancel().catch(() => {});
      throw new HookstrideError(response.status);
    }
    const event = await readReceipt(response);
    if (!event || typeof event.id !== "string" || !event.id || typeof event.status !== "string" || !event.status) {
      throw new TypeError("Hookstride returned an invalid event response.");
    }
    if (v2 && (!eventIdPattern.test(event.id) || !v2States.has(event.status))) {
      throw new TypeError("Hookstride returned an invalid event response.");
    }
    const held = heldStates.has(event.status);
    if ((!v2 && held) || (response.status === 202 && event.status !== "held_for_credits") ||
        (held && (response.status === 201 || !validDeadline(event.credit_hold_expires_at)))) {
      throw new TypeError("Hookstride returned an invalid credit-hold response.");
    }
    return { event, created: response.status === 201 || response.status === 202 };
  }
}

/** Verify authentication and freshness on the original bytes, without trusting unsigned headers. */
export function verifySignature({ body, timestamp, signature, signingSecret,
  toleranceSeconds = 300, nowSeconds = epoch() }) {
  if (!(body instanceof Uint8Array) ||
      typeof timestamp !== "string" || !/^(?:0|[1-9]\d{0,15})(?![\s\S])/.test(timestamp) ||
      typeof signature !== "string" || !/^v1=[0-9a-fA-F]{64}(?![\s\S])/.test(signature) ||
      typeof signingSecret !== "string" || signingSecret.length === 0 ||
      !Number.isSafeInteger(nowSeconds) || nowSeconds < 0 ||
      !Number.isSafeInteger(toleranceSeconds) || toleranceSeconds < 0) return false;

  const seconds = Number(timestamp);
  if (!Number.isSafeInteger(seconds) || Math.abs(nowSeconds - seconds) > toleranceSeconds) return false;

  const expected = createHmac("sha256", signingSecret).update(timestamp + ".").update(body).digest();
  return timingSafeEqual(expected, Buffer.from(signature.slice(3), "hex"));
}

/** Verify the default JSON envelope and return its authenticated event ID and type. */
export function verifyDelivery(options) {
  if (!verifySignature(options)) return null;
  try {
    const json = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(options.body));
    if (!json || typeof json !== "object" || Array.isArray(json) ||
        typeof json.id !== "string" || !json.id || json.id !== options.webhookId ||
        typeof json.type !== "string" || !json.type ||
        typeof json.created_at !== "string" || !Object.hasOwn(json, "data")) return null;
    return json;
  } catch {
    return null;
  }
}
