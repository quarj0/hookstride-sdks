# PHP, Ruby and C++ registry readiness (review-only)

The SDK repository remains one public, multi-language source repository. This
change prepares 0.2.0 distribution without reserving names, creating public tags,
submitting packages, configuring account ownership or releasing anything. Public
registry read-only checks on 2026-12-27 returned HTTP 404 for
`hookstride/php` on Packagist, the `hookstride` RubyGems name, and the
`hookstride` vcpkg port. Absence is not an ownership claim.

Before any publication, finish exact main review and the existing SDK
release procedure in RELEASE_READINESS.md: all languages and secondary registry
validation, approved production/development **default** v2 disposable receiver
witness, immutable stable GitHub release and explicit owner approval. Do not
create or move other registry version tags early. The separately authorized
RubyGems-only first 0.2.0 release may complete before January 1 UTC through
the dedicated immutable `ruby-v0.2.0` release; it is not the aggregate SDK release. Do not announce packages until independently
installed from the actual public registry.

## PHP — Packagist

- Root `composer.json` is required by [Packagist](https://packagist.org/about).
  It describes `hookstride/php`, PHP >=8.2 + ext-curl, and autoloads
  `sdk/php/src` only. The nested Composer metadata remains for source development.
  No embedded version or install hooks; version comes from an authorized,
  immutable root semver tag.
- The independent validation builds a strict PHP-only 7-file Composer archive
  from a clean tracked source tree and compares every byte. It separately
  simulates the GitHub source distribution, compares the entire tracked archive
  against exact Git source, verifies no generated/credential file paths, and
  installs both distributions into independent Composer consumers with no
  network, plugins or scripts. Actual Packagist GitHub dist normally contains the
  full **public** monorepo, not the PHP-only archive; Composer `archive.exclude`
  does not filter GitHub's generated archive. Do not change repository-wide
  export-ignore rules, since other SDK distributions need these files.
- If owner requires PHP-only Packagist-hosted GitHub distributions, use a
  separately authorized PHP-only public subtree mirror with its own immutable
  tags; do not create a new repository or change the current package name without
  approval. Both routes still require Packagist account vendor ownership.

**Owner release steps, after approval:** verify the available name/vendor in
Packagist using the owner account, then create a root `v0.2.0` tag pointing
**exactly** to the approved `sdk-v0.2.0` commit (Composer semver does not use the
`sdk-` prefix). Publish neither tag until the full release gate passes.
Submit the public repository URL
`https://github.com/quarj0/hookstride-sdks` at Packagist's
[Submit](https://packagist.org/packages/submit) page. Do not assume submission or
ownership based on HTTP404. Verify the registry version and source reference,
then install `composer require hookstride/php:0.2.0` in a clean app using
the official Packagist registry. Future automatic update hooks require separate
authorized account configuration.

## Ruby — RubyGems

- Stable `hookstride-0.2.0.gem` uses exact allowlisted source files, MIT license,
  Ruby >=3.2, no runtime dependencies, canonical RubyGems push host and source
  metadata. Validation builds from two pristine copies with reviewed commit
  SOURCE_DATE_EPOCH, requires identical bytes, exact inventory and source-byte
  match, installs the gem and exercises the public contract.
- The owner-only workflow `.github/workflows/sdk-ruby-release.yml` has no push,
  tag or pull-request trigger, no long-lived registry token and defaults to
  no upload. A true publish request requires fresh owner dispatch, exact main +
  immutable stable release with existing production/dev witness bound to its native owner-tested wheel artifact (no public PyPI dependency), a dedicated immutable `ruby-v0.2.0` release expressly designated RubyGems-only, exact successful
  secondary validation, separately approved gem SHA bound to the uniquely identified native validation artifact and its exact SHA256SUMS, configured environment and
  native approval, a still-unclaimed first gem, and a configured pending
  publisher ID. No automatic retry of a push.

**Owner setup, separately authorized:**

1. Create/account-access RubyGems with MFA and verify the proposed gem name.
2. On your [Pending Trusted Publishers](https://rubygems.org/profile/oidc/pending_trusted_publishers)
   page, configure `hookstride`, repository owner `quarj0`, repository
   `hookstride-sdks`, workflow filename `sdk-ruby-release.yml`, environment
   `sdk-rubygems`. See [new-gem trusted publishing](https://guides.rubygems.org/trusted-publishing/pushing-a-new-gem/).
   Record the numeric account owner ID shown by RubyGems, not a secret key.
3. Create the GitHub environment `sdk-rubygems` with required reviewer approval
   and main-only deployment branch policy. Set environment variable
   `RUBYGEMS_OWNER_ID` to that account ID. Do not store API keys.
4. After exact main review and live default-v2 acceptance, create the approved
   immutable stable GitHub release with the dedicated tag `ruby-v0.2.0` at
   the exact owner-tested main commit. Include all existing v2/evidence lines
   and the exact line `Hookstride-Release-Registry: rubygems` in its body;
   attach only the sanitized immutable acceptance receipt. Title and notes
   must identify RubyGems only. Never create the aggregate `sdk-v0.2.0`,
   Go module or Composer tag through this procedure. Copy the SHA256 from the successful
   exact-main secondary validation artifact. Explicitly dispatch the owner
   release workflow on main with the release tag, validation run ID, exact gem
   SHA256 and publish=true, then authorize the native protected environment.
   The workflow rebuilds and checks the digest before upload. It uses pinned
   official RubyGems configure credentials action v2.2.0 (first-gem owner support).
5. Verify the public exact-version download hash and install before announcing
   `gem install hookstride -v 0.2.0`. If upload status is uncertain, inspect the
   registry; do not send the upload again automatically.

## C++ — vcpkg curated registry

The CMake SDK already exposes the `hookstride::hookstride` installed target.
vcpkg is a suitable public package registry for this CMake library, with real
curl (TLS), OpenSSL, nlohmann-json and C++20 dependencies. The validation
renders a concrete vcpkg overlay from a fixed commit-specific GitHub tarball,
checks the complete source archive bytes against Git and SHA512, pins the
vcpkg recipe upstream revision, builds the overlay and an independent exact
0.2.0 CMake consumer. No external registry submission takes place.

**Owner release steps:** after the stable exact SDK release and source gate,
download `https://github.com/quarj0/hookstride-sdks/archive/<approved-commit>.tar.gz`
and run:

```sh
python3 scripts/secondary-registry/render_vcpkg_port.py <approved-commit> \
  sdk-source.tar.gz path/to/overlay-ports/hookstride
```

The generator refuses changed/incorrect source and binds the full immutable
commit and SHA512. Install through a reviewed vcpkg baseline with
`vcpkg install hookstride --overlay-ports=path/to/overlay-ports`, confirm
`find_package(hookstride 0.2.0 EXACT CONFIG REQUIRED)` in a clean consumer,
then obtain owner permission for the
[official port submission process](https://learn.microsoft.com/en-us/vcpkg/get_started/get-started-packaging).
The official curated registry requires an external contribution review, version
database update and any applicable owner/contributor license agreement. Do not
sign agreements, create forks or submit on the owner's behalf without approval.
Registry acceptance is not guaranteed for January 1; the existing tagged source
and CMake install are the honest alternative until approved and available.
