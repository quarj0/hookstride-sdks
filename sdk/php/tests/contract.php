<?php
declare(strict_types=1);

use Hookstride\Client;
use Hookstride\HookstrideException;
use Hookstride\Verifier;

require dirname(__DIR__) . '/vendor/autoload.php';

function equal(mixed $actual, mixed $expected, string $case): void
{
    if ($actual !== $expected) {
        throw new RuntimeException("Failed: $case");
    }
}

function raises(string $exception, Closure $operation): Throwable
{
    try {
        $operation();
    } catch (Throwable $thrown) {
        if ($thrown instanceof $exception) {
            return $thrown;
        }
        throw $thrown;
    }
    throw new RuntimeException("Expected $exception.");
}

$sent = 0;
$client = new Client('fixture-key', transport: static function (string $url, array $headers, string $body) use (&$sent): array {
    equal($url, 'https://api.hookstride.com/api/v2/events/', 'API path');
    equal($headers, ['Authorization: Bearer fixture-key', 'Content-Type: application/json', 'Idempotency-Key: order-42', 'X-Hookstride-Accept-Held-Events: 1'], 'authentication and idempotency');
    equal(json_decode($body, true, flags: JSON_THROW_ON_ERROR), [
        'endpoint' => 'destination-42', 'event_type' => 'order.completed', 'payload' => ['amount' => 250],
    ], 'event request');
    return [++$sent === 1 ? 201 : 200, '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"pending"}'];
});

$event = ['id' => '58323a05-0abe-4d01-956e-d97f6e0b62bd', 'status' => 'pending'];
equal($client->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'order-42'), ['event' => $event, 'created' => true], 'initial acceptance');
equal($client->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'order-42'), ['event' => $event, 'created' => false], 'idempotent acceptance');

raises(InvalidArgumentException::class, static fn () => $client->sendEvent('destination-42', 'order.completed', [], "unsafe\r\ninput"));
raises(InvalidArgumentException::class, static fn () => $client->sendEvent('destination-42', 'order.completed', INF, 'order-42'));
raises(InvalidArgumentException::class, static fn () => new Client("bad\nkey"));
foreach (['http://localhost', 'https://user@example.com', 'https://example.com/path', 'https://example.com/?'] as $invalidOrigin) {
    raises(InvalidArgumentException::class, static fn () => new Client('fixture-key', $invalidOrigin));
}
equal($sent, 2, 'invalid inputs do not send');

$held = ['id' => '8ab23a05-0abe-4d01-956e-d97f6e0b62bd', 'status' => 'held_for_credits', 'credit_hold_expires_at' => '2026-12-22T00:00:00Z'];
foreach ([202, 200] as $code) {
    $holdClient = new Client('fixture-key', transport: static fn () => [$code, json_encode($held)], apiVersion: 'v2');
    equal($holdClient->sendEvent('destination-42', 'order.completed', [], 'one'),
        ['event' => $held, 'created' => $code === 202], 'negotiated credit hold');
}
$nano = array_replace($held, ['credit_hold_expires_at' => '2026-12-22T00:00:00.123456789+01:00']);
$nanoClient = new Client('fixture-key', transport: static fn () => [202, json_encode($nano)], apiVersion: 'v2');
equal($nanoClient->sendEvent('destination-42', 'order.completed', [], 'one')['event'], $nano, 'valid nanosecond hold deadline');
$invalidHold = new Client('fixture-key', transport: static fn () => [202, '{"id":"event","status":"pending"}'], apiVersion: 'v2');
raises(RuntimeException::class, static fn () => $invalidHold->sendEvent('destination-42', 'order.completed', [], 'one'));
$invalid = new Client('fixture-key', transport: static fn () => [409, 'sensitive detail']);
$err = raises(HookstrideException::class, static fn () => $invalid->sendEvent('destination-42', 'order.completed', [], 'order-42'));
equal($err->status, 409, 'conflict status');
equal(str_contains($err->getMessage(), 'sensitive detail'), false, 'server detail omitted from errors');
$invalid = new Client('fixture-key', transport: static fn () => [201, '{"id":3,"status":"PENDING"}']);
raises(RuntimeException::class, static fn () => $invalid->sendEvent('destination-42', 'order.completed', [], 'order-42'));

