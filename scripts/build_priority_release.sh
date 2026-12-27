#!/usr/bin/env bash
# Build only. No upload, tags, release creation or credentials.
set -euo pipefail
test "$#" -eq 1
root="$(git rev-parse --show-toplevel)"
cd "$root"
test -z "$(git status --porcelain --untracked-files=all)"
out="$(realpath -m "$1")"
test ! -e "$out"
mkdir -p "$out/python" "$out/node"
commit="$(git rev-parse HEAD)"
export SOURCE_DATE_EPOCH="$(git show -s --format=%ct HEAD)"
uv build --no-sources --build-constraints scripts/sdk-build-constraints.txt --require-hashes sdk/python --out-dir "$out/python"
# Setuptools sdists otherwise retain checkout/build timestamps and owner IDs
# even with SOURCE_DATE_EPOCH. Normalize metadata only, not member content.
python scripts/normalize_python_sdist.py "$out/python/hookstride-0.2.0.tar.gz"
# uv creates an output-directory ignore marker; never ship it as an artifact.
if [[ -f "$out/python/.gitignore" ]]; then
    test "$(cat "$out/python/.gitignore")" = "*"
    rm -- "$out/python/.gitignore"
fi
(cd sdk/node && npm pack --ignore-scripts --pack-destination "$out/node" --silent)
python - "$out/RELEASE.json" "$commit" <<'PY'
import json, pathlib, sys
pathlib.Path(sys.argv[1]).write_text(json.dumps({
    "source_commit": sys.argv[2], "version": "0.2.0", "repository": "https://github.com/quarj0/hookstride-sdks",
}, indent=2) + "\n")
PY
python scripts/verify_priority_artifacts.py record "$out" "$commit"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
uv venv "$tmp/python" --python 3.12
uv pip install --offline --no-deps --python "$tmp/python/bin/python" "$out/python/"*.whl
"$tmp/python/bin/python" -c 'from importlib.metadata import version; import hookstride; assert version("hookstride") == "0.2.0"'
"$tmp/python/bin/python" -m unittest discover -s sdk/python/tests -v
"$tmp/python/bin/python" fixtures/compat_https.py python
mkdir "$tmp/node"
(
    cd "$tmp/node"
    printf '{"private":true,"type":"module"}\n' > package.json
    npm install --offline --ignore-scripts --no-audit --no-fund --no-package-lock "$out/node/"*.tgz
    node --input-type=module -e 'import {Hookstride,verifyDelivery} from "hookstride"; if(typeof Hookstride !== "function" || typeof verifyDelivery !== "function") process.exit(1)'
    cat > consumer.ts <<'TS'
import { Hookstride, type EventRequest, type AcceptedEvent } from "hookstride";
const client = new Hookstride({ apiKey: "fixture", baseUrl: "https://api-dev.hookstride.com", apiVersion: "v2" });
const input: EventRequest = { endpoint: "fixture", eventType: "test", payload: { value: 1 }, idempotencyKey: "same" };
async function send(): Promise<AcceptedEvent> { return (await client.sendEvent(input)).event; }
void send;
TS
    npm exec --yes --package=typescript@5.9.3 -- tsc --strict --noEmit --target ES2022 --module NodeNext --moduleResolution NodeNext consumer.ts
)
python fixtures/compat_https.py node "$tmp/node/node_modules/hookstride/index.js"
