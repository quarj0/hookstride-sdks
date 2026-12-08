# frozen_string_literal: true

require "json"
require "openssl"

module Hookstride
  module Verifier
    module_function

    # Authenticating bytes does not authenticate other webhook headers.
    def verify_signature(body:, timestamp:, signature:, signing_secret:, tolerance_seconds: 300, now_seconds: Time.now.to_i)
      return false unless body.is_a?(String) && signing_secret.is_a?(String) && !signing_secret.empty?
      return false unless timestamp.is_a?(String) && timestamp.ascii_only? && /\A(?:0|[1-9][0-9]{0,15})\z/.match?(timestamp)
      return false unless signature.is_a?(String) && signature.ascii_only? && /\Av1=[a-fA-F0-9]{64}\z/.match?(signature)
      return false unless tolerance_seconds.is_a?(Integer) && tolerance_seconds >= 0 && now_seconds.is_a?(Integer) && now_seconds >= 0
      return false if (now_seconds - timestamp.to_i).abs > tolerance_seconds

      digest = OpenSSL::HMAC.hexdigest("SHA256", signing_secret.b, timestamp.b + ".".b + body.b)
      OpenSSL.fixed_length_secure_compare(digest, signature.byteslice(3, 64).downcase)
    end

    # Use this only for the default JSON envelope. Returns a Hash or nil.
    def verify_delivery(webhook_id:, **signature_inputs)
      return nil unless verify_signature(**signature_inputs)

      json = signature_inputs.fetch(:body).b.force_encoding(Encoding::UTF_8)
      return nil unless json.valid_encoding?

      envelope = JSON.parse(json)
      return nil unless envelope.is_a?(Hash) &&
                        envelope["id"].is_a?(String) && !envelope["id"].empty? && envelope["id"] == webhook_id &&
                        envelope["type"].is_a?(String) && !envelope["type"].empty? &&
                        envelope["created_at"].is_a?(String) && envelope.key?("data")

      envelope
    rescue JSON::ParserError
      nil
    end
  end
end
