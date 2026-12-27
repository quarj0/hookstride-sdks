# SDK distribution candidate

All eight SDK sources default to API v2 for canonical production and development, with explicit API v1 compatibility retained for supported origins. JavaScript includes TypeScript declarations; the CLI is separate. Production v2 commissioning does not populate package registries. Stable source metadata and registry-form artifacts are preparation for the owner-approved 2027-01-01 release, not evidence of publication. The owner also authorized individually ready registries to be released earlier, after their exact artifact, live witness, namespace and native approval gates. Before January 1, the priority workflow recognizes only dedicated immutable `python-v0.2.0`, `npm-v0.2.0`, or `go-v0.2.0` single-registry release tags, and the Ruby-only workflow recognizes `ruby-v0.2.0`. Aggregate `sdk-v0.2.0` remains reserved for January 1 UTC or later; no package is claimed or announced before verified public availability. Other registry first releases require their separate approved gates. Existing Go v0.1.0 stays immutable; earlier default-v1 artifacts are not release evidence.

| SDK | Planned public package or source | Installation after release |
| --- | --- | --- |
| Python | PyPI: hookstride | `pip install hookstride` |
| JS/TS (server-side Node.js) | npm: hookstride | `npm install hookstride` |
| Go | module at sdk/go | `go get github.com/quarj0/hookstride-sdks/sdk/go@v0.2.0` |
| PHP | Packagist: hookstride/php | `composer require hookstride/php` |
| Java | Maven Central: com.hookstride:hookstride-java | Maven/Gradle dependency at 0.2.0 |
| Rust | crates.io: hookstride | `cargo add hookstride` |
| Ruby | RubyGems: hookstride | `gem install hookstride` |
| C++ | CMake install and tagged GitHub source; vcpkg port separately reviewed | CMake package / find_package(hookstride CONFIG REQUIRED); vcpkg after upstream acceptance |

Public registry checks on Dec 26–27, 2026 found only Go v0.1.0 on the module proxy and HTTP 404 at official Python, npm, PHP, Maven, Rust and Ruby endpoints for the proposed names. A missing public package does not reserve a name or establish publishing rights. Each registry release requires independent ownership, artifacts and approval, without depending on another registry publishing first.

- Python, npm/TypeScript and Go: owner release procedure below.
- [Rust and Java registry preparation](RUST_JAVA_REGISTRY_READINESS.md): locked crate, binary/source/Javadoc JARs and offline owner signing.
- [PHP, Ruby and C++ registry preparation](SECONDARY_REGISTRY_RELEASE.md): verified package-consumer archives, protected RubyGems publishing and CMake/vcpkg port.
- Recheck exact registry availability at release time; advertise an ordinary install command only after verifying the actual published package.

## Required gates

1. Review the combined dual-version candidate against main; do not merge the earlier v2-only drafts separately into production-facing main. Publish no package or tag until the actual release artifact and namespace are independently approved. Do not overwrite, delete or republish old tags.
2. Verify actual production v2 commissioning, health and authorized disposable-receiver acceptance using the unconfigured canonical production default, plus the canonical development v2 default. Retain explicit v1 compatibility proof in isolated fixtures even after live v1 retirement; do not invent a live v1 result. Verify 201/200 idempotency, v1 rejection of negotiated holds, v2 canonical UUID and known-state receipt validation, v2 202 held receipt and deadline, non-acceptance on 429, signature authentication, and safe retry behavior. No real customer data or secrets in logs. No production-default-v2 release may proceed before actual production v2 commissioning.
3. Confirm registry names/namespace ownership and repository authorization. Configure narrowly scoped trusted publishers or interactive release with 2FA; PyPI pending trusted publisher, npm stage/review with provenance if available. Packagist needs an authorized account; Maven Central namespace requires verification and signed archives; crates.io and RubyGems require authorized maintainers. Never commit tokens or grant broad registry access.
4. On GitHub-hosted runners, validate all eight languages from the exact release SHA, including certificate-verified real HTTPS, no redirect/fallback/duplicate POST, and exact-version independent package consumers. Build wheel/source, npm tarball, Go module, Composer package, Maven JAR/sources/javadoc, Rust crate, gem, and CMake install consumer. Inspect package contents for licenses, proper import names and no credentials/test-only artifacts. Use immutable version tags and artifact checksums.
5. After explicit owner authorization, prioritize Python and Node (one JS + TS package) and Go, then PHP/Java/Rust/Ruby and C++ when individual registry/consumer gates pass. The owner-only priority and Ruby workflows default to validation only; other first-publication operations follow their reviewed owner runbooks. Stable metadata alone is not registry availability. Install the exact published versions from public registries in clean environments, validate the package integrity and public import examples, then update the public docs and announce only verified releases. No automatic promotion of a draft or prerelease.

