package com.hookstride.sdk;

import static org.junit.jupiter.api.Assertions.*;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpRequest;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class ContractTest {
    private static final String TIMESTAMP = "1796515200";
    private static final String SIGNATURE =
            "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864";
    private static final String SECRET = "test-secret";
    private static final Duration TOLERANCE = Duration.ofMinutes(5);
    private static final URI ORIGIN = URI.create("https://api.hookstride.com");
    private static final byte[] ENVELOPE = bytes("""
            {"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"}
            """.stripTrailing());

    private static byte[] bytes(String value) { return value.getBytes(StandardCharsets.UTF_8); }

    private static Clock clock(long delta) {
        return Clock.fixed(Instant.ofEpochSecond(Long.parseLong(TIMESTAMP) + delta), ZoneOffset.UTC);
    }

    @Test
    void sendsDocumentedRequestAndDistinguishesNewAndExistingEvent() throws Exception {
        var times = new AtomicInteger();
        var sender = new HookstrideClient("test-key", ORIGIN, request -> {
            assertEquals("https://api.hookstride.com/api/v2/events/", request.uri().toString());
            assertEquals("POST", request.method());
            assertEquals(Duration.ofSeconds(15), request.timeout().orElseThrow());
            assertEquals("Bearer test-key", request.headers().firstValue("Authorization").orElseThrow());
            assertEquals("application/json", request.headers().firstValue("Content-Type").orElseThrow());
            assertEquals("order-123", request.headers().firstValue("Idempotency-Key").orElseThrow());
            assertEquals("1", request.headers().firstValue("X-Hookstride-Accept-Held-Events").orElseThrow());
            assertEquals(HookstrideClient.JSON.readTree(
                    "{\"endpoint\":\"dest\",\"event_type\":\"order.paid\",\"payload\":{\"amount\":250}}"),
                    HookstrideClient.JSON.readTree(requestBody(request)));
            return new HookstrideClient.Response(times.getAndIncrement() == 0 ? 201 : 200,
                    bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"pending\"}"));
        });
        var payload = HookstrideClient.JSON.createObjectNode().put("amount", 250);
        assertEquals(new HookstrideClient.Submission("12345678-1234-4234-8234-123456789abc", "pending", true),
                sender.sendEvent("dest", "order.paid", payload, "order-123"));
        assertEquals(new HookstrideClient.Submission("12345678-1234-4234-8234-123456789abc", "pending", false),
                sender.sendEvent("dest", "order.paid", payload, "order-123"));
    }

    @Test
    void validatesNegotiatedCreditHoldAcceptance() throws Exception {
        var times = new AtomicInteger();
        var sender = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
            assertEquals("1", request.headers().firstValue("X-Hookstride-Accept-Held-Events").orElseThrow());
            return new HookstrideClient.Response(times.getAndIncrement() == 0 ? 202 : 200,
                    bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"held_for_credits\",\"credit_hold_expires_at\":\"2026-12-22T00:00:00Z\"}"));
        });
        var payload = HookstrideClient.JSON.createObjectNode();
        assertEquals(new HookstrideClient.Submission("12345678-1234-4234-8234-123456789abc", "held_for_credits", true, "2026-12-22T00:00:00Z"),
                sender.sendEvent("dest", "order.paid", payload, "order-123"));
        assertEquals(new HookstrideClient.Submission("12345678-1234-4234-8234-123456789abc", "held_for_credits", false, "2026-12-22T00:00:00Z"),
                sender.sendEvent("dest", "order.paid", payload, "order-123"));
        var malformed = new HookstrideClient("test-key", ORIGIN, "v2",
                request -> new HookstrideClient.Response(202, bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"pending\"}")));
        assertThrows(IOException.class, () -> malformed.sendEvent("dest", "order.paid", payload, "one"));
    }

    @Test
    void rejectsInvalidInputWithoutSendingAndDoesNotLeakResponseDetails() throws Exception {
        var times = new AtomicInteger();
        var sender = new HookstrideClient("test-key", ORIGIN, request -> {
            times.incrementAndGet();
            return new HookstrideClient.Response(409, bytes("private response text"));
        });
        var payload = HookstrideClient.JSON.createObjectNode();
        assertThrows(IllegalArgumentException.class,
                () -> sender.sendEvent("dest", "test", payload, "bad key"));
        assertThrows(IllegalArgumentException.class,
                () -> sender.sendEvent("dest", "test", payload.put("price", Double.NaN), "one"));
        assertEquals(0, times.get());
        payload.remove("price");
        var e = assertThrows(HookstrideException.class, () -> sender.sendEvent("dest", "test", payload, "one"));
        assertEquals(409, e.status());
        assertFalse(e.getMessage().contains("private response text"));
        assertEquals(1, times.get());
    }

    @Test
    void refusesNonHttpsOrCredentialBearingOrigins() {
        for (String url : new String[] {"http://example.test", "https://user:pass@example.test",
                "https://example.test/?query", "https://example.test/#fragment", "https://example.test/nested"}) {
            assertThrows(IllegalArgumentException.class,
                    () -> new HookstrideClient("key", URI.create(url), request -> null));
        }
    }

    @Test
    void hidesMalformedSuccessBodyAndRejectsRedirectStatus() throws Exception {
        var invalid = new HookstrideClient("key", ORIGIN,
                request -> new HookstrideClient.Response(201, bytes("{private detail}")));
        var failing = assertThrows(IOException.class, () -> invalid.sendEvent(
                "dest", "test", HookstrideClient.JSON.createObjectNode(), "one"));
        assertFalse(failing.getMessage().contains("private detail"));
        var redirect = new HookstrideClient("key", ORIGIN,
                request -> new HookstrideClient.Response(307, new byte[0]));
        assertEquals(307, assertThrows(HookstrideException.class, () -> redirect.sendEvent(
                "dest", "test", HookstrideClient.JSON.createObjectNode(), "one")).status());
    }

    @Test
    void versionDefaultsAndExplicitOverridesDoNotSwitchOrigins() throws Exception {
        String[][] cases = {
                {"https://api.hookstride.com", "v2"},
                {"https://API.HOOKSTRIDE.COM:443/", "v2"},
                {"https://api.hookstride.com:0443", "v1"},
                {"https://api.hookstride.com:8443", "v1"},
                {"https://api-dev.hookstride.com", "v2"},
                {"https://API-DEV.HOOKSTRIDE.COM:443/", "v2"},
                {"https://api-dev.hookstride.com:8443", "v1"},
                {"https://example.test", "v1"}
        };
        var payload = HookstrideClient.JSON.createObjectNode();
        for (String[] item : cases) {
            URI origin = URI.create(item[0]);
            String version = item[1];
            var client = new HookstrideClient("test-key", origin, request -> {
                assertEquals("/api/" + version + "/events/", request.uri().getPath());
                assertEquals(origin.getRawAuthority(), request.uri().getRawAuthority());
                assertEquals(version.equals("v2"),
                        request.headers().firstValue("X-Hookstride-Accept-Held-Events").isPresent());
                assertEquals("same-key", request.headers().firstValue("Idempotency-Key").orElseThrow());
                return new HookstrideClient.Response(201, bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"pending\"}"));
            });
            client.sendEvent("dest", "test", payload, "same-key");
        }
        var explicit = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
            assertEquals("/api/v2/events/", request.uri().getPath());
            assertEquals("1", request.headers().firstValue("X-Hookstride-Accept-Held-Events").orElseThrow());
            return new HookstrideClient.Response(201, bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"pending\"}"));
        });
        explicit.sendEvent("dest", "test", payload, "same-key");
        var explicitV1 = new HookstrideClient("test-key", ORIGIN, "v1", request -> {
            assertEquals("/api/v1/events/", request.uri().getPath());
            assertTrue(request.headers().firstValue("X-Hookstride-Accept-Held-Events").isEmpty());
            return new HookstrideClient.Response(201, bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"pending\"}"));
        });
        explicitV1.sendEvent("dest", "test", payload, "same-key");
        assertThrows(IllegalArgumentException.class, () -> new HookstrideClient("test-key", ORIGIN, "v3"));
        assertThrows(IllegalArgumentException.class, () -> new HookstrideClient("test-key", ORIGIN, (String) null));
    }

    @Test
    void capsSerializedUtf8PayloadNotOuterRequest() throws Exception {
        for (String version : new String[] {"v1", "v2"}) {
            int limit = version.equals("v1") ? 64 * 1024 : 256 * 1024;
            String value = "é".repeat((limit - 2) / 2);
            var calls = new AtomicInteger();
            var client = new HookstrideClient("test-key", ORIGIN, version, request -> {
                calls.incrementAndGet();
                byte[] body = requestBody(request);
                assertTrue(body.length > limit);
                assertEquals(value, HookstrideClient.JSON.readTree(body).get("payload").textValue());
                return new HookstrideClient.Response(201, bytes("{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"pending\"}"));
            });
            client.sendEvent("dest", "test", HookstrideClient.JSON.getNodeFactory().textNode(value), "same-key");
            assertThrows(IllegalArgumentException.class, () -> client.sendEvent(
                    "dest", "test", HookstrideClient.JSON.getNodeFactory().textNode(value + "x"), "same-key"));
            assertEquals(1, calls.get());
        }
    }

    @Test
    void rejectsHeldReceiptsFromV1AndMalformedV2WithoutResubmitting() throws Exception {
        var calls = new AtomicInteger();
        var payload = HookstrideClient.JSON.createObjectNode();
        String held = "{\"id\":\"12345678-1234-4234-8234-123456789abc\",\"status\":\"held_for_credits\",\"credit_hold_expires_at\":\"2026-12-27T00:00:00.123456789Z\"}";
        String expired = held.replace("held_for_credits", "expired_for_credits");
        for (int code : new int[] {200, 201, 202}) {
            var v1 = new HookstrideClient("test-key", ORIGIN, "v1", request -> {
                calls.incrementAndGet();
                return new HookstrideClient.Response(code, bytes(held));
            });
            if (code == 202) {
                assertEquals(202, assertThrows(HookstrideException.class,
                        () -> v1.sendEvent("dest", "test", payload, "same-key")).status());
            } else {
                assertThrows(IOException.class, () -> v1.sendEvent("dest", "test", payload, "same-key"));
            }
        }
        for (String invalid : new String[] {
                "bad", "2026-12-27T00:00:00", "2026-02-29T00:00:00Z",
                "2026-12-27T25:00:00Z", "2026-12-27T00:00:00+00:99"
        }) {
            var v2 = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
                calls.incrementAndGet();
                return new HookstrideClient.Response(202, bytes(held.replace("2026-12-27T00:00:00.123456789Z", invalid)));
            });
            assertThrows(IOException.class, () -> v2.sendEvent("dest", "test", payload, "same-key"));
        }
        var wrongStatus = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
            calls.incrementAndGet();
            return new HookstrideClient.Response(201, bytes(held));
        });
        assertThrows(IOException.class, () -> wrongStatus.sendEvent("dest", "test", payload, "same-key"));
        var expired202 = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
            calls.incrementAndGet();
            return new HookstrideClient.Response(202, bytes(expired));
        });
        assertThrows(IOException.class, () -> expired202.sendEvent("dest", "test", payload, "same-key"));
        var duplicate = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
            calls.incrementAndGet();
            return new HookstrideClient.Response(200, bytes(expired));
        });
        assertFalse(duplicate.sendEvent("dest", "test", payload, "same-key").created());
        var rateLimited = new HookstrideClient("test-key", ORIGIN, "v2", request -> {
            calls.incrementAndGet();
            return new HookstrideClient.Response(429, bytes("private response"));
        });
        assertEquals(429, assertThrows(HookstrideException.class,
                () -> rateLimited.sendEvent("dest", "test", payload, "same-key")).status());
        assertEquals(12, calls.get());
    }

    @Test
    void acceptsSignedDefaultEnvelopeAndBindsTheEventId() {
        var delivery = WebhookVerifier.verifyDelivery(ENVELOPE, TIMESTAMP, SIGNATURE, SECRET,
                "test-event", clock(300), TOLERANCE).orElseThrow();
        assertEquals("test-event", delivery.eventId());
        assertEquals("payment.completed", delivery.eventType());
        assertEquals("café", delivery.data().get("message").asText());
        assertTrue(WebhookVerifier.verifyDelivery(ENVELOPE, TIMESTAMP, SIGNATURE, SECRET,
                "forged-id", clock(0), TOLERANCE).isEmpty());
    }

    @Test
    void verifiesRawAndMappedPayloadsButDoesNotAcceptThemAsDefaultEnvelopes() {
        String[] bodies = {"{\"message\":\"café\"}", "{\"v\":\"test-event\"}"};
        String[] signatures = {
                "v1=af5455b06b2e10bc07ac12c300f8027ab1f8608df54aa15f7c474ff6d84a3915",
                "v1=49be88f6e8ed025b56290fe5fcc0495c9aa3ed8dcd656f3d48d4cd427820985b"};
        for (int i = 0; i < bodies.length; ++i) {
            assertTrue(WebhookVerifier.verifySignature(bytes(bodies[i]), TIMESTAMP,
                    signatures[i], SECRET, clock(0), TOLERANCE));
            assertTrue(WebhookVerifier.verifyDelivery(bytes(bodies[i]), TIMESTAMP,
                    signatures[i], SECRET, "test-event", clock(0), TOLERANCE).isEmpty());
        }
    }

    @Test
    void rejectsStaleFutureMalformedAndTamperedDeliveries() {
        assertFalse(WebhookVerifier.verifySignature(ENVELOPE, TIMESTAMP, SIGNATURE, SECRET, clock(301), TOLERANCE));
        assertFalse(WebhookVerifier.verifySignature(ENVELOPE, TIMESTAMP, SIGNATURE, SECRET, clock(-301), TOLERANCE));
        assertFalse(WebhookVerifier.verifySignature(ENVELOPE, " " + TIMESTAMP, SIGNATURE, SECRET, clock(0), TOLERANCE));
        assertFalse(WebhookVerifier.verifySignature(ENVELOPE, TIMESTAMP, SIGNATURE + "," + SIGNATURE, SECRET, clock(0), TOLERANCE));
        assertFalse(WebhookVerifier.verifySignature(bytes("{}"), TIMESTAMP, SIGNATURE, SECRET, clock(0), TOLERANCE));
        assertFalse(WebhookVerifier.verifySignature(ENVELOPE, TIMESTAMP, SIGNATURE, "other", clock(0), TOLERANCE));
    }

    private static byte[] requestBody(HttpRequest request) throws IOException, InterruptedException {
        var collected = new CompletableFuture<byte[]>();
        var bytes = new ByteArrayOutputStream();
        request.bodyPublisher().orElseThrow().subscribe(new Flow.Subscriber<ByteBuffer>() {
            public void onSubscribe(Flow.Subscription subscription) { subscription.request(Long.MAX_VALUE); }
            public void onNext(ByteBuffer data) {
                byte[] chunk = new byte[data.remaining()];
                data.get(chunk);
                bytes.writeBytes(chunk);
            }
            public void onError(Throwable failure) { collected.completeExceptionally(failure); }
            public void onComplete() { collected.complete(bytes.toByteArray()); }
        });
        try {
            return collected.get(5, TimeUnit.SECONDS);
        } catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException e) {
            throw new IOException("Could not read the fixture request body.", e);
        }
    }
}