foreach ([
    ['https://API.HOOKSTRIDE.COM:443/', null, 'v2'],
    ['https://api.hookstride.com:00443', null, 'v1'],
    ['https://api.hookstride.com:8443', null, 'v1'],
    ['https://api.hookstride.com', 'v1', 'v1'],
    ['https://API-DEV.HOOKSTRIDE.COM:443/', null, 'v2'],
    ['https://api-dev.hookstride.com:444', null, 'v1'],
    ['https://api-dev.hookstride.com:00443', null, 'v1'],
    ['https://api-dev.hookstride.com', 'v1', 'v1'],
    ['https://other.example', 'v2', 'v2'],
    ['https://other.example', null, 'v1'],
] as [$origin, $override, $version]) {
    $calls = 0;
    $sdk = new Client('fixture-key', $origin, static function ($url, $headers, $body) use ($version, &$calls): array {
        ++$calls;
        equal(str_ends_with($url, "/api/$version/events/"), true, 'selected API version');
        equal(in_array('X-Hookstride-Accept-Held-Events: 1', $headers, true), $version === 'v2', 'version-specific hold header');
        equal(in_array('Idempotency-Key: same-key', $headers, true), true, 'stable supplied key');
        return [201, $version === 'v2' ? '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"pending"}' : '{"id":"event","status":"PENDING"}'];
    }, $override);
    $limit = ($version === 'v2' ? 256 : 64) * 1024;
    $sdk->sendEvent('destination', 'event', str_repeat('a', $limit - 2), 'same-key');
    raises(InvalidArgumentException::class, static fn () => $sdk->sendEvent('destination', 'event', str_repeat('a', $limit - 1), 'same-key'));
    equal($calls, 1, 'exact byte boundary');
}
raises(InvalidArgumentException::class, static fn () => new Client('fixture-key', apiVersion: ''));
foreach ([
    ['v1', 202, $held, HookstrideException::class],
    ['v1', 200, $held, RuntimeException::class],
    ['v2', 201, $held, RuntimeException::class],
    ['v2', 202, array_replace($held, ['status' => 'expired_for_credits']), RuntimeException::class],
    ['v2', 202, array_replace($held, ['credit_hold_expires_at' => '2026-02-30T00:00:00Z']), RuntimeException::class],
    ['v2', 202, array_replace($held, ['credit_hold_expires_at' => '2026-12-22T00:00:00']), RuntimeException::class],
    ['v2', 202, array_replace($held, ['credit_hold_expires_at' => '2026-12-22T00:00:00.1234567890Z']), RuntimeException::class],
    ['v2', 429, $held, HookstrideException::class],
] as [$version, $code, $receipt, $type]) {
    $calls = 0;
    $sdk = new Client('fixture-key', transport: static function () use ($code, $receipt, &$calls): array {
        ++$calls;
        return [$code, json_encode($receipt)];
    }, apiVersion: $version);
    raises($type, static fn () => $sdk->sendEvent('destination', 'event', [], 'same-key'));
    equal($calls, 1, 'reject response without retry');
}

foreach ([
    ['v1', '{"id":9223372036854775808,"status":"PENDING"}'],
    ['v1', '{"id":"event","status":9223372036854775808}'],
    ['v2', '{"id":"event","status":"pending"}'],
    ['v2', '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"PENDING"}'],
    ['v2', '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"unknown"}'],
    ['v2', '{"id":9223372036854775808,"status":"pending"}'],
    ['v2', '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":9223372036854775808}'],
    ['v2', '{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"held_for_credits","credit_hold_expires_at":9223372036854775808}'],
] as [$version, $raw]) {
    $calls = 0;
    $sdk = new Client('fixture-key', transport: static function () use ($raw, &$calls): array {
        ++$calls;
        return [200, $raw];
    }, apiVersion: $version);
    raises(RuntimeException::class, static fn () => $sdk->sendEvent('destination', 'event', [], 'same-key'));
    equal($calls, 1, 'invalid receipt never rePOSTs');
}
$big = new Client('fixture-key', transport: static fn () => [200, '{"id":"event","status":"PENDING","value":9223372036854775808}'], apiVersion: 'v1');
equal($big->sendEvent('destination', 'event', [], 'key')['event']['value'], '9223372036854775808', 'preserve large ancillary number');

$body = '{"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"}';
$timestamp = '1796515200';
// Golden bytes from the Django delivery contract, shared with the Node SDK.
$signature = 'v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864';
$args = [$body, $timestamp, $signature, 'test-secret', 'test-event', 300, (int) $timestamp];
equal(Verifier::verifyDelivery(...$args)?->data?->message, 'café', 'canonical envelope');
equal(Verifier::verifyDelivery(...array_replace($args, [4 => 'another-event'])), null, 'header bound to signed ID');
equal(Verifier::verifyDelivery(...array_replace($args, [0 => $body . ' '])), null, 'body bytes cannot change');
equal(Verifier::verifyDelivery(...array_replace($args, [6 => (int) $timestamp + 301])), null, 'stale signature');
equal(Verifier::verifyDelivery(...array_replace($args, [6 => (int) $timestamp - 301])), null, 'future signature');
equal(Verifier::verifyDelivery(...array_replace($args, [1 => '0' . $timestamp])), null, 'noncanonical timestamp');
equal(Verifier::verifyDelivery(...array_replace($args, [2 => $signature . ',' . $signature])), null, 'ambiguous signature list');

$mapped = '{"message":"café"}';
$mappedSignature = 'v1=' . hash_hmac('sha256', $timestamp . '.' . $mapped, 'test-secret');
equal(Verifier::verifySignature($mapped, $timestamp, $mappedSignature, 'test-secret', 300, (int) $timestamp), true, 'mapped body authentication');
equal(Verifier::verifyDelivery($mapped, $timestamp, $mappedSignature, 'test-secret', 'test-event', 300, (int) $timestamp), null, 'mapped body is not an envelope');

if (isset($argv[1])) {
    $legacy = new Client('fixture-key', $argv[1]);
    equal($legacy->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'order-42'), ['event' => ['id' => 'event-42', 'status' => 'PENDING'], 'created' => true], 'local TLS v1 request');
    $err = raises(HookstrideException::class, static fn () => $legacy->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'hold'));
    equal($err->status, 202, 'local TLS v1 rejects v2-only 202');
    $live = new Client('fixture-key', $argv[1], apiVersion: 'v2');
    equal($live->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'order-42'), ['event' => ['id' => '58323a05-0abe-4d01-956e-d97f6e0b62bd', 'status' => 'pending'], 'created' => true], 'local TLS request');
    equal($live->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'hold'),
        ['event' => $held, 'created' => true], 'local TLS held receipt');
    $err = raises(HookstrideException::class, static fn () => $live->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'capacity'));
    equal($err->status, 429, 'local TLS rate limit without retry');
    $err = raises(HookstrideException::class, static fn () => $live->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'redirect'));
    equal($err->status, 307, 'do not forward credentials through redirects');
    equal($live->sendEvent('destination-42', 'order.completed', ['amount' => 250], 'assert-count')['event']['status'], 'pending', 'exact TLS request sequence without extra POSTs');
}

echo "PHP SDK contract checks passed.\n";