All SDKs are server-side. Use project-scoped delivery keys to submit events and receiver-specific signing secrets to authenticate original bytes. An accepted receipt (including a held receipt) is not delivery confirmation. Never expose either credential in a browser bundle or mobile app.

## Priority stable release procedure (Python, JS/TS, Go)

Python and the shared Node.js/TypeScript package have stable 0.2.0 source metadata; Go uses the exact reviewed module and a module-specific tag. **No package name is claimed or published by source preparation.** The priority workflow remains independent of separately prepared Rust/Java/PHP/Ruby/C++ registry gates; each registry requires actual authorization and verification.

The owner-only `.github/workflows/sdk-release.yml` workflow runs on GitHub-hosted
runners. Before January 1, 2027 UTC, the aggregate release is fenced; only one individually approved registry-specific tag can authorize its own operation. Empty validation-only and public read-only checks remain available. Dispatch without a release tag or package flags to validate and build
the wheel, source distribution and npm tarball. It returns a public artifact
bundle with an exact source identity and SHA-256 manifest; it does not upload
to a registry or create tags. All release jobs verify the same manifest and
archive contents after download. CI independently checks the package and real
TLS contracts for the candidate. Staging/publishing is a separate owner
decision; do not alter an already published artifact or tag.

### 1. Review and validate, no publication

After exact code and metadata review, required checks, and authorized merge to
SDK repository main, run:

```sh
gh workflow run sdk-release.yml --repo quarj0/hookstride-sdks --ref main
```

Inspect the successful run, actor, exact main SHA, downloadable package bundle,
manifest and package contents. Before any registry write, obtain the owner's
explicit approval of the release and verify production v2 and development v2
**default** event acceptance with authorized disposable credentials and receiver.
The earlier default-v1 candidate/wheel and live v1 or explicit-v2-only witness
cannot establish the new production default. A fresh owner validation build
and receipt at the newly reviewed SHA are mandatory.

For the release-specific run, the owner creates a **published immutable stable GitHub
release** (enable native immutable releases first) targeting the exact reviewed SDK main SHA. Use `python-v0.2.0`, `npm-v0.2.0`, or `go-v0.2.0` for a separate registry release (with unique registry marker below); `sdk-v0.2.0` is aggregate-only from January 1 UTC
(not a prerelease, draft, moving branch or another repository). The workflow
will require the tag's peeled commit to equal exact main dispatch commit and
check the release author and verify current remote main/tag immediately before
registry writes. Before publishing that immutable release, review the exact
successful **main** SDK validation run (all 12 jobs), code reviews and a
sanitized live test receipt from authorized production v2 and dev v2 disposable
default acceptance. The helper must pin the newly reviewed exact wheel and main
SHA, with no production version override for default proof. Attach the reviewed, secret-free `live-acceptance-evidence.json`
(up to 64 KiB; no customer identifiers, credentials or payloads) to that release
while still draft, then publish it immutably. The release body must contain
exactly one owner-approved line of each type:

```text
Hookstride-Production-API-Version: v2
Hookstride-SDK-Default-API-Version: v2
Hookstride-Release-Evidence: <exact-40-hex-main-SHA> <successful-main-SDK-validation-run-ID> <SHA256-of-reviewed-live-receipt>
```

For each dedicated priority tag include exactly one additional immutable body line:
`Hookstride-Release-Registry: pypi` for `python-v0.2.0`,
`Hookstride-Release-Registry: npm` for `npm-v0.2.0`, or
`Hookstride-Release-Registry: go` for `go-v0.2.0`.
Use a registry-specific title and notes, not a general SDK release announcement.
The tagged build may validate without write flags, but any requested write or
Go verification must match that single registry. Do not create Go module or
Composer tags through Python/npm publication.

The workflow verifies the run and all named jobs via the GitHub API and binds
that exact evidence digest to the immutable release asset metadata and downloads
the bounded asset bytes to verify the hash and strict receipt identity and both
canonical v2 acceptance results. It checks that the exact rebuilt wheel hash
matches the owner-tested wheel before any registry action, and rechecks it after
native registry approval. The owner must still inspect and approve the actual
default-v2 evidence and code review before creating the release. The
release workflow separately rechecks fresh unauthenticated fixed production
and development v2 health (HTTP 200 on fixed certificate-verified canonical
HTTPS origins, exact v2 readiness body with or without legacy runtime/header
implementation identifiers; contradictory identifiers fail closed). Health
alone is never acceptance evidence. Do not invent a receipt or use a PR test-merge run. Creating an immutable evidence release tag is not a Python or npm
upload and does not publish the Go submodule tag.

