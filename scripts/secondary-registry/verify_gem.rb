# frozen_string_literal: true
require "rubygems/package"
require "digest"

path, source = ARGV
raise "Expected artifact and exact source path" unless path && source
package = Gem::Package.new(path)
package.verify
spec = package.spec
files = %w[LICENSE README.md lib/hookstride.rb lib/hookstride/client.rb lib/hookstride/verifier.rb]
raise "Unexpected gem metadata" unless spec.name == "hookstride" && spec.version.to_s == "0.2.0" &&
  spec.platform == Gem::Platform::RUBY && spec.licenses == ["MIT"] &&
  spec.required_ruby_version.to_s == ">= 3.2" && spec.dependencies.empty? &&
  spec.require_paths == ["lib"] && spec.metadata["allowed_push_host"] == "https://rubygems.org" &&
  spec.metadata["source_code_uri"] == "https://github.com/quarj0/hookstride-sdks" &&
  spec.metadata["rubygems_mfa_required"] == "true" && spec.files.sort == files.sort &&
  package.contents.sort == files.sort
# Compare every unpacked byte of the exact local artifact to tracked source.
require "tmpdir"
Dir.mktmpdir do |tmp|
  package.extract_files(tmp)
  files.each do |name|
    a = File.join(tmp, name)
    b = File.join(source, name)
    raise "Artifact mismatch: #{name}" unless File.file?(a) && !File.symlink?(a) && File.binread(a) == File.binread(b)
  end
end
puts "Verified hookstride-0.2.0.gem #{Digest::SHA256.file(path).hexdigest}"
