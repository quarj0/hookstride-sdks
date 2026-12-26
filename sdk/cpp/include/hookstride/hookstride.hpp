#pragma once

#include <chrono>
#include <cstdint>
#include <stdexcept>
#include <optional>
#include <string>
#include <string_view>

#include <nlohmann/json.hpp>

namespace hookstride {

struct event_request {
    std::string destination_id;
    std::string event_type;
    nlohmann::json payload;
    std::string idempotency_key;
};

struct event_acceptance {
    std::string id;
    std::string status;
    bool created;
    std::string credit_hold_expires_at;
};

class request_error : public std::runtime_error {
public:
    explicit request_error(long http_status);
    long http_status() const noexcept { return http_status_; }

private:
    long http_status_;
};

struct client_options {
    std::string base_url = "https://api.hookstride.com";
    std::chrono::milliseconds timeout = std::chrono::seconds(15);
    // Optional PEM CA bundle for this client, e.g. for local HTTPS testing.
    // TLS certificate and hostname verification always remain enabled.
    std::string ca_bundle;
    // Canonical production/development HTTPS defaults to v2; other origins default to v1.
    std::optional<std::string> api_version;
};

class client {
public:
    explicit client(std::string delivery_api_key, client_options options = {});
    event_acceptance send_event(const event_request& request) const;
    std::string_view api_version() const noexcept { return v2_ ? "v2" : "v1"; }

private:
    std::string key_;
    std::string event_url_;
    client_options options_;
    bool v2_ = false;
};

struct delivery_headers {
    std::string_view timestamp;
    std::string_view signature;
};

std::int64_t unix_time_seconds() noexcept;

bool verify_signature(std::string_view raw_body, delivery_headers headers,
                      std::string_view signing_secret,
                      std::int64_t now_seconds = unix_time_seconds(),
                      std::int64_t tolerance_seconds = 300) noexcept;

// Use only with the default JSON envelope; raw and mapped bodies do not
// necessarily include an authenticated event ID. Do not trust header values
// other than the verified timestamp/signature or a separately bound ID.
bool verify_envelope(std::string_view raw_body, delivery_headers headers,
                     std::string_view signing_secret, std::string_view webhook_id,
                     std::int64_t now_seconds = unix_time_seconds(),
                     std::int64_t tolerance_seconds = 300) noexcept;

} // namespace hookstride