### 2. Python (PyPI)

The proposed `hookstride` name was publicly absent at the audit, but a missing
project is not a reservation or proof of publishing rights. In the owner's
PyPI account, create a
[pending trusted publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
for project `hookstride`, GitHub owner `quarj0`, repository `hookstride-sdks`,
workflow filename `sdk-release.yml`, environment `sdk-pypi`. Verify the fields
and current registry name again at release time.

In GitHub, the owner must explicitly configure the `sdk-pypi` environment with
required reviewers and a deployment branch policy allowing only `main`.
The workflow reads these native rules before starting the publish job and
rechecks them before publishing and verifies the current run has an explicit recorded approval for that exact environment. Never reuse a prior run approval: registry-writing workflows require a fresh owner dispatch, not a rerun. GitHub enforces the environment approval.
Do not bypass those protections or pass registry credentials in chat, source,
or workflow secrets. PyPI itself validates the trusted publisher. After
explicit approval, the owner can dispatch:

```sh
gh workflow run sdk-release.yml --repo quarj0/hookstride-sdks --ref main \
  -f release_tag=python-v0.2.0 -f publish_python=true
```

This job is a real upload; inspect the exact build artifact/digests before
approving the protected environment. It uses OIDC only, generates provenance
attestations and does not allow token fallback. HTTP retries are disabled for
the upload client; an uncertain or partial registry result must stop and be
reconciled with the official registry before any new dispatch. Verify actual PyPI project
metadata, both artifact digests and clean installation before advertising
`pip install hookstride`.

### 3. JavaScript + TypeScript (npm)

One package, `hookstride`, contains both JS and TypeScript declarations.
A public 404 is not proof of name ownership. The first npm package creation
requires a separately approved owner-controlled action. As described in
[npm's first package publication guidance](https://docs.npmjs.com/creating-and-publishing-unscoped-public-packages/),
staging a new package can create a visible placeholder. Do not do this without
the owner's express approval.

Dispatch a tagged **validation-only** workflow with `release_tag=npm-v0.2.0`, then verify the downloaded
public artifact bundle for the exact reviewed main SHA and displayed manifest
digest. Run `python scripts/sdk_release_guard.py npm-first-check` against the
public registry again. After the owner explicitly approves first-stage
publication, use their authenticated npm CLI with native 2FA, not credentials
provided to an agent:

```sh
# In the downloaded artifact bundle, with EXPECTED_MANIFEST_SHA taken
# from the successful reviewed tagged workflow (not from the bundle itself):
printf '%s  SHA256SUMS\n' "$EXPECTED_MANIFEST_SHA" | sha256sum -c -
sha256sum -c SHA256SUMS
npm stage publish ./node/hookstride-0.2.0.tgz --access public --tag latest --fetch-retries=0 --ignore-scripts
npm stage list hookstride
```

The owner verifies the stage ID, package name, 0.2.0, digest and content, then
uses npm's native stage approval (which publishes the package); no automated
approval. After the package is established, configure its
[trusted publisher](https://docs.npmjs.com/trusted-publishers/) for the exact
workflow and `sdk-npm` environment with stage-only permission. Configure that
GitHub environment with required reviewers and branch policy allowing only
main. The later owner-dispatched workflow supports `stage_npm=true` for an
unpublished version in an established repository-owned namespace. It will
**not** attempt first publication or direct `npm publish` and requires OIDC,
a separate native stage approval and artifact verification. Verify the actual
registry release and install/import before advertising `npm install hookstride`.

### 4. Go module

Do not create the Go version tag before separate owner authorization.
Go publication occurs when the module-specific tag is pushed to the public
repository, independent of the evidence GitHub release. After a successful exact owner review and immutable `go-v0.2.0` evidence release with its unique marker, at the exact reviewed
SDK main SHA, the owner creates and pushes `sdk/go/v0.2.0`, leaving existing
`sdk/go/v0.1.0` immutable. The owner can dispatch the read-only verification:

```sh
gh workflow run sdk-release.yml --repo quarj0/hookstride-sdks --ref main \
  -f release_tag=go-v0.2.0 -f verify_go=true
```

The check requires the exact Go tag on the stable reviewed SHA and compares
module-proxy/checksum-verified source files to the checked-out Go module.
There is no workflow tag write. Then verify a clean consumer can import the
specific public version before advertising `go get github.com/quarj0/hookstride-sdks/sdk/go`.
