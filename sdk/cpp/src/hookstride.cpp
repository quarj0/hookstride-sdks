#include <hookstride/hookstride.hpp>

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <regex>
#include <limits>
#include <memory>
#include <utility>

#include <curl/curl.h>
#include <openssl/core_names.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/params.h>

namespace hookstride {
namespace {

constexpr std::size_t response_limit = 1024 * 1024;
constexpr std::int64_t largest_exact_js_integer = 9007199254740991LL;

template<class Pointer, auto Free>
struct cleanup {
    void operator()(Pointer* ptr) const noexcept { (void)Free(ptr); }
};

template<class Pointer, auto Free>
using owned = std::unique_ptr<Pointer, cleanup<Pointer, Free>>;

void initialize_curl() {
    // libcurl >= 7.85; initialization is once per process for SDK callers.
    // Avoid process-global cleanup while other libraries may still use curl.
    static const auto status = curl_global_init(CURL_GLOBAL_DEFAULT);
    if (status != CURLE_OK) throw std::runtime_error("Could not initialize HTTPS.");
}

bool printable(std::string_view value, unsigned char minimum, std::size_t max) {
    return !value.empty() && value.size() <= max &&
        std::all_of(value.begin(), value.end(), [minimum](unsigned char ch) {
            return ch >= minimum && ch <= 0x7e;
        });
}

std::string event_url(const std::string& origin, const std::optional<std::string>& version, bool& v2) {
    std::string_view input(origin);
    if (!input.starts_with("https://") || input.find_first_of("?#@\\") != input.npos ||
        !printable(input, 0x21, 2048)) {
        throw std::invalid_argument("base_url must be an HTTPS origin without credentials, path or query.");
    }
    auto rest = input.substr(8);
    if (rest.ends_with('/')) rest.remove_suffix(1);
    if (rest.empty() || rest.find('/') != rest.npos)
        throw std::invalid_argument("base_url must be an HTTPS origin without credentials, path or query.");

    owned<CURLU, curl_url_cleanup> parsed(curl_url());
    if (!parsed || curl_url_set(parsed.get(), CURLUPART_URL, origin.c_str(), 0) != CURLUE_OK) {
        throw std::invalid_argument("Invalid Hookstride HTTPS origin.");
    }
    // Compare the original authority, not libcurl's normalized host. Encoded
    // spellings and noncanonical ports do not implicitly select API v2.
    std::string authority(rest);
    std::transform(authority.begin(), authority.end(), authority.begin(), [](unsigned char c) {
        return static_cast<char>(c >= 'A' && c <= 'Z' ? c + ('a' - 'A') : c);
    });
    if (version && *version != "v1" && *version != "v2")
        throw std::invalid_argument("api_version must be v1 or v2.");
    v2 = version ? *version == "v2" :
        authority == "api.hookstride.com" || authority == "api.hookstride.com:443" ||
        authority == "api-dev.hookstride.com" || authority == "api-dev.hookstride.com:443";
    if (curl_url_set(parsed.get(), CURLUPART_PATH, v2 ? "/api/v2/events/" : "/api/v1/events/", 0) != CURLUE_OK)
        throw std::invalid_argument("Invalid Hookstride HTTPS origin.");
    char* raw = nullptr;
    const auto status = curl_url_get(parsed.get(), CURLUPART_URL, &raw, 0);
    owned<char, curl_free> url(raw);
    if (status != CURLUE_OK || !url) throw std::invalid_argument("Invalid Hookstride HTTPS origin.");
    return url.get();
}

bool valid_deadline(const std::string& value) {
    // RFC3339 date/time with an explicit UTC offset, including fractional seconds.
    static const std::regex pattern(R"(^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]{1,9})?(Z|[+-]([0-9]{2}):([0-9]{2}))$)");
    std::smatch fields;
    if (value.size() > 128 || !std::regex_match(value, fields, pattern)) return false;
    const int year = std::stoi(fields[1]), month = std::stoi(fields[2]), day = std::stoi(fields[3]);
    const std::chrono::year_month_day date{std::chrono::year(year), std::chrono::month(static_cast<unsigned>(month)), std::chrono::day(static_cast<unsigned>(day))};
    return year > 0 && date.ok() && std::stoi(fields[4]) < 24 &&
        std::stoi(fields[5]) < 60 && std::stoi(fields[6]) < 60 &&
        (fields[8] == "Z" || (std::stoi(fields[9]) < 24 && std::stoi(fields[10]) < 60));
}

void validate_payload(const nlohmann::json& value) {
    if (value.is_binary() || value.is_discarded() ||
        (value.is_number_float() && !std::isfinite(value.get<double>()))) {
        throw std::invalid_argument("Payload must contain only valid JSON values.");
    }
    if (value.is_structured()) {
        for (const auto& child : value.items()) validate_payload(child.value());
    }
}

std::size_t read_response(char* bytes, std::size_t size, std::size_t count, void* context) noexcept {
    if (size && count > std::numeric_limits<std::size_t>::max() / size) return 0;
    const auto length = size * count;
    auto& target = *static_cast<std::string*>(context);
    if (length > response_limit - target.size()) return 0;
    try {
        target.append(bytes, length);
        return length;
    } catch (...) {
        return 0;
    }
}

template<class Value>
void set(CURL* curl, CURLoption option, Value value) {
    if (curl_easy_setopt(curl, option, value) != CURLE_OK)
        throw std::runtime_error("Could not configure Hookstride HTTPS request.");
}

void append(owned<curl_slist, curl_slist_free_all>& list, const std::string& line) {
    auto* next = curl_slist_append(list.get(), line.c_str());
    if (!next) throw std::runtime_error("Could not prepare Hookstride request headers.");
    (void)list.release();
    list.reset(next);
}

int nibble(char value) noexcept {
    if (value >= '0' && value <= '9') return value - '0';
    if (value >= 'a' && value <= 'f') return value - 'a' + 10;
    if (value >= 'A' && value <= 'F') return value - 'A' + 10;
    return -1;
}

bool timestamp_value(std::string_view timestamp, std::int64_t& seconds) noexcept {
    if (timestamp.empty() || timestamp.size() > 16 ||
        (timestamp.size() > 1 && timestamp.front() == '0') ||
        !std::all_of(timestamp.begin(), timestamp.end(), [](char ch) {
            return ch >= '0' && ch <= '9';
        })) return false;
    const auto end = timestamp.data() + timestamp.size();
    const auto parsed = std::from_chars(timestamp.data(), end, seconds);
    return parsed.ec == std::errc{} && parsed.ptr == end && seconds <= largest_exact_js_integer;
}

} // namespace

request_error::request_error(long http_status)
    : std::runtime_error("Hookstride event request failed (HTTP " + std::to_string(http_status) + ")."),
      http_status_(http_status) {}

client::client(std::string delivery_api_key, client_options options)
    : key_(std::move(delivery_api_key)), options_(std::move(options)) {
    if (!printable(key_, 0x21, 4096))
        throw std::invalid_argument("A project delivery API key is required.");
    if (options_.timeout.count() <= 0 ||
        options_.timeout.count() > std::numeric_limits<long>::max())
        throw std::invalid_argument("A positive millisecond timeout is required.");
    if (options_.ca_bundle.find('\0') != std::string::npos)
        throw std::invalid_argument("Invalid CA bundle path.");
    initialize_curl();
    event_url_ = event_url(options_.base_url, options_.api_version, v2_);
}

event_acceptance client::send_event(const event_request& request) const {
    if (request.destination_id.empty() || !printable(request.event_type, 0x20, 160))
        throw std::invalid_argument("A destination ID and event type are required.");
    if (!printable(request.idempotency_key, 0x21, 255))
        throw std::invalid_argument("Idempotency key must contain 1–255 printable ASCII characters without spaces.");

    std::string body;
    try {
        validate_payload(request.payload);
        const auto payload = request.payload.dump();
        if (payload.size() > (v2_ ? 256u : 64u) * 1024u)
            throw std::invalid_argument("JSON payload exceeds the selected API version limit.");
        body = nlohmann::json{{"endpoint", request.destination_id},
                              {"event_type", request.event_type}}.dump();
        body.pop_back();
        body += ",\"payload\":" + payload + "}";
    } catch (const nlohmann::json::exception&) {
        throw std::invalid_argument("Could not encode the event request as valid UTF-8 JSON.");
    }

    std::string response;
    owned<curl_slist, curl_slist_free_all> headers;
    append(headers, "Authorization: Bearer " + key_);
    append(headers, "Content-Type: application/json");
    append(headers, "Idempotency-Key: " + request.idempotency_key);
    if (v2_) append(headers, "X-Hookstride-Accept-Held-Events: 1");
    owned<CURL, curl_easy_cleanup> curl(curl_easy_init());
    if (!curl) throw std::runtime_error("Could not initialize Hookstride HTTPS request.");
    set(curl.get(), CURLOPT_URL, event_url_.c_str());
    set(curl.get(), CURLOPT_PROTOCOLS_STR, "https");
    set(curl.get(), CURLOPT_FOLLOWLOCATION, 0L);
    set(curl.get(), CURLOPT_SSL_VERIFYPEER, 1L);
    set(curl.get(), CURLOPT_SSL_VERIFYHOST, 2L);
    if (!options_.ca_bundle.empty()) set(curl.get(), CURLOPT_CAINFO, options_.ca_bundle.c_str());
    set(curl.get(), CURLOPT_NOSIGNAL, 1L);
    set(curl.get(), CURLOPT_TIMEOUT_MS, static_cast<long>(options_.timeout.count()));
    set(curl.get(), CURLOPT_HTTPHEADER, headers.get());
    set(curl.get(), CURLOPT_POST, 1L);
    set(curl.get(), CURLOPT_POSTFIELDS, body.data());
    set(curl.get(), CURLOPT_POSTFIELDSIZE_LARGE, static_cast<curl_off_t>(body.size()));
    set(curl.get(), CURLOPT_WRITEFUNCTION, &read_response);
    set(curl.get(), CURLOPT_WRITEDATA, &response);

    if (curl_easy_perform(curl.get()) != CURLE_OK)
        throw std::runtime_error("Hookstride HTTPS request did not complete.");
    long http_status = 0;
    if (curl_easy_getinfo(curl.get(), CURLINFO_RESPONSE_CODE, &http_status) != CURLE_OK)
        throw std::runtime_error("Could not read the Hookstride HTTP status.");
    if (http_status != 200 && http_status != 201 && !(v2_ && http_status == 202)) throw request_error(http_status);

    auto event = nlohmann::json::parse(response, nullptr, false);
    if (!event.is_object() || !event.contains("id") || !event["id"].is_string() ||
        !event.contains("status") || !event["status"].is_string() ||
        event["id"].get_ref<const std::string&>().empty() || event["status"].get_ref<const std::string&>().empty())
        throw std::runtime_error("Hookstride returned an invalid event response.");
    const auto status = event["status"].get<std::string>();
    if (v2_) {
        static const std::regex uuid(R"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})");
        if (!std::regex_match(event["id"].get_ref<const std::string&>(), uuid) ||
            (status != "pending" && status != "delivering" && status != "delivered" &&
             status != "failed" && status != "held_for_credits" && status != "expired_for_credits"))
            throw std::runtime_error("Hookstride returned an invalid event response.");
    }
    const auto held = status == "held_for_credits" || status == "expired_for_credits";
    std::string deadline;
    if (event.contains("credit_hold_expires_at") && event["credit_hold_expires_at"].is_string())
        deadline = event["credit_hold_expires_at"].get<std::string>();
    if ((!v2_ && held) || (http_status == 202 && status != "held_for_credits") ||
        (held && (http_status == 201 || !valid_deadline(deadline))))
        throw std::runtime_error("Hookstride returned an invalid credit-hold response.");
    return {event["id"].get<std::string>(), status, http_status == 201 || http_status == 202, deadline};
}

std::int64_t unix_time_seconds() noexcept {
    return std::chrono::duration_cast<std::chrono::seconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

bool verify_signature(std::string_view raw_body, delivery_headers headers,
                      std::string_view signing_secret, std::int64_t now_seconds,
                      std::int64_t tolerance_seconds) noexcept {
    std::int64_t seconds = 0;
    if (signing_secret.empty() || now_seconds < 0 || tolerance_seconds < 0 ||
        now_seconds > largest_exact_js_integer || tolerance_seconds > largest_exact_js_integer ||
        !timestamp_value(headers.timestamp, seconds) ||
        (now_seconds > seconds ? now_seconds - seconds : seconds - now_seconds) > tolerance_seconds ||
        headers.signature.size() != 67 || !headers.signature.starts_with("v1="))
        return false;

    std::array<unsigned char, 32> supplied{};
    for (std::size_t i = 0; i < supplied.size(); ++i) {
        const int upper = nibble(headers.signature[3 + 2 * i]);
        const int lower = nibble(headers.signature[4 + 2 * i]);
        if (upper < 0 || lower < 0) return false;
        supplied[i] = static_cast<unsigned char>((upper << 4) | lower);
    }

    owned<EVP_MAC, EVP_MAC_free> mac(EVP_MAC_fetch(nullptr, "HMAC", nullptr));
    if (!mac) return false;
    owned<EVP_MAC_CTX, EVP_MAC_CTX_free> context(EVP_MAC_CTX_new(mac.get()));
    if (!context) return false;
    char sha[] = "SHA256";
    OSSL_PARAM params[] = {
        OSSL_PARAM_construct_utf8_string(OSSL_MAC_PARAM_DIGEST, sha, 0),
        OSSL_PARAM_construct_end(),
    };
    auto uchar = [](std::string_view s) {
        return reinterpret_cast<const unsigned char*>(s.data());
    };
    constexpr unsigned char dot = '.';
    std::array<unsigned char, 32> digest{};
    std::size_t length = 0;
    return EVP_MAC_init(context.get(), uchar(signing_secret), signing_secret.size(), params) == 1 &&
        EVP_MAC_update(context.get(), uchar(headers.timestamp), headers.timestamp.size()) == 1 &&
        EVP_MAC_update(context.get(), &dot, 1) == 1 &&
        (raw_body.empty() || EVP_MAC_update(context.get(), uchar(raw_body), raw_body.size()) == 1) &&
        EVP_MAC_final(context.get(), digest.data(), &length, digest.size()) == 1 &&
        length == digest.size() && CRYPTO_memcmp(digest.data(), supplied.data(), digest.size()) == 0;
}

bool verify_envelope(std::string_view raw_body, delivery_headers headers,
                     std::string_view signing_secret, std::string_view webhook_id,
                     std::int64_t now_seconds, std::int64_t tolerance_seconds) noexcept {
    if (webhook_id.empty() ||
        !verify_signature(raw_body, headers, signing_secret, now_seconds, tolerance_seconds))
        return false;
    try {
        const auto event = nlohmann::json::parse(raw_body.begin(), raw_body.end(), nullptr, false);
        if (!event.is_object()) return false;
        const auto id = event.find("id");
        const auto type = event.find("type");
        const auto created = event.find("created_at");
        return id != event.end() && id->is_string() &&
            id->get_ref<const std::string&>() == webhook_id &&
            type != event.end() && type->is_string() && !type->get_ref<const std::string&>().empty() &&
            created != event.end() && created->is_string() && event.contains("data");
    } catch (...) {
        return false;
    }
}

} // namespace hookstride
