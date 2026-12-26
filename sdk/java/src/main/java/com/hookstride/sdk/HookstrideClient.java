package com.hookstride.sdk;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.LocalDateTime;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;

/** Thread-safe server-side sender for Hookstride project events. */
public final class HookstrideClient {
    private static final URI DEFAULT_ORIGIN = URI.create("https://api.hookstride.com");
    private static final Duration TIMEOUT = Duration.ofSeconds(15);
    private static final int RESPONSE_LIMIT = 1024 * 1024;
    private static final Pattern KEY = Pattern.compile("[!-~]+");
    private static final Pattern IDEMPOTENCY = Pattern.compile("[!-~]{1,255}");
    private static final Pattern EVENT_TYPE = Pattern.compile("[ -~]{1,160}");
    private static final Pattern EVENT_UUID = Pattern.compile(
            "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}");
    private static final java.util.Set<String> V2_STATES = java.util.Set.of(
            "pending", "delivering", "delivered", "failed", "held_for_credits", "expired_for_credits");
    private static final Pattern HOLD_DEADLINE = Pattern.compile(
            "[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}" +
            "(?:\\.[0-9]{1,9})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])");
    static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);

    private final String apiKey;
    private final URI eventUrl;
    private final Exchange exchange;
    private final String apiVersion;

    public HookstrideClient(String apiKey) {
        this(apiKey, DEFAULT_ORIGIN);
    }

    /** The optional base URI must be a trusted HTTPS origin, not user input. */
    public HookstrideClient(String apiKey, URI origin) {
        this(apiKey, origin, null, secureExchange());
    }

    /** Select v1 or v2 independently of the origin, with no automatic fallback. */
    public HookstrideClient(String apiKey, URI origin, String apiVersion) {
        this(apiKey, origin, requireVersion(apiVersion), secureExchange());
    }

    HookstrideClient(String apiKey, URI origin, Exchange exchange) {
        this(apiKey, origin, null, exchange);
    }

    HookstrideClient(String apiKey, URI origin, String apiVersion, Exchange exchange) {
        if (apiKey == null || !KEY.matcher(apiKey).matches()) {
            throw new IllegalArgumentException("A project delivery API key is required.");
        }
        if (origin == null || !"https".equalsIgnoreCase(origin.getScheme()) ||
                origin.getHost() == null || origin.getRawUserInfo() != null ||
                !(origin.getRawPath().isEmpty() || origin.getRawPath().equals("/")) ||
                origin.getRawQuery() != null || origin.getRawFragment() != null) {
            throw new IllegalArgumentException("Origin must be HTTPS with no credentials, path, query or fragment.");
        }
        this.apiKey = apiKey;
        // Only the exact canonical production or development origin selects v2 by default.
        String authority = origin.getRawAuthority();
        boolean canonicalHookstride = "api.hookstride.com".equalsIgnoreCase(authority) ||
                "api.hookstride.com:443".equalsIgnoreCase(authority) ||
                "api-dev.hookstride.com".equalsIgnoreCase(authority) ||
                "api-dev.hookstride.com:443".equalsIgnoreCase(authority);
        this.apiVersion = apiVersion != null ? requireVersion(apiVersion) : canonicalHookstride ? "v2" : "v1";
        this.eventUrl = origin.resolve("/api/" + this.apiVersion + "/events/");
        this.exchange = Objects.requireNonNull(exchange);
    }

    private static String requireVersion(String value) {
        if (!"v1".equals(value) && !"v2".equals(value)) {
            throw new IllegalArgumentException("Select API version v1 or v2.");
        }
        return value;
    }

    /** Accepts a new event, or returns the existing event for the same idempotency key and data. */
    public Submission sendEvent(String destinationId, String eventType, JsonNode payload,
            String idempotencyKey) throws IOException, InterruptedException {
        if (destinationId == null || destinationId.isBlank() || eventType == null ||
                !EVENT_TYPE.matcher(eventType).matches() || payload == null || payload.isMissingNode()) {
            throw new IllegalArgumentException("A destination ID, event type and JSON payload are required.");
        }
        if (idempotencyKey == null || !IDEMPOTENCY.matcher(idempotencyKey).matches()) {
            throw new IllegalArgumentException("Idempotency key must have 1–255 printable ASCII characters without spaces.");
        }
        validatePayload(payload, 0);
        // Serialize once, then meter the exact UTF-8 payload bytes, not the
        // outer request envelope. Construct the envelope from encoded fields.
        byte[] body;
        try {
            byte[] encodedPayload = JSON.writeValueAsBytes(payload);
            int limit = apiVersion.equals("v2") ? 256 * 1024 : 64 * 1024;
            if (encodedPayload.length > limit) {
                throw new IllegalArgumentException("JSON payload exceeds the selected API version limit.");
            }
            var message = new ByteArrayOutputStream(encodedPayload.length + 128);
            message.writeBytes("{\"endpoint\":".getBytes(StandardCharsets.UTF_8));
            message.writeBytes(JSON.writeValueAsBytes(destinationId));
            message.writeBytes(",\"event_type\":".getBytes(StandardCharsets.UTF_8));
            message.writeBytes(JSON.writeValueAsBytes(eventType));
            message.writeBytes(",\"payload\":".getBytes(StandardCharsets.UTF_8));
            message.writeBytes(encodedPayload);
            message.write('}');
            body = message.toByteArray();
        } catch (IOException e) {
            throw new IOException("Could not serialize the event payload.");
        }
        HttpRequest.Builder builder = HttpRequest.newBuilder(eventUrl)
                .timeout(TIMEOUT)
                .header("Authorization", "Bearer " + apiKey)
                .header("Content-Type", "application/json")
                .header("Idempotency-Key", idempotencyKey);
        if (apiVersion.equals("v2")) {
            builder.header("X-Hookstride-Accept-Held-Events", "1");
        }
        HttpRequest request = builder.POST(HttpRequest.BodyPublishers.ofByteArray(body)).build();
        Response response = exchange.send(request);
        if (response.status != 200 && response.status != 201 &&
                !(apiVersion.equals("v2") && response.status == 202)) {
            throw new HookstrideException(response.status);
        }
        try {
            JsonNode event = JSON.readTree(response.body);
            if (event != null && event.isObject() && nonemptyText(event.get("id")) &&
                    nonemptyText(event.get("status"))) {
                String status = event.get("status").textValue();
                if (apiVersion.equals("v2") && (!EVENT_UUID.matcher(event.get("id").textValue()).matches()
                        || !V2_STATES.contains(status))) {
                    throw new IOException("Hookstride returned an invalid event response.");
                }
                boolean held = status.equals("held_for_credits") || status.equals("expired_for_credits");
                String deadline = nonemptyText(event.get("credit_hold_expires_at"))
                        ? event.get("credit_hold_expires_at").textValue() : null;
                if ((response.status == 202 && !status.equals("held_for_credits")) ||
                        (held && (!apiVersion.equals("v2") || response.status == 201 ||
                                !validHoldDeadline(deadline)))) {
                    throw new IOException("Hookstride returned an invalid credit-hold response.");
                }
                return new Submission(event.get("id").textValue(), status,
                        response.status == 201 || response.status == 202, deadline);
            }
        } catch (IOException ignored) {
            // Omit the raw response and parser error from the public error.
        }
        throw new IOException("Hookstride returned an invalid event response.");
    }

    private static boolean validHoldDeadline(String value) {
        if (value == null || !HOLD_DEADLINE.matcher(value).matches()) {
            return false;
        }
        int offsetLength = value.endsWith("Z") ? 1 : 6;
        try {
            return LocalDateTime.parse(value.substring(0, value.length() - offsetLength)).getYear() > 0;
        } catch (DateTimeParseException e) {
            return false;
        }
    }

    private static void validatePayload(JsonNode value, int depth) {
        if (depth > 100) {
            throw new IllegalArgumentException("Payload nesting exceeds 100 levels.");
        }
        if (value.isPojo() || value.isMissingNode() ||
                (value.isFloatingPointNumber() && !value.isBigDecimal() &&
                        !Double.isFinite(value.doubleValue()))) {
            throw new IllegalArgumentException("Payload must be valid JSON with finite numbers.");
        }
        value.forEach(child -> validatePayload(child, depth + 1));
    }

    static boolean nonemptyText(JsonNode value) {
        return value != null && value.isTextual() && !value.textValue().isEmpty();
    }

    private static Exchange secureExchange() {
        var client = HttpClient.newBuilder().connectTimeout(TIMEOUT)
                .followRedirects(HttpClient.Redirect.NEVER).build();
        return request -> {
            var pending = client.sendAsync(request, info ->
                    info.statusCode() == 200 || info.statusCode() == 201 || info.statusCode() == 202
                            ? new BoundedBody()
                            : HttpResponse.BodySubscribers.replacing(new byte[0]));
            try {
                var response = pending.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
                return new Response(response.statusCode(), response.body());
            } catch (InterruptedException e) {
                pending.cancel(true);
                throw e;
            } catch (TimeoutException e) {
                pending.cancel(true);
                throw new IOException("Hookstride event request timed out.");
            } catch (ExecutionException e) {
                throw new IOException("Hookstride event request could not complete.");
            }
        };
    }

    private static final class BoundedBody implements HttpResponse.BodySubscriber<byte[]> {
        private final CompletableFuture<byte[]> result = new CompletableFuture<>();
        private final ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        private Flow.Subscription subscription;

        @Override
        public CompletionStage<byte[]> getBody() { return result; }

        @Override
        public void onSubscribe(Flow.Subscription value) {
            subscription = value;
            value.request(1);
        }

        @Override
        public void onNext(List<ByteBuffer> chunks) {
            for (ByteBuffer chunk : chunks) {
                if (chunk.remaining() > RESPONSE_LIMIT - bytes.size()) {
                    subscription.cancel();
                    result.completeExceptionally(new IOException("Hookstride event response exceeded the size limit."));
                    return;
                }
                byte[] data = new byte[chunk.remaining()];
                chunk.get(data);
                bytes.writeBytes(data);
            }
            subscription.request(1);
        }

        @Override
        public void onError(Throwable failure) { result.completeExceptionally(failure); }

        @Override
        public void onComplete() { result.complete(bytes.toByteArray()); }
    }

    @FunctionalInterface
    interface Exchange {
        Response send(HttpRequest request) throws IOException, InterruptedException;
    }

    record Response(int status, byte[] body) {}

    /** A successful API submission, not a destination delivery receipt. */
    public record Submission(String eventId, String status, boolean created, String creditHoldExpiresAt) {
        // Preserve the existing source-level constructor for ordinary responses.
        public Submission(String eventId, String status, boolean created) {
            this(eventId, status, created, null);
        }
    }
}
