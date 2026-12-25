import { createHmac, timingSafeEqual } from "node:crypto";

const origin = "https://api.hookstride.com";
const epoch = () => Math.floor(Date.now() / 1000);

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

  constructor({ apiKey, baseUrl = origin, fetch = globalThis.fetch }) {
    if (typeof apiKey !== "string" || !/^[\x21-\x7e]+(?![\s\S])/.test(apiKey)) {
      throw new TypeError("A project delivery API key is required.");
    }
    const url = new URL(baseUrl);
    if (url.protocol !== "https:" || url.username || url.password ||
        url.pathname !== "/" || url.search || url.hash) {
      throw new TypeError("baseUrl must be an HTTPS origin without credentials or a path.");
    }
    if (typeof fetch !== "function") throw new TypeError("A fetch function is required.");
    this.#key = apiKey;
    this.#events = new URL("/api/v2/events/", url).href;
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

    const body = JSON.stringify({ endpoint, event_type: eventType, payload }, (_, value) => {
      if (typeof value === "number" && !Number.isFinite(value)) {
        throw new TypeError("JSON payload numbers must be finite.");
      }
      return value;
    });
    const response = await this.#fetch(this.#events, {
      method: "POST",
      redirect: "error",
      headers: {
        Authorization: "Bearer " + this.#key,
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey,
        "X-Hookstride-Accept-Held-Events": "1",
      },
      body,
      signal: signal ?? AbortSignal.timeout(15_000),
    });
    if (response.status !== 200 && response.status !== 201 && response.status !== 202) {
      await response.body?.cancel().catch(() => {});
      throw new HookstrideError(response.status);
    }
    const event = await response.json();
    if (!event || typeof event.id !== "string" || typeof event.status !== "string") {
      throw new TypeError("Hookstride returned an invalid event response.");
    }
    const held = ["held_for_credits", "expired_for_credits"].includes(event.status);
    if ((response.status === 202 && event.status !== "held_for_credits") ||
        (held && (typeof event.credit_hold_expires_at !== "string" || !event.credit_hold_expires_at))) {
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
