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
import java.time.Duration;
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
    static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);

    private final String apiKey;
    private final URI eventUrl;
    private final Exchange exchange;

    public HookstrideClient(String apiKey) {
        this(apiKey, DEFAULT_ORIGIN);
    }

    /** The optional base URI must be a trusted HTTPS origin, not user input. */
    public HookstrideClient(String apiKey, URI origin) {
        this(apiKey, origin, secureExchange());
    }

    HookstrideClient(String apiKey, URI origin, Exchange exchange) {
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
        this.eventUrl = origin.resolve("/api/v2/events/");
        this.exchange = Objects.requireNonNull(exchange);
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
        var message = JSON.createObjectNode().put("endpoint", destinationId).put("event_type", eventType);
        message.set("payload", payload);
        HttpRequest request = HttpRequest.newBuilder(eventUrl)
                .timeout(TIMEOUT)
                .header("Authorization", "Bearer " + apiKey)
                .header("Content-Type", "application/json")
                .header("Idempotency-Key", idempotencyKey)
                .header("X-Hookstride-Accept-Held-Events", "1")
                .POST(HttpRequest.BodyPublishers.ofByteArray(JSON.writeValueAsBytes(message)))
                .build();
        Response response = exchange.send(request);
        if (response.status != 200 && response.status != 201 && response.status != 202) {
            throw new HookstrideException(response.status);
        }
        try {
            JsonNode event = JSON.readTree(response.body);
            if (event != null && event.isObject() && nonemptyText(event.get("id")) &&
                    nonemptyText(event.get("status"))) {
                String status = event.get("status").textValue();
                boolean held = status.equals("held_for_credits") || status.equals("expired_for_credits");
                String deadline = nonemptyText(event.get("credit_hold_expires_at"))
                        ? event.get("credit_hold_expires_at").textValue() : null;
                if ((response.status == 202 && !status.equals("held_for_credits")) ||
                        (held && deadline == null)) {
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
