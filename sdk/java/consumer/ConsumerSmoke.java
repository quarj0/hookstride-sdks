import com.fasterxml.jackson.databind.ObjectMapper;
import com.hookstride.sdk.HookstrideClient;
import com.hookstride.sdk.WebhookVerifier;
import java.nio.charset.StandardCharsets;
import java.time.*;

public class ConsumerSmoke {
    public static void main(String... args) {
        new HookstrideClient("local-fixture-key");
        if (!new ObjectMapper().createObjectNode().put("orderId", "123").has("orderId")) {
            throw new AssertionError("Jackson runtime is unavailable");
        }
        byte[] raw = "{\"message\":\"café\"}".getBytes(StandardCharsets.UTF_8);
        var time = Clock.fixed(Instant.ofEpochSecond(1796515200L), ZoneOffset.UTC);
        if (!WebhookVerifier.verifySignature(raw, "1796515200",
                "v1=af5455b06b2e10bc07ac12c300f8027ab1f8608df54aa15f7c474ff6d84a3915",
                "test-secret", time, Duration.ofMinutes(5))) {
            throw new AssertionError("Packaged SDK did not validate the fixture");
        }
    }
}
