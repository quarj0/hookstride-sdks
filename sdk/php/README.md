# Hookstride PHP SDK

Send events from a PHP server and verify deliveries on your webhook receiver. This pre-release package is not published to Packagist. It requires PHP 8.2 or later and the cURL extension.

## Run from a checkout

```sh
cd sdk/php
composer install
composer test
```

## Send an event

Use the project delivery API key, not a Control API token or a destination signing secret. Load it from your server's secret store.

```php
<?php
require __DIR__ . '/vendor/autoload.php';

$client = new Hookstride\Client(getenv('HOOKSTRIDE_API_KEY') ?: '');
$result = $client->sendEvent(
    endpoint: 'DESTINATION_UUID',
    eventType: 'order.completed',
    payload: ['order_id' => 'order-42'],
    idempotencyKey: 'order-42-completed',
);
echo $result['event']['id'];
```

Keep the same idempotency key and event data when retrying an uncertain request. `created` is true for a new HTTP 201 or durably held HTTP 202 acceptance, and false for a reused HTTP 200 event. Acceptance is not delivery. Confirm the event and its successful HTTP attempt in Delivery Logs. An HTTP error throws `Hookstride\HookstrideException` with a `status` property; response bodies are not included in exceptions. The SDK makes one request and does not automatically retry.

## Verify an incoming delivery

Read the untouched request body before JSON decoding. Use the signing secret for the destination that sent the webhook.

```php
<?php
require __DIR__ . '/vendor/autoload.php';

$body = file_get_contents('php://input');
$event = is_string($body) ? Hookstride\Verifier::verifyDelivery(
    body: $body,
    timestamp: $_SERVER['HTTP_X_WEBHOOK_TIMESTAMP'] ?? '',
    signature: $_SERVER['HTTP_X_WEBHOOK_SIGNATURE'] ?? '',
    signingSecret: getenv('HOOKSTRIDE_SIGNING_SECRET') ?: '',
    webhookId: $_SERVER['HTTP_X_WEBHOOK_ID'] ?? '',
) : null;

if ($event === null) {
    http_response_code(401);
    return;
}

// Deduplicate by $event->id and durably process $event->data before returning 2xx.
```

`verifyDelivery` requires the default envelope and verifies that the delivery ID header matches the signed body. For raw or mapped payloads, call `verifySignature` before parsing and use an authenticated identifier from your payload for deduplication. Do not rely on the unsigned event-type or ID headers for those formats. The default timestamp tolerance is five minutes.

See the [Hookstride docs](https://hookstride.com/docs#webhook-security) for signing details and delivery behavior.

### API version compatibility

The candidate defaults to API v2 (256 KiB serialized JSON payload maximum)
for canonical production and development. Other trusted HTTPS origins default
to API v1 (64 KiB). Explicitly select v1 or v2 only when the intended origin supports it;
there is no automatic fallback or retry. For example, `new Hookstride\Client($key, baseUrl: 'https://api-dev.hookstride.com', apiVersion: 'v2')`.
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
