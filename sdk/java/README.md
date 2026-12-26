# Hookstride SDK for Java

Submit events from Java and authenticate signed deliveries. Requires Java 17+ and Maven. This preview is not published to Maven Central.

From a checkout, run `mvn -f sdk/java/pom.xml install`, then add the locally installed dependency:

```xml
<dependency>
  <groupId>com.hookstride</groupId>
  <artifactId>hookstride-java</artifactId>
  <version>0.2.0-rc.1</version>
</dependency>
```

## Send an event

```java
import com.fasterxml.jackson.databind.ObjectMapper;
import com.hookstride.sdk.HookstrideClient;

var client = new HookstrideClient(System.getenv("HOOKSTRIDE_API_KEY"));
var event = client.sendEvent(
    System.getenv("HOOKSTRIDE_DESTINATION_ID"),
    "order.paid",
    new ObjectMapper().createObjectNode().put("orderId", "123"),
    "order-123-paid");
System.out.println(event.eventId());
```

Use a server-side project **delivery API key** and a destination from the same project. Use the same idempotency key and event data when retrying a timeout. A successful submission is acceptance, not delivery to your receiver. `event.created()` distinguishes a new event from an existing event returned on retry. `HookstrideException.status()` exposes an HTTP rejection, such as 409 if the key was already used for different data. The SDK does not retry automatically.

`new HookstrideClient(key)` defaults to production API v2 in this candidate. Production use and publication await verified v2 cutover. `new HookstrideClient(key, URI.create("https://api-dev.hookstride.com"))` selects API v2 for development. Other trusted HTTPS origins default to v1. Explicitly select a compatible version with `new HookstrideClient(key, origin, "v2")` (or `"v1"`; import `java.net.URI`). No fallback to another version. The serialized UTF-8 JSON payload is limited to 64 KiB on v1 or 256 KiB on v2.

## Authenticate a delivery

Supply the exact request bytes from your HTTP framework and the unmodified values of the `X-Webhook-Timestamp`, `X-Webhook-Signature`, and `X-Webhook-Id` headers. Reject repeated instances of these headers in your HTTP adapter. The signing secret is specific to the destination and is not the project delivery key.

```java
import com.hookstride.sdk.WebhookVerifier;

var delivery = WebhookVerifier.verifyDelivery(
    rawRequestBytes, timestampHeader, signatureHeader,
    System.getenv("HOOKSTRIDE_SIGNING_SECRET"), webhookIdHeader);
if (delivery.isEmpty()) {
    // Return HTTP 401; do not apply side effects.
} else {
    var envelope = delivery.get();
    // Deduplicate by envelope.eventId() before applying side effects.
}
```

The default timestamp tolerance is five minutes in either direction. For raw or mapped payloads, use `verifySignature`, which authenticates the bytes and timestamp only. A mapped payload can include `event.id` in its signed body for deduplication; don't trust an unsigned ID or type header by itself.

Run the tests with `mvn -f sdk/java/pom.xml verify`. The contract tests use fixed, synthetic request data and never send webhooks.

### Credit exhaustion receipts

Only with API v2, the SDK advertises `X-Hookstride-Accept-Held-Events: 1`. A new HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; expired held events are not delivered or charged. Ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; after an uncertain request, manually retry only with the same origin, API version, idempotency key and unchanged event data. The SDK never changes API versions or automatically resubmits. `created` is true for new 201/202 receipts, not proof of delivery.
