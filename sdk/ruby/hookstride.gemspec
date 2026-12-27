# frozen_string_literal: true

Gem::Specification.new do |spec|
  spec.name = "hookstride"
  spec.version = "0.2.0"
  spec.summary = "Send events and verify signed deliveries with Hookstride"
  spec.description = "Server-side Ruby client and webhook signature verifier for Hookstride."
  spec.authors = ["Hookstride"]
  spec.homepage = "https://hookstride.com"
  spec.license = "MIT"
  spec.required_ruby_version = ">= 3.2"
  spec.files = %w[LICENSE README.md lib/hookstride.rb lib/hookstride/client.rb lib/hookstride/verifier.rb]
  spec.require_paths = ["lib"]
  spec.metadata["source_code_uri"] = "https://github.com/quarj0/hookstride-sdks"
  spec.metadata["bug_tracker_uri"] = "https://github.com/quarj0/hookstride-sdks/issues"
  spec.metadata["rubygems_mfa_required"] = "true"
  spec.metadata["allowed_push_host"] = "https://rubygems.org"
end
