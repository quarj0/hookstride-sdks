#include <hookstride/hookstride.hpp>

#include <cstdlib>
#include <iostream>
#include <limits>
#include <string>
#include <utility>

namespace {
void require(bool ok, const char* label) {
    if (!ok) {
        std::cerr << "Check failed: " << label << '\n';
        std::exit(EXIT_FAILURE);
    }
}

void signatures() {
    using namespace hookstride;
    constexpr auto now = 1796515200;
    constexpr std::string_view timestamp = "1796515200";
    // Same UTF-8 bytes and independent HMAC vector as the Node contract test.
    constexpr std::string_view envelope = R"({"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"})";
    constexpr std::string_view signature = "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864";
    const delivery_headers headers{timestamp, signature};
    require(verify_signature(envelope, headers, "test-secret", now + 300), "exact past tolerance");
    require(verify_signature(envelope, headers, "test-secret", now - 300), "exact future tolerance");
    require(verify_envelope(envelope, headers, "test-secret", "test-event", now), "bound envelope");
    require(!verify_envelope(envelope, headers, "test-secret", "another-event", now), "unsigned ID mismatch");
    require(!verify_signature(envelope, headers, "test-secret", now + 301), "stale");
    require(!verify_signature(envelope, headers, "test-secret", now - 301), "future");
    require(!verify_signature(envelope, headers, "wrong", now), "wrong signing secret");
    require(!verify_signature(envelope, headers, "", now), "empty signing secret");
    require(!verify_signature(std::string(envelope) + "\n", headers, "test-secret", now), "changed original bytes");
    require(!verify_signature(envelope, {"01796515200", signature}, "test-secret", now), "leading zero timestamp");
    require(!verify_signature(envelope, {"1796515200,1796515200", signature}, "test-secret", now), "joined timestamps");
    require(!verify_signature(envelope, {timestamp, std::string(signature) + "," + std::string(signature)}, "test-secret", now), "joined signatures");
    require(!verify_signature(envelope, {timestamp, std::string(signature) + "\r\n"}, "test-secret", now), "trailing newline");
    require(!verify_signature(envelope, {timestamp, "v1=xyz"}, "test-secret", now), "malformed signature");
    constexpr std::string_view raw = R"({"message":"café"})";
    constexpr std::string_view raw_signature = "v1=af5455b06b2e10bc07ac12c300f8027ab1f8608df54aa15f7c474ff6d84a3915";
    require(verify_signature(raw, {timestamp, raw_signature}, "test-secret", now), "original body");
    require(!verify_envelope(raw, {timestamp, raw_signature}, "test-secret", "test-event", now), "raw JSON is not envelope");
    constexpr std::string_view mapped = R"({"v":"test-event"})";
    constexpr std::string_view mapped_signature = "v1=49be88f6e8ed025b56290fe5fcc0495c9aa3ed8dcd656f3d48d4cd427820985b";
    require(verify_signature(mapped, {timestamp, mapped_signature}, "test-secret", now), "mapped body");
    require(!verify_envelope(mapped, {timestamp, mapped_signature}, "test-secret", "test-event", now), "mapped JSON is not envelope");
}
}

