<?php

declare(strict_types=1);

namespace Hookstride;

use JsonException;
use stdClass;

final class Verifier
{
    /**
     * Authenticate the timestamp and untouched body bytes. Headers other than
     * the timestamp and signature are not authenticated by this method.
     */
    public static function verifySignature(
        #[\SensitiveParameter] string $body,
        string $timestamp,
        string $signature,
        #[\SensitiveParameter] string $signingSecret,
        int $toleranceSeconds = 300,
        ?int $nowSeconds = null,
    ): bool {
        $nowSeconds ??= time();
        if (!preg_match('/\A(?:0|[1-9][0-9]{0,15})\z/D', $timestamp)
            || !preg_match('/\Av1=[a-fA-F0-9]{64}\z/D', $signature)
            || $signingSecret === '' || $toleranceSeconds < 0 || $nowSeconds < 0) {
            return false;
        }
        $seconds = filter_var($timestamp, FILTER_VALIDATE_INT, ['options' => ['min_range' => 0]]);
        if ($seconds === false || abs($nowSeconds - $seconds) > $toleranceSeconds) {
            return false;
        }
        $expected = hash_hmac('sha256', $timestamp . '.' . $body, $signingSecret);
        return hash_equals($expected, strtolower(substr($signature, 3)));
    }

    /**
     * Verify a default envelope and bind the supplied delivery ID to its signed ID.
     * For raw or mapped payloads, use verifySignature() and your own schema.
     */
    public static function verifyDelivery(
        #[\SensitiveParameter] string $body,
        string $timestamp,
        string $signature,
        #[\SensitiveParameter] string $signingSecret,
        string $webhookId,
        int $toleranceSeconds = 300,
        ?int $nowSeconds = null,
    ): ?stdClass {
        if (!self::verifySignature($body, $timestamp, $signature, $signingSecret, $toleranceSeconds, $nowSeconds)) {
            return null;
        }
        try {
            $envelope = json_decode($body, false, 512, JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING);
        } catch (JsonException) {
            return null;
        }
        if (!$envelope instanceof stdClass || !is_string($envelope->id ?? null)
            || $envelope->id === '' || $envelope->id !== $webhookId
            || !is_string($envelope->type ?? null) || $envelope->type === ''
            || !is_string($envelope->created_at ?? null) || !property_exists($envelope, 'data')) {
            return null;
        }
        return $envelope;
    }
}
