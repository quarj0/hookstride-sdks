# Hookstride C++ SDK

Send a signed webhook through Hookstride from a server-side C++ application, or verify deliveries on your receiver. This SDK is currently distributed in this repository; no package registry release is required to try the source build.

## Build and install

Use a C++20 compiler, CMake 3.21+, libcurl 7.85+ with HTTPS, OpenSSL 3, and nlohmann/json 3.10+. On Ubuntu 24.04, the build dependencies are `g++ cmake libcurl4-openssl-dev libssl-dev nlohmann-json3-dev`. The offline tests also use Python 3.9+ and the `openssl` command.

From the repository root:

```sh
cmake -S sdk/cpp -B build/hookstride-cpp -DCMAKE_BUILD_TYPE=Release
cmake --build build/hookstride-cpp
ctest --test-dir build/hookstride-cpp --output-on-failure
cmake --install build/hookstride-cpp --prefix "$PWD/build/hookstride-cpp-install"
```

Add the install prefix to your consumer's `CMAKE_PREFIX_PATH`, then use:

```cmake
find_package(hookstride 0.2 CONFIG REQUIRED)
target_link_libraries(your_app PRIVATE hookstride::hookstride)
```

If you vendor this source tree instead, use `add_subdirectory(path/to/sdk/cpp)` and link the same target.

## Submit an event

Use a **project delivery API key**, not a Control API token. Set it in your server’s environment or secret store. Copy the destination ID from your project. Use the same idempotency key when retrying an uncertain submission of the same event.

```cpp
#include <cstdlib>
#include <hookstride/hookstride.hpp>
#include <iostream>

int main() {
    const auto* key = std::getenv("HOOKSTRIDE_API_KEY");
    const auto* destination = std::getenv("HOOKSTRIDE_DESTINATION_ID");
    if (!key || !destination) return 1;

    try {
        const hookstride::client sdk(key);
        const auto event = sdk.send_event({
            destination,
            "order.paid",
            {{"order_id", "123"}, {"amount", 250}},
            "order-paid-123",
        });
        std::cout << event.id << ' ' << event.status << '\n';
    } catch (const hookstride::request_error& failure) {
        std::cerr << "Event request failed (HTTP " << failure.http_status() << ")\n";
        return 1;
    } catch (const std::exception&) {
        std::cerr << "Could not confirm event submission\n";
        return 1;
    }
}
```

HTTP 201 means a new event was funded, HTTP 202 means a new event was durably held (`created == true`), and HTTP 200 means the idempotent response was returned. Neither guarantees delivery. Open **Delivery Logs** for the returned event ID to check the receiver's response. The client does not follow redirects or silently retry requests. The default timeout is 15 seconds.

## Verify a delivery

Read the exact request bytes before parsing JSON. Pass single values for `X-Webhook-Timestamp` and `X-Webhook-Signature`, and reject requests with duplicate copies of either header. Keep the **destination signing secret** on the receiver, separate from the API key.

```cpp
const hookstride::delivery_headers headers{timestamp_header, signature_header};
const bool authentic = hookstride::verify_signature(raw_body, headers, signing_secret);
```

Verification uses HMAC-SHA256 over `timestamp + "." + raw_body` and accepts at most five minutes of clock difference by default. Do not re-serialize the body before checking it. For the default envelope, use `verify_envelope(raw_body, headers, signing_secret, webhook_id_header)` to also match `X-Webhook-Id` against the authenticated body. For raw or mapped payloads, use `verify_signature` and deduplicate by an authenticated ID you included in the body. Signature verification does not by itself prevent replay.

### API version compatibility

The candidate defaults to API v2 (256 KiB serialized JSON payload maximum)
for canonical production and development. Other trusted HTTPS origins default
to API v1 (64 KiB). Explicitly select v1 or v2 only when the intended origin supports it;
there is no automatic fallback or retry. For example, `hookstride::client_options{.base_url = "https://api-dev.hookstride.com", .api_version = "v2"}`.
Use credentials for the selected environment. Production v2 availability must be
confirmed independently; SDK compatibility does not activate it.

### Credit exhaustion receipts

Only API v2 advertises `X-Hookstride-Accept-Held-Events: 1`. A new HTTP 202 receipt
is accepted but not queued: its status is `held_for_credits` and it includes the
immutable `credit_hold_expires_at` deadline. Replenish existing credits before
expiry; ordinary retries of the same ID are not newly charged. A repeated
idempotency key returns the original receipt. HTTP 429 remains retryable
non-acceptance; never generate a different key merely because the request was
uncertain. `created` is true for new 201/202 receipts, not proof of delivery.
