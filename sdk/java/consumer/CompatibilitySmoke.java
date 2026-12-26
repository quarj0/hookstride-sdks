import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.hookstride.sdk.HookstrideClient;
import com.hookstride.sdk.HookstrideException;
import java.io.IOException;
import java.net.URI;

/** Standalone external consumer of the packaged SDK, using a synthetic CA. */
public class CompatibilitySmoke {
    private static final ObjectMapper JSON = new ObjectMapper();

    private static void check(boolean condition) {
        if (!condition) throw new AssertionError("Native HTTPS compatibility assertion failed");
    }

    private static HookstrideClient.Submission send(HookstrideClient client, String key, JsonNode payload)
            throws Exception {
        return client.sendEvent("fixture", "compat.test", payload, key);
    }

    private static void rejectsHttp(HookstrideClient client, String key, JsonNode payload, int status)
            throws Exception {
        try {
            send(client, key, payload);
            throw new AssertionError("Unexpected accepted HTTP error");
        } catch (HookstrideException e) {
            check(e.status() == status);
        }
    }

    private static void rejectsReceipt(HookstrideClient client, String key, JsonNode payload)
            throws Exception {
        try {
            send(client, key, payload);
            throw new AssertionError("Unexpected malformed receipt acceptance");
        } catch (HookstrideException e) {
            throw new AssertionError("Expected malformed response rather than HTTP error");
        } catch (IOException e) {
            check(e.getMessage().contains("invalid event response"));
        }
    }

    public static void main(String... args) throws Exception {
        check(args.length == 1 && args[0].startsWith("https://127.0.0.1:"));
        URI origin = URI.create(args[0]);
        JsonNode payload = JSON.createObjectNode().put("x", 1);
        for (String version : new String[] {"v1", "v2"}) {
            // This arbitrary fixture HTTPS origin must default to v1.
            HookstrideClient client = version.equals("v1")
                    ? new HookstrideClient("fixture-key", origin)
                    : new HookstrideClient("fixture-key", origin, "v2");
            var accepted = send(client, "same", payload);
            check(accepted.created());
            var duplicate = send(client, "same", payload);
            check(!duplicate.created() && duplicate.eventId().equals(accepted.eventId()));
            rejectsHttp(client, "rate", payload, 429);
            rejectsHttp(client, "redirect", payload, 307);
            if (version.equals("v2")) {
                var held = send(client, "hold", payload);
                check(held.created() && held.status().equals("held_for_credits")
                        && held.creditHoldExpiresAt().equals("2026-12-22T00:00:00Z"));
                check(!send(client, "hold", payload).created());
                for (String key : new String[] {"bad-id", "bad-status", "bad-deadline"}) {
                    rejectsReceipt(client, key, payload);
                }
            } else {
                rejectsHttp(client, "hold", payload, 202);
            }
            rejectsReceipt(client, "malformed", payload);
            int limit = (version.equals("v1") ? 64 : 256) * 1024;
            String exact = "é".repeat((limit - 2) / 2);
            check(send(client, "cap", JSON.getNodeFactory().textNode(exact)).created());
            try {
                send(client, "oversized", JSON.getNodeFactory().textNode(exact + "x"));
                throw new AssertionError("Accepted oversized payload");
            } catch (IllegalArgumentException expected) {
                // The server trace proves no POST.
            }
        }
    }
}
