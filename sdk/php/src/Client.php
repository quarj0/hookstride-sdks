<?php

declare(strict_types=1);

namespace Hookstride;

use Closure;
use InvalidArgumentException;
use JsonException;
use RuntimeException;
use stdClass;

final class Client
{
    private const MAX_RESPONSE_BYTES = 1_048_576;
    private readonly string $eventsUrl;
    private readonly bool $v2;
    /** @var Closure(string, list<string>, string): array{int,string} */
    private readonly Closure $transport;

    /**
     * Base URL is a trusted deployment setting, not request input.
     * Custom transports must not redirect, log credentials, or disable TLS verification.
     *
     * @param null|callable(string, list<string>, string): array{int,string} $transport
     */
    public function __construct(
        #[\SensitiveParameter] private readonly string $apiKey,
        string $baseUrl = 'https://api.hookstride.com',
        ?callable $transport = null,
        ?string $apiVersion = null,
    ) {
        if (!preg_match('/\A[!-~]+\z/D', $apiKey)) {
            throw new InvalidArgumentException('A project delivery API key is required.');
        }

        // Require a canonical HTTPS origin before handing the URL to libcurl.
        if (!preg_match(
            '~\Ahttps://(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/?\z~D',
            $baseUrl,
        ) || filter_var($baseUrl, FILTER_VALIDATE_URL) === false) {
            throw new InvalidArgumentException('Base URL must be an HTTPS origin without credentials or a path.');
        }

        if ($apiVersion !== null && !in_array($apiVersion, ['v1', 'v2'], true)) {
            throw new InvalidArgumentException('apiVersion must be v1 or v2.');
        }
        $authority = strtolower(rtrim(substr($baseUrl, 8), '/'));
        $this->v2 = $apiVersion === null
            ? in_array($authority, ['api.hookstride.com', 'api.hookstride.com:443', 'api-dev.hookstride.com', 'api-dev.hookstride.com:443'], true)
            : $apiVersion === 'v2';
        $this->eventsUrl = rtrim($baseUrl, '/') . ($this->v2 ? '/api/v2/events/' : '/api/v1/events/');
        $this->transport = $transport === null
            ? self::post(...)
            : Closure::fromCallable($transport);
    }

    /** @return array{eventsUrl: string, apiKey: string} */
    public function __debugInfo(): array
    {
        return ['eventsUrl' => $this->eventsUrl, 'apiKey' => '[redacted]'];
    }

