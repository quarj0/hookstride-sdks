# Hookstride SDKs

Send application events to [Hookstride](https://hookstride.com/) and verify signed webhook deliveries in a server-side application.

## SDKs

| Language | Source and examples |
| --- | --- |
| Python | [Python SDK](sdk/python/) |
| JavaScript and TypeScript | [Node.js SDK](sdk/node/) |
| Go | [Go SDK](sdk/go/) |
| PHP | [PHP SDK](sdk/php/) |
| Java | [Java SDK](sdk/java/) |
| Rust | [Rust SDK](sdk/rust/) |
| Ruby | [Ruby SDK](sdk/ruby/) |
| C++ | [CMake SDK](sdk/cpp/) |

Each directory documents its runtime requirements, local setup, and protocol examples. This source repository does not imply that every SDK is available from a package registry. See the [Hookstride documentation](https://hookstride.com/docs#language-sdks) for current installation options. The [Hookstride CLI](https://pypi.org/project/hookstride-cli/) is a separate tool.

## Existing legacy Go SDK

```sh
go get github.com/quarj0/hookstride-sdks/sdk/go@v0.1.0
```

The historical tagged v0.1.0 targets API v1, not current production API v2. Stable 0.2.0 source packages default to API v2 for canonical production and development, retaining explicit API v1 compatibility for origins that support it. Source validation is separate from actual registry availability. See [release readiness](RELEASE_READINESS.md), [Rust/Java registry preparation](RUST_JAVA_REGISTRY_READINESS.md), and [PHP/Ruby/C++ registry preparation](SECONDARY_REGISTRY_RELEASE.md) for exact owner authorization and registry verification. No package is advertised as published until its actual registry release is confirmed.

## Send and receive events

- Use a project delivery API key on your backend to submit events. Reuse the same API origin, version, idempotency key and event data after an uncertain submission. There is no automatic fallback or resubmission. API v1 payloads are capped at 64 KiB and v2 at 256 KiB; v2 alone negotiates held receipts. A v2 acceptance must contain a UUID event ID and a recognized state; malformed receipts are not treated as success. An accepted event ID is not confirmation of delivery.
- Use the destination signing secret on your receiver. Verify the original request bytes before decoding JSON. Deduplicate deliveries using an event ID authenticated by the signed body.
- For browser applications, call your own backend instead of putting a Hookstride API key in browser code.

[Developer quickstart](https://hookstride.com/docs#quickstart) · [API reference](https://hookstride.com/docs/reference) · [Receiving guide](https://hookstride.com/docs#receive-webhooks)

## License

SDK source in this repository is licensed under the [MIT License](LICENSE).