int main(int argc, char* argv[]) {
    using namespace hookstride;
    require(argc == 3, "HTTPS fixture arguments");
    signatures();
    const auto origin = std::string(argv[1]);
    client sdk("test-api-key", {.base_url = origin, .ca_bundle = argv[2], .api_version = "v2"});
    client legacy("test-api-key", {.base_url = origin, .ca_bundle = argv[2]});
    require(legacy.api_version() == "v1", "noncanonical origin defaults to v1");
    require(client("test-api-key").api_version() == "v2", "canonical production defaults to v2");
    require(client("test-api-key", {.base_url = "https://API.HOOKSTRIDE.COM:443/"}).api_version() == "v2", "canonical production default port");
    require(client("test-api-key", {.base_url = "https://api.hookstride.com:00443"}).api_version() == "v1", "noncanonical production port");
    require(client("test-api-key", {.base_url = "https://api.hookstride.com:8443"}).api_version() == "v1", "custom production port");
    require(client("test-api-key", {.api_version = "v1"}).api_version() == "v1", "explicit production v1");
    require(client("test-api-key", {.base_url = "https://API-DEV.HOOKSTRIDE.COM:443/"}).api_version() == "v2", "canonical development defaults to v2");
    try {
        require(client("test-api-key", {.base_url = "https://%61pi-dev.hookstride.com"}).api_version() == "v1", "normalized host spelling must not select v2");
    } catch (const std::invalid_argument&) {}
    require(client("test-api-key", {.base_url = "https://api-dev.hookstride.com:444"}).api_version() == "v1", "noncanonical port defaults to v1");
    require(client("test-api-key", {.base_url = "https://api-dev.hookstride.com", .api_version = "v1"}).api_version() == "v1", "explicit override");
    require(sdk.api_version() == "v2", "explicit v2");
    try {
        client invalid("test-api-key", {.api_version = ""});
        require(false, "reject empty explicit API version");
    } catch (const std::invalid_argument&) {}
    auto request = event_request{
        "58323a05-0abe-4d01-956e-d97f6e0b62bd", "payment.completed",
        {{"amount", 250}}, "payment-order-123",
    };
    const auto accepted = sdk.send_event(request);
    require(accepted.created && accepted.id == "58323a05-0abe-4d01-956e-d97f6e0b62bd" && accepted.status == "pending", "HTTP 201 contract");
    const auto repeated = sdk.send_event(request);
    require(!repeated.created && repeated.id == accepted.id, "HTTP 200 idempotent response");

    request.idempotency_key = "hold";
    const auto held = sdk.send_event(request);
    require(held.created && held.id == "8ab23a05-0abe-4d01-956e-d97f6e0b62bd" && held.status == "held_for_credits" &&
            held.credit_hold_expires_at == "2026-12-22T00:00:00Z", "HTTP 202 negotiated hold");
    const auto held_repeat = sdk.send_event(request);
    require(!held_repeat.created && held_repeat.id == held.id, "HTTP 200 held receipt repeat");

    for (const auto& [key, expected_status] : {std::pair{"conflict", 409}, {"redirect", 302}, {"capacity", 429}}) {
        request.idempotency_key = key;
        try {
            (void)sdk.send_event(request);
            require(false, "reject unexpected HTTP success");
        } catch (const request_error& err) {
            require(err.http_status() == expected_status, "expose HTTP status");
            require(std::string(err.what()).find("private response") == std::string::npos,
                    "sanitize receiver response");
        }
    }

    request.idempotency_key = "v1-accepted";
    require(legacy.send_event(request).status == "PENDING", "legacy v1 acceptance");
    request.idempotency_key = "v1-hold";
    try { (void)legacy.send_event(request); require(false, "v1 rejects 202"); }
    catch (const request_error& err) { require(err.http_status() == 202, "v1 202 HTTP error"); }
    for (const auto* key : {"bad-deadline", "bad-calendar", "no-zone", "long-fraction", "new-held", "expired-202", "empty-status", "bad-id", "bad-status", "numeric-id", "numeric-status"}) {
        request.idempotency_key = key;
        try { (void)sdk.send_event(request); require(false, "reject invalid receipt"); }
        catch (const request_error&) { require(false, "receipt mismatch, not HTTP failure"); }
        catch (const std::runtime_error&) {}
    }
    for (auto* selected : {&legacy, &sdk}) {
        const auto size = (selected->api_version() == "v2" ? 256u : 64u) * 1024u;
        request.idempotency_key = std::string(selected->api_version()) + "-limit";
        request.payload = std::string(size - 2, 'a');
        require(selected->send_event(request).status == (selected->api_version() == "v2" ? "pending" : "PENDING"), "exact payload limit accepted");
        request.payload = std::string(size - 1, 'a');
        try { (void)selected->send_event(request); require(false, "reject oversized payload"); }
        catch (const std::invalid_argument&) {}
    }
    request.payload = {{"amount", 250}};
    request.idempotency_key = "bad\r\nheader";
    try {
        (void)sdk.send_event(request);
        require(false, "block invalid request header");
    } catch (const std::invalid_argument&) {}
    request.idempotency_key = "bad-number";
    request.payload = {{"amount", std::numeric_limits<double>::infinity()}};
    try {
        (void)sdk.send_event(request);
        require(false, "reject non-finite payload number");
    } catch (const std::invalid_argument&) {}

    for (const auto& bad_origin : {"http://localhost", "https://a.example/path", "https://a.example/?",
                                  "https://a.example/#", "https://user@a.example"}) {
        try {
            client unsafe("test-api-key", {.base_url = bad_origin});
            require(false, "reject invalid origin");
        } catch (const std::invalid_argument&) {}
    }

    request.idempotency_key = "untrusted-ca";
    request.payload = {{"amount", 250}};
    try {
        (void)client("test-api-key", {.base_url = origin}).send_event(request);
        require(false, "reject untrusted certificate");
    } catch (const request_error&) {
        require(false, "TLS verification must stop the request before HTTPS response");
    } catch (const std::runtime_error&) {}
    std::cout << "Offline HTTPS and signing contracts passed\n";
}
