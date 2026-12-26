# Owner-local SDK acceptance evidence (review-only)

This helper is tied to the already-reviewed SDK main commit
`87c16f5c9aab39622cbb3b44f1ae0810c4ed0d21`, exact main validation run
`51978847150`, and the successful **validation-only** owner dispatch
`51979072097`. It must stay on its separate review branch until a decision on
that release: merging it would change main and require a new reviewed build.
It never creates projects, destinations, releases, tags, registry packages or
billing changes. It does not itself authorize a live test.

**The owner must explicitly choose two existing, dedicated disposable test
projects and their own receiver destinations** (one production project,
one development v2). Do not point a test destination at a real business
workflow, third-party receiver, or customer resource. An accepted synthetic
new event can consume a credit; no paid upgrade, charge, or payment is
requested. Do not execute while the service is resetting or before the actual
production API version is independently verified. The default witness is production v2 + development v2. Omit the
production API-version option, so the exact reviewed SDK chooses the canonical
production default itself. The development client also always omits the API-version selector, proving its canonical default on the exact wheel. The sanitized v2 receipt records both selected versions; its production invocation flag distinguishes explicit compatibility tests from the required default. The development result in this schema always comes from the unconfigured canonical development selector. Both public v2 readiness endpoints
have been independently verified after the production cutover. Never send to
an unavailable legacy API, and never automatically fall back.

**Release constraint:** this exact candidate defaults to v2 on canonical
production. The immutable release gate requires
`production_default_invocation: true` and `production_witness_matches_sdk_default: true`,
verified 201 then same-key/data 200 acceptance for both environments, and the
exact reviewed wheel digest. An explicit compatibility test is not sufficient.
Do not reuse the prior v1-default wheel, receipt or journal.

Download the artifact named `sdk-release-51979072097-1` from the successful
owner dispatch on GitHub Actions. The expected package SHA-256 manifest is
`e7d8f6900a851db7b12abc06f2970cfb82ae00ba3e99c5d9c32073f8f6ff9183`.
Verify it in the artifact directory using `sha256sum -c SHA256SUMS`. The
Python wheel's SHA-256 is pinned in the helper; it imports a process-private
read-only copy of the exact verified bytes without installing another version. Use a fresh Python 3.11+ process and
local terminal. Avoid loading third-party site packages or environment
customizations. The live action refuses ambient `SSL_CERT_FILE`,
`SSL_CERT_DIR`, `SSLKEYLOGFILE` or HTTP(S)/ALL proxy overrides; use system TLS
trust and a direct connection in a fresh local terminal.
The private journal is durably created on a POSIX filesystem before any POST.

```sh
python -I scripts/owner-evidence/live_sdk_receipt.py \
  --wheel /path/to/artifact/python/hookstride-0.2.0-py3-none-any.whl run \
  --production-destination YOUR_OWN_PRODUCTION_TEST_DESTINATION_UUID \
  --development-destination YOUR_OWN_DEVELOPMENT_TEST_DESTINATION_UUID \
  --journal ./private-sdk-acceptance-journal.jsonl \
  --receipt ./live-acceptance-evidence.json \
  --confirm-owned-test-receivers
```

It securely prompts for separate project delivery API keys locally, or reads
`HOOKSTRIDE_PRODUCTION_API_KEY` and `HOOKSTRIDE_DEVELOPMENT_API_KEY` if already
set in the local environment. Never paste keys into chat or the command line.
It sends a single synthetic new event to each explicitly selected project
receiver using canonical HTTPS and its correct version. Only after an actual
verified TLS HTTP 201, it deliberately sends the same key, payload and
endpoint once more to prove HTTP 200 duplicate with the same event ID.
It records actual HTTP response statuses from the reviewed SDK transport.
No replay, redirects, auto retries, fallback, exhausted-credit experiment or
arbitrary receiver URL. Signed receiver delivery is separate from acceptance.

The private journal is created with mode 0600 and no overwrite, with its parent
directory entry and initial record synchronized to disk before any request. It contains synthetic nonce/data, destination ID, stable key and
recorded event ID solely for owner-local reconciliation. **Never upload the
journal.** On any failure, timeout or ambiguous response, the helper stops;
do not rerun blindly or generate a replacement key. Inspect the private
journal and reconcile using the exact original environment, API version,
key, event and destination. No successful receipt is written unless both
pairs complete. A successful acceptance is not proof of end receiver delivery.

The final sanitized receipt contains exact SDK version/commit/build run/wheel
hash, public API origins, real response statuses and normalized event state,
SHA-256 event identity matching, selected production version and its relationship to the reviewed
SDK default, TLS version and UTC time. No raw
credentials, destination/project IDs, idempotency keys, payloads, HTTP
headers, or raw response. It stays below 64 KiB. Inspect and approve that
actual receipt before attaching it to the immutable SDK release. The helper
prints its SHA-256 and does not upload it.

## Optional actual receiver signature proof

If you have an actual original signed delivery from the owned disposable
receiver, save a local-only JSON capture with **only** `body_base64` (original
raw request bytes encoded without reserialization), `timestamp` (signature
timestamp header), `signature`, and `webhook_id` from the request headers.
Within the signature freshness window, use the offline verification subcommand
with the receiver-specific signing secret prompted locally:

```sh
python -I scripts/owner-evidence/live_sdk_receipt.py \
  --wheel /path/to/artifact/python/hookstride-0.2.0-py3-none-any.whl verify-receiver \
  --environment production --capture ./private-receiver-capture.json \
  --journal ./private-sdk-acceptance-journal.jsonl \
  --receipt ./live-acceptance-evidence.json \
  --output ./live-acceptance-evidence-with-signature.json
```

This uses the reviewed SDK's original HMAC and freshness verification,
matching the authenticated default delivery envelope's event ID and synthetic
payload against the private journal. It performs no network requests. Only
verified booleans/time are copied into new sanitized output. Repeat for the
other environment if you have its separate capture and signing secret. Use
the final sanitized file as `live-acceptance-evidence.json` only after owner
inspection. Never upload raw receiver captures or signing secrets.
