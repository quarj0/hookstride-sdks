# SDK distribution candidate

This is a **non-publishing** release candidate for the canonical v2 event API. The JavaScript package includes TypeScript declarations; do not maintain duplicate JS and TS SDKs. Existing permanent Go tags are unchanged. The CLI is a separate distribution.

| SDK | Planned public package or source | Installation after release |
| --- | --- | --- |
| Python | PyPI: hookstride | `pip install hookstride` |
| JS/TS (server-side Node.js) | npm: hookstride | `npm install hookstride` |
| Go | module at sdk/go | `go get github.com/quarj0/hookstride-sdks/sdk/go@v0.2.0` |
| PHP | Packagist: hookstride/php | `composer require hookstride/php` |
| Java | Maven Central: com.hookstride:hookstride-java | Maven/Gradle dependency at 0.2.0 |
| Rust | crates.io: hookstride | `cargo add hookstride` |
| Ruby | RubyGems: hookstride | `gem install hookstride` |
| C++ | CMake install and tagged GitHub source | CMake package / find_package(hookstride CONFIG REQUIRED) |

Names are proposed until registry ownership is verified. A missing public package does not reserve a name. The existing source-local packaging metadata prevents accidental npm, Rust, Maven and Ruby publication; do not relax those controls until review and release approval.

## Required gates

1. Merge approved transport migration, negotiated credit receipts and packaging changes **after** review. Do not overwrite, delete or republish old tags.
2. Confirm the canonical API v2 production health and actual event acceptance with disposable credentials and a controlled receiver. Verify 201/200 idempotency, negotiated 202 held receipt, non-acceptance on 429, signature authentication, and safe retry behavior. No real customer data or secrets in logs.
3. Confirm registry names/namespace ownership and repository authorization. Configure narrowly scoped trusted publishers or interactive release with 2FA; PyPI pending trusted publisher, npm stage/review with provenance if available. Packagist needs an authorized account; Maven Central namespace requires verification and signed archives; crates.io and RubyGems require authorized maintainers. Never commit tokens or grant broad registry access.
4. On GitHub-hosted runners, validate all eight languages from the exact release SHA. Build wheel/source, npm tarball, Go module, Composer package, Maven JAR/sources/javadoc, Rust crate, gem, and CMake install consumer. Inspect package contents for licenses, proper import names and no credentials/test-only artifacts. Use immutable version tags and artifact checksums.
5. Publish Python and Node together, then Go/PHP/Java/Rust/Ruby and C++ when their individual gates pass. Install the exact published versions from public registries in clean environments, validate the package integrity and public import examples, then update the public docs and announce only verified releases. No automatic promotion of a draft or prerelease.

All SDKs are server-side. Use project-scoped delivery keys to submit events and receiver-specific signing secrets to authenticate original bytes. An accepted receipt (including a held receipt) is not delivery confirmation. Never expose either credential in a browser bundle or mobile app.
