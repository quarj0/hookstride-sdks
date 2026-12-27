#!/usr/bin/env bash
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
out="${1:?artifact directory required}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
test ! -e "$out/hookstride-0.2.0.gem"
export SOURCE_DATE_EPOCH="$(git -C "$root" show -s --format=%ct HEAD)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
for build in first second; do
  mkdir "$tmp/$build"
  git -C "$root" archive HEAD sdk/ruby | tar -x -C "$tmp/$build"
  (cd "$tmp/$build/sdk/ruby" && gem build --strict hookstride.gemspec --output "$tmp/$build/hookstride.gem")
  ruby "$root/scripts/secondary-registry/verify_gem.rb" "$tmp/$build/hookstride.gem" "$tmp/$build/sdk/ruby"
done
cmp "$tmp/first/hookstride.gem" "$tmp/second/hookstride.gem"
cp "$tmp/first/hookstride.gem" "$out/hookstride-0.2.0.gem"
gem install --local --no-document --install-dir "$tmp/gems" "$out/hookstride-0.2.0.gem"
GEM_PATH="$tmp/gems:$(gem env gempath)" ruby "$root/sdk/ruby/test/contract.rb"
(cd "$out" && sha256sum hookstride-0.2.0.gem > SHA256SUMS)
