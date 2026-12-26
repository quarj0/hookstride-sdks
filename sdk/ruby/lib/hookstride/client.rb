# frozen_string_literal: true

require "date"
require "json"
require "net/http"
require "openssl"
require "timeout"
require "uri"

module Hookstride
  class Error < StandardError; end
  class TransportError < Error; end
  class ResponseError < Error; end

  class HttpError < Error
    attr_reader :status

    def initialize(status)
      @status = status
      super("Hookstride event request failed (HTTP #{status}).")
    end
  end

  class Client
    MAX_RESPONSE_BYTES = 1_048_576
    PRIVATE_FIELD = "[redacted]"

    # Use a trusted, configured origin. An injected transport receives
    # (URI, headers, body) and returns [Integer HTTP status, String body].
    def initialize(api_key:, base_url: "https://api.hookstride.com", transport: nil, api_version: nil)
      unless api_key.is_a?(String) && api_key.ascii_only? && /\A[!-~]+\z/.match?(api_key)
        raise ArgumentError, "A project delivery API key is required."
      end
      unless base_url.is_a?(String) && base_url.ascii_only? &&
             %r{\Ahttps://(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/?\z}.match?(base_url)
        raise ArgumentError, "base_url must be an HTTPS origin without credentials or a path."
      end

      @endpoint = URI.parse(base_url)
      unless @endpoint.hostname && (1..65_535).cover?(@endpoint.port)
        raise ArgumentError, "base_url must be a valid HTTPS origin."
      end
      unless api_version.nil? || %w[v1 v2].include?(api_version)
        raise ArgumentError, "api_version must be v1 or v2."
      end
      authority = base_url.delete_prefix("https://").delete_suffix("/").downcase
      @v2 = api_version.nil? ? %w[api.hookstride.com api.hookstride.com:443 api-dev.hookstride.com api-dev.hookstride.com:443].include?(authority) : api_version == "v2"
      @endpoint.path = @v2 ? "/api/v2/events/" : "/api/v1/events/"
      @api_key = api_key.dup.freeze
      @transport = transport || method(:post)
      raise ArgumentError, "transport must respond to call." unless @transport.respond_to?(:call)
    rescue URI::Error
      raise ArgumentError, "base_url must be a valid HTTPS origin.", cause: nil
    end

    def inspect
      "#<#{self.class} api_key=#{PRIVATE_FIELD}>"
    end

    # A successful response represents acceptance, not delivery.
    def send_event(endpoint:, event_type:, payload:, idempotency_key:)
      unless endpoint.is_a?(String) && !endpoint.empty? &&
             event_type.is_a?(String) && event_type.ascii_only? && /\A[ -~]{1,160}\z/.match?(event_type)
        raise ArgumentError, "A destination ID and a valid event type are required."
      end
      unless idempotency_key.is_a?(String) && idempotency_key.ascii_only? &&
             /\A[!-~]{1,255}\z/.match?(idempotency_key)
        raise ArgumentError, "Idempotency key must be 1–255 printable ASCII characters without spaces."
      end

      body = encode_event(endpoint, event_type, payload)
      headers = {
        "Authorization" => "Bearer #{@api_key}",
        "Content-Type" => "application/json",
        "Idempotency-Key" => idempotency_key
      }
      headers["X-Hookstride-Accept-Held-Events"] = "1" if @v2
      status, response = @transport.call(@endpoint.dup, headers, body)
      raise ResponseError, "Hookstride returned an invalid HTTP status." unless status.is_a?(Integer)
      raise HttpError, status unless (@v2 ? [200, 201, 202] : [200, 201]).include?(status)

      unless response.is_a?(String) && response.bytesize <= MAX_RESPONSE_BYTES
        raise ResponseError, "Hookstride event response is missing or too large."
      end

      json = response.b.force_encoding(Encoding::UTF_8)
      raise ResponseError, "Hookstride returned an invalid event response." unless json.valid_encoding?

      event = JSON.parse(json)
      unless event.is_a?(Hash) && %w[id status].all? { |key| event[key].is_a?(String) && !event[key].empty? }
        raise ResponseError, "Hookstride returned an invalid event response."
      end

      if @v2 && (!/\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\z/.match?(event["id"]) ||
                 !%w[pending delivering delivered failed held_for_credits expired_for_credits].include?(event["status"]))
        raise ResponseError, "Hookstride returned an invalid event response."
      end
      held = %w[held_for_credits expired_for_credits].include?(event["status"])
      if (!@v2 && held) || (status == 202 && event["status"] != "held_for_credits") ||
         (held && (status == 201 || !valid_deadline?(event["credit_hold_expires_at"])))
        raise ResponseError, "Hookstride returned an invalid credit-hold response."
      end

      { event: event, created: status == 201 || status == 202 }
    rescue JSON::ParserError
      raise ResponseError, "Hookstride returned an invalid event response.", cause: nil
    end

    private

    def encode_event(endpoint, event_type, payload)
      encoded = JSON.generate(payload)
      raise ArgumentError, "JSON payload exceeds the selected API version limit." if encoded.bytesize > (@v2 ? 256 : 64) * 1024

      JSON.generate({ endpoint: endpoint, event_type: event_type }).delete_suffix("}") + ',"payload":' + encoded + "}"
    rescue JSON::GeneratorError, EncodingError
      raise ArgumentError, "Payload must be valid JSON.", cause: nil
    end

    def valid_deadline?(value)
      return false unless value.is_a?(String) && value.bytesize <= 128

      fields = /\A([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]{1,9})?(Z|[+-]([0-9]{2}):([0-9]{2}))\z/.match(value)
      return false unless fields

      y, m, d, h, min, sec = fields.captures.take(6).map(&:to_i)
      y > 0 && Date.valid_date?(y, m, d, Date::GREGORIAN) && h < 24 && min < 60 && sec < 60 &&
        (fields[7] == "Z" || (fields[8].to_i < 24 && fields[9].to_i < 60))
    end

    def post(url, headers, body)
      # Never inherit an environment proxy for a request carrying a project key.
      http = Net::HTTP.new(url.hostname, url.port, nil)
      http.use_ssl = true
      http.verify_mode = OpenSSL::SSL::VERIFY_PEER
      http.open_timeout = 5
      http.read_timeout = 10
      http.write_timeout = 10
      http.max_retries = 0
      request = Net::HTTP::Post.new(url.request_uri, headers)
      request.body = body
      data = +"".b
      status = nil
      Timeout.timeout(15, TransportError, "Hookstride event request timed out.") do
        http.start do |connection|
          connection.request(request) do |response|
            status = response.code.to_i
            # Raising within the callback prevents Net::HTTP from reading the error body.
            raise HttpError, status unless (@v2 ? [200, 201, 202] : [200, 201]).include?(status)

            response.read_body do |chunk|
              if data.bytesize + chunk.bytesize > MAX_RESPONSE_BYTES
                raise ResponseError, "Hookstride event response is too large."
              end
              data << chunk
            end
          end
        end
      end
      [status, data]
    rescue SocketError, SystemCallError, IOError, EOFError, OpenSSL::SSL::SSLError, Net::ProtocolError, Timeout::Error
      raise TransportError, "Hookstride event request could not complete.", cause: nil
    end
  end
end
