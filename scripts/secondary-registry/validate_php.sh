#!/usr/bin/env bash
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
commit="$(git rev-parse HEAD)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export COMPOSER_DISABLE_NETWORK=1 COMPOSER_HOME="$tmp/composer-home" COMPOSER_ROOT_VERSION=0.2.0
composer validate --strict
# Archive only the exact tracked tree, never the runner's working directory or untracked artifacts.
git archive --format=tar "$commit" | tar -x -C "$tmp" --one-top-level=source
(cd "$tmp/source" && composer archive --format=zip --file=hookstride-php --dir="$tmp" --no-plugins --no-scripts)
git archive --format=zip --prefix=hookstride-sdks/ --output="$tmp/git-dist.zip" "$commit"
python3 scripts/secondary-registry/verify_php_archives.py "$commit" "$tmp/hookstride-php.zip" "$tmp/git-dist.zip" "$tmp/consumers"
for kind in slim git-dist; do
  (
    cd "$tmp/consumers/$kind"
    composer install --prefer-dist --no-interaction --no-plugins --no-scripts
    php -r 'require "vendor/autoload.php"; foreach (["Hookstride\\Client","Hookstride\\Verifier","Hookstride\\HookstrideException"] as $type) { if (!class_exists($type)) exit(1); }'
    # Run the existing contract against installed package rather than source checkout.
    mkdir tests
    cp "$root/sdk/php/tests/contract.php" tests/contract.php
    php tests/contract.php
  )
done