    /**
     * @return array{event: array<string,mixed>, created: bool}
     */
    public function sendEvent(
        string $endpoint,
        string $eventType,
        #[\SensitiveParameter] mixed $payload,
        #[\SensitiveParameter] string $idempotencyKey,
    ): array {
        if ($endpoint === '' || !preg_match('/\A[\x20-\x7e]{1,160}\z/D', $eventType)) {
            throw new InvalidArgumentException('A destination ID and a valid event type are required.');
        }
        if (!preg_match('/\A[!-~]{1,255}\z/D', $idempotencyKey)) {
            throw new InvalidArgumentException('Idempotency key must be 1–255 printable ASCII characters without spaces.');
        }
        try {
            $flags = JSON_THROW_ON_ERROR | JSON_PRESERVE_ZERO_FRACTION;
            $encodedPayload = json_encode($payload, $flags);
            if (strlen($encodedPayload) > ($this->v2 ? 256 : 64) * 1024) {
                throw new InvalidArgumentException('JSON payload exceeds the selected API version limit.');
            }
            $body = substr(json_encode(['endpoint' => $endpoint, 'event_type' => $eventType], $flags), 0, -1)
                . ',"payload":' . $encodedPayload . '}';
        } catch (JsonException) {
            throw new InvalidArgumentException('Payload must be valid JSON.');
        }

        $headers = ['Authorization: Bearer ' . $this->apiKey, 'Content-Type: application/json',
            'Idempotency-Key: ' . $idempotencyKey];
        if ($this->v2) {
            $headers[] = 'X-Hookstride-Accept-Held-Events: 1';
        }
        [$status, $response] = ($this->transport)($this->eventsUrl, $headers, $body);
        if ($status !== 200 && $status !== 201 && !($this->v2 && $status === 202)) {
            throw new HookstrideException($status);
        }
        if (strlen($response) > self::MAX_RESPONSE_BYTES) {
            throw new RuntimeException('Hookstride event response is too large.');
        }
        try {
            // The preserving decoder can convert an enormous JSON number to a
            // PHP string. Check receipt field types against the plain decode first.
            $typedEvent = json_decode($response, false, 512, JSON_THROW_ON_ERROR);
            $event = json_decode($response, false, 512, JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING);
        } catch (JsonException) {
            throw new RuntimeException('Hookstride returned an invalid event response.');
        }
        if (!$typedEvent instanceof stdClass || !is_string($typedEvent->id ?? null) || $typedEvent->id === ''
            || !is_string($typedEvent->status ?? null) || $typedEvent->status === '') {
            throw new RuntimeException('Hookstride returned an invalid event response.');
        }
        if ($this->v2 && (!preg_match('/\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\z/D', $event->id)
            || !in_array($event->status, ['pending', 'delivering', 'delivered', 'failed', 'held_for_credits', 'expired_for_credits'], true))) {
            throw new RuntimeException('Hookstride returned an invalid event response.');
        }
        $held = in_array($event->status, ['held_for_credits', 'expired_for_credits'], true);
        if ((!$this->v2 && $held) || ($status === 202 && $event->status !== 'held_for_credits')
            || ($held && ($status === 201 || !self::validDeadline($typedEvent->credit_hold_expires_at ?? null)))) {
            throw new RuntimeException('Hookstride returned an invalid credit-hold response.');
        }
        return ['event' => get_object_vars($event), 'created' => $status === 201 || $status === 202];
    }

    private static function validDeadline(mixed $value): bool
    {
        return is_string($value) && strlen($value) <= 128
            && preg_match('/\A([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]{1,9})?(Z|[+-]([0-9]{2}):([0-9]{2}))\z/D', $value, $m)
            && checkdate((int) $m[2], (int) $m[3], (int) $m[1])
            && (int) $m[4] < 24 && (int) $m[5] < 60 && (int) $m[6] < 60
            && ($m[7] === 'Z' || ((int) $m[8] < 24 && (int) $m[9] < 60));
    }

    /** @param list<string> $headers @return array{int,string} */
    private static function post(
        string $url,
        #[\SensitiveParameter] array $headers,
        #[\SensitiveParameter] string $body,
    ): array {
        $curl = curl_init($url);
        if ($curl === false) {
            throw new RuntimeException('Could not initialize Hookstride event transport.');
        }
        $response = '';
        $oversized = false;
        if (!curl_setopt_array($curl, [
            CURLOPT_POST => true,
            CURLOPT_POSTFIELDS => $body,
            CURLOPT_HTTPHEADER => $headers,
            CURLOPT_CONNECTTIMEOUT => 5,
            CURLOPT_TIMEOUT => 15,
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_SSL_VERIFYPEER => true,
            CURLOPT_SSL_VERIFYHOST => 2,
            CURLOPT_WRITEFUNCTION => static function (\CurlHandle $handle, string $chunk) use (&$response, &$oversized): int {
                if (strlen($response) + strlen($chunk) > self::MAX_RESPONSE_BYTES) {
                    $oversized = true;
                    return 0;
                }
                $response .= $chunk;
                return strlen($chunk);
            },
        ])) {
            throw new RuntimeException('Could not configure Hookstride event transport.');
        }
        if (curl_exec($curl) !== true) {
            if ($oversized) {
                throw new RuntimeException('Hookstride event response is too large.');
            }
            throw new RuntimeException('Hookstride event request could not complete.');
        }
        return [(int) curl_getinfo($curl, CURLINFO_RESPONSE_CODE), $response];
    }
}
