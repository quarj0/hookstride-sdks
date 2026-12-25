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

The tagged v0.1.0 targets the legacy API; the upcoming v2 candidate is not a registry release. See [release readiness](RELEASE_READINESS.md) for proposed package names and publication gates.

## Send and receive events

- Use a project delivery API key on your backend to submit events. Reuse the same idempotency key and event data after an uncertain submission. An accepted event ID is not confirmation of delivery.
- Use the destination signing secret on your receiver. Verify the original request bytes before decoding JSON. Deduplicate deliveries using an event ID authenticated by the signed body.
- For browser applications, call your own backend instead of putting a Hookstride API key in browser code.

[Developer quickstart](https://hookstride.com/docs#quickstart) · [API reference](https://hookstride.com/docs/reference) · [Receiving guide](https://hookstride.com/docs#receive-webhooks)

## License

SDK source in this repository is licensed under the [MIT License](LICENSE).
