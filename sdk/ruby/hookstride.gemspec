# frozen_string_literal: true

Gem::Specification.new do |spec|
  spec.name = "hookstride"
  spec.version = "0.1.0.pre.1"
  spec.summary = "Send events and verify signed deliveries with Hookstride"
  spec.description = "Server-side Ruby client and webhook signature verifier for Hookstride."
  spec.authors = ["Hookstride"]
  spec.homepage = "https://hookstride.com"
  spec.license = "MIT"
  spec.required_ruby_version = ">= 3.2"
  spec.files = %w[LICENSE README.md lib/hookstride.rb lib/hookstride/client.rb lib/hookstride/verifier.rb]
  spec.require_paths = ["lib"]
  spec.metadata["allowed_push_host"] = "https://unpublished.invalid"
end
