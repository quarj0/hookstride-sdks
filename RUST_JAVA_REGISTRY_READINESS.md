# Rust and Java registry release preparation

Stable source metadata is 0.2.0. Neither registry upload occurs in Actions.
All publication, tag creation, DNS/keyserver/account changes and native
approval remain with the owner. The owner may approve an individual registry
release before the aggregate 2027-01-01 release only when that registry's exact
artifact, account authority and live acceptance gates are met.

## Build and verify first (no publication)

The hosted **Rust and Java registry artifacts (no publication)** workflow builds
an actual crates.io-form crate, Maven JAR, source JAR and generated Javadoc JAR.
It exercises the SDK consumers and certificate-verified isolated TLS and checks
package identity, source bytes, package inventory, direct artifact checksums and
exact source commit. Download only the exact reviewed **main** run's artifacts
and cross-check its independently displayed SHA-256 manifest digest. The native
all-language validation and disposable production/dev default-v2 acceptance
requirement in [RELEASE_READINESS.md](RELEASE_READINESS.md) still applies; do not
substitute build or HTTP health checks for owner-approved actual acceptance.
The POM keeps Maven deploy disabled; the workflow has no registry credentials
or upload steps. The Rust registry allow-list is crates.io only, not an upload
trigger.

## Rust — crates.io `hookstride`

A public name lookup is not ownership. Confirm the signed-in owner's account,
verified email, exact unclaimed name or existing authority at
[crates.io](https://crates.io/). If there is a collision, stop and resolve it
with the owner; do not silently rename.

[Official Cargo publishing guidance](https://doc.rust-lang.org/cargo/reference/publishing.html)
and [crates.io trusted publishing](https://crates.io/docs/trusted-publishing)
require an API token for the first crates.io release; trusted publishing is
available after the crate exists. No secret in chat, source or workflow.
Owner-only after the exact individual artifact and release are approved:
use the same reviewed main checkout, locked dependencies and Rust/Cargo 1.101.0 as
the hosted validation, `cargo package --locked` or
`cargo publish --locked --dry-run` with no credentials. Verify crate bytes against
the reviewed artifact; an unexpected difference is a blocker, not an invitation
to publish a different package.

Authenticate in the local Cargo credential store with the minimum registry
scope supported for a new crate, make exactly one explicit owner
`cargo publish --locked` decision from `sdk/rust`. If the outcome is uncertain,
read the official registry before any further attempt; do not retry blindly.
After confirmed publication, revoke the temporary bootstrap token and configure
a separately approved exact-repository trusted publisher with protected
environment for future releases. No automatic tag-triggered publication.
Verify the published crate checksum and a clean independent Rust consumer
using `cargo add hookstride@0.2.0` and the official registry; only then advertise
the unversioned normal installation preference `cargo add hookstride`.

## Java — Maven Central `com.hookstride:hookstride-java:0.2.0`

The owner must verify the exact reverse-DNS namespace `com.hookstride` in the
[Central Portal](https://central.sonatype.com/), following
[namespace registration](https://central.sonatype.org/register/namespace/).
This may require the owner's explicit DNS verification record; never change DNS
without separate exact authorization. Confirm public coordinates are unclaimed
or owned and current, and use the owner's existing approved GPG primary signing key.
Publish its public verification key as required by Central only with owner
authorization; never expose the key's private material or passphrase. Central
requires the actual primary key to sign. Choose its full fingerprint and a
currently valid signing-capable primary key; there is no need to delete any
existing subkey. See [Central PGP requirements](https://central.sonatype.org/publish/requirements/gpg/).

The workflow produces the four genuine Maven deploy artifacts without a Maven
deploy. The [Central requirements](https://central.sonatype.org/publish/requirements/)
include sources, Javadoc, valid checksums and OpenPGP signatures. After
reviewing the exact hosted manifest/run and approved release, the owner creates
a signed bundle entirely locally, without network upload:

```sh
python scripts/prepare_maven_central_bundle.py /path/to/downloaded/java-registry-validation \
  --source-sha <reviewed-exact-main-sha> \
  --manifest-sha <independently-reviewed-hosted-manifest-sha256> \
  --signing-fingerprint <approved-full-GPG-fingerprint> \
  --output hookstride-java-0.2.0-central.zip
```

The helper verifies the manifest, source identity and exact four input bytes,
uses owner GPG pinentry, requires the exact actual primary signer fingerprint, creates the required
Maven directory layout and MD5/SHA1/SHA256/SHA512 checksums, and refuses an existing
output. It never uploads anything. Verify the displayed signed-bundle hash;
after the exact individual release approval use the Central Portal's
[manual bundle upload](https://central.sonatype.org/publish/publish-portal-upload/)
and user-managed publication, not auto-publish. Inspect namespace, version,
all artifacts and validation results before the separate publish confirmation.
An uncertain/partial result must be reconciled before any resubmission.
Verify the actual official Central artifact digests and resolve its binary,
source and Javadoc into a clean external consumer before advertising the
dependency; Java and Gradle both use the same Maven Central artifact:

```xml
<dependency>
  <groupId>com.hookstride</groupId>
  <artifactId>hookstride-java</artifactId>
  <version>0.2.0</version>
</dependency>
```

In Gradle: `implementation("com.hookstride:hookstride-java:0.2.0")`.
