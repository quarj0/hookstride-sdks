# SDK distribution candidate

This is a **non-publishing** release candidate for API v1 and v2 with production-compatible defaults. The JavaScript package includes TypeScript declarations; do not maintain duplicate JS and TS SDKs. Existing permanent Go tags are unchanged. The CLI is a separate distribution. Production defaults to v1; the canonical development origin defaults to v2. Custom origins default to v1 unless the caller explicitly selects a version.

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

The public registry read-only check on 2026-12-26 returned v0.1.0 only on the Go module proxy and HTTP 404 at the official Python, npm, PHP, Maven, Rust and Ruby endpoints for the proposed names above. Names remain proposed until actual registry ownership is verified. A missing public package does not reserve a name or establish publishing rights. The existing source-local packaging metadata prevents accidental npm, Rust, Maven and Ruby publication; do not relax those controls until review and release approval.

## Required gates

1. Review the combined dual-version candidate against main; do not merge the earlier v2-only drafts separately into production-facing main. Publish no package or tag until the actual release artifact and namespace are independently approved. Do not overwrite, delete or republish old tags.
2. Verify actual production v1 health and authorized disposable-receiver acceptance plus development v2 behavior; production v2 availability is not assumed for this dual-version release. Verify 201/200 idempotency, v1 rejection of negotiated holds, v2 canonical UUID and known-state receipt validation, v2 202 held receipt and deadline, non-acceptance on 429, signature authentication, and safe retry behavior. No real customer data or secrets in logs. Any v2-only release must wait for actual production v2 commissioning.
3. Confirm registry names/namespace ownership and repository authorization. Configure narrowly scoped trusted publishers or interactive release with 2FA; PyPI pending trusted publisher, npm stage/review with provenance if available. Packagist needs an authorized account; Maven Central namespace requires verification and signed archives; crates.io and RubyGems require authorized maintainers. Never commit tokens or grant broad registry access.
4. On GitHub-hosted runners, validate all eight languages from the exact release SHA, including certificate-verified real HTTPS, no redirect/fallback/duplicate POST, and exact-version independent package consumers. Build wheel/source, npm tarball, Go module, Composer package, Maven JAR/sources/javadoc, Rust crate, gem, and CMake install consumer. Inspect package contents for licenses, proper import names and no credentials/test-only artifacts. Use immutable version tags and artifact checksums.
5. After explicit owner authorization, prioritize Python and Node (one JS + TS package) and Go, then PHP/Java/Rust/Ruby and C++ when individual registry/consumer gates pass. No automated publishing workflow exists in the candidate; keep package-specific safety flags and RC metadata until an exact reviewed stable release and registry authority are verified. Install the exact published versions from public registries in clean environments, validate the package integrity and public import examples, then update the public docs and announce only verified releases. No automatic promotion of a draft or prerelease.

All SDKs are server-side. Use project-scoped delivery keys to submit events and receiver-specific signing secrets to authenticate original bytes. An accepted receipt (including a held receipt) is not delivery confirmation. Never expose either credential in a browser bundle or mobile app.
