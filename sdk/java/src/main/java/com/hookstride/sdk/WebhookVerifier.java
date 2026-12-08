package com.hookstride.sdk;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Duration;
import java.util.HexFormat;
import java.util.Optional;
import java.util.regex.Pattern;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Authenticate Hookstride deliveries using the original, unparsed HTTP request body. */
public final class WebhookVerifier {
    private static final Pattern TIMESTAMP = Pattern.compile("(?:0|[1-9][0-9]{0,15})");
    private static final Pattern SIGNATURE = Pattern.compile("v1=[0-9a-fA-F]{64}");
    private static final Duration DEFAULT_TOLERANCE = Duration.ofMinutes(5);
    private static final long SAFE_INTEGER_MAX = 9_007_199_254_740_991L;

    private WebhookVerifier() {}

    /** Authenticates the raw bytes and timestamp, not the event ID or type headers. */
    public static boolean verifySignature(byte[] body, String timestamp, String signature, String secret) {
        return verifySignature(body, timestamp, signature, secret, Clock.systemUTC(), DEFAULT_TOLERANCE);
    }

    public static boolean verifySignature(byte[] body, String timestamp, String signature, String secret,
            Clock clock, Duration tolerance) {
        if (body == null || timestamp == null || !TIMESTAMP.matcher(timestamp).matches() ||
                signature == null || !SIGNATURE.matcher(signature).matches() ||
                secret == null || secret.isEmpty() || clock == null || tolerance == null ||
                tolerance.isNegative()) {
            return false;
        }
        long seconds = Long.parseLong(timestamp);
        long now = clock.instant().getEpochSecond();
        if (seconds > SAFE_INTEGER_MAX || now < 0 || now > SAFE_INTEGER_MAX ||
                Math.max(seconds, now) - Math.min(seconds, now) > tolerance.getSeconds()) {
            return false;
        }
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            mac.update(timestamp.getBytes(StandardCharsets.US_ASCII));
            mac.update((byte) '.');
            mac.update(body);
            return MessageDigest.isEqual(mac.doFinal(), HexFormat.of().parseHex(signature, 3, signature.length()));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("HmacSHA256 is unavailable.", e);
        }
    }

    /** Verifies the default envelope and binds the webhook ID header to the signed event ID. */
    public static Optional<Delivery> verifyDelivery(byte[] body, String timestamp, String signature,
            String secret, String webhookId) {
        return verifyDelivery(body, timestamp, signature, secret, webhookId,
                Clock.systemUTC(), DEFAULT_TOLERANCE);
    }

    public static Optional<Delivery> verifyDelivery(byte[] body, String timestamp, String signature,
            String secret, String webhookId, Clock clock, Duration tolerance) {
        if (webhookId == null || webhookId.isEmpty() || body == null) {
            return Optional.empty();
        }
        // The bytes authenticated must be exactly the bytes parsed, even if a caller shares its array.
        byte[] snapshot = body.clone();
        if (!verifySignature(snapshot, timestamp, signature, secret, clock, tolerance)) {
            return Optional.empty();
        }
        try {
            String utf8 = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(snapshot)).toString();
            JsonNode event = HookstrideClient.JSON.readTree(utf8);
            if (event != null && event.isObject() && HookstrideClient.nonemptyText(event.get("id")) &&
                    webhookId.equals(event.get("id").textValue()) &&
                    HookstrideClient.nonemptyText(event.get("type")) &&
                    event.path("created_at").isTextual() && event.has("data")) {
                return Optional.of(new Delivery(webhookId, event.get("type").textValue(),
                        event.get("created_at").textValue(), event.get("data")));
            }
        } catch (IOException ignored) {
            // The caller handles a malformed but signed envelope like any other invalid delivery.
        }
        return Optional.empty();
    }

    public record Delivery(String eventId, String eventType, String createdAt, JsonNode data) {}
}
