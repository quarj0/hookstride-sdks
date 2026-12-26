//! Server-side client for Hookstride event intake and signed delivery verification.

use hmac::{Hmac, Mac};
use reqwest::{
    header::{HeaderValue, AUTHORIZATION, CONTENT_TYPE},
    redirect::Policy,
    Request, StatusCode, Url,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::Sha256;
use std::{error::Error, fmt, time::Duration};

const ORIGIN: &str = "https://api.hookstride.com";
const RESPONSE_LIMIT: usize = 1024 * 1024;

/// Selects a single intake contract. No automatic negotiation or fallback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ApiVersion {
    V1,
    V2,
}
impl ApiVersion {
    fn path(self) -> &'static str {
        match self {
            Self::V1 => "/api/v1/events/",
            Self::V2 => "/api/v2/events/",
        }
    }

    fn payload_limit(self) -> usize {
        match self {
            Self::V1 => 64 * 1024,
            Self::V2 => 256 * 1024,
        }
    }
}

/// Recommended maximum difference between receiver time and signing time.
pub const DEFAULT_TOLERANCE_SECONDS: u64 = 300;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ClientError {
    InvalidApiKey,
    InvalidOrigin,
    InvalidEvent,
    InvalidIdempotencyKey,
    Transport,
    Http(u16),
    InvalidResponse,
}
impl fmt::Display for ClientError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidApiKey => f.write_str("A valid delivery API key is required."),
            Self::InvalidOrigin => f.write_str("The API origin must be HTTPS without credentials, path, query or fragment."),
            Self::InvalidEvent => f.write_str("A destination, event type and JSON payload are required."),
            Self::InvalidIdempotencyKey => f.write_str("The idempotency key must be 1–255 printable ASCII characters without spaces."),
            Self::Transport => f.write_str("Could not complete the Hookstride request."),
            Self::Http(status) => write!(f, "Hookstride rejected the request (HTTP {status})."),
            Self::InvalidResponse => f.write_str("Hookstride returned an invalid event response."),
        }
    }
}
impl Error for ClientError {}

#[derive(Clone)]
pub struct Hookstride {
    http: reqwest::Client,
    events: Url,
    authorization: HeaderValue,
    version: ApiVersion,
}

#[derive(Serialize)]
pub struct SendEvent<'a> {
    pub endpoint: &'a str,
    pub event_type: &'a str,
    pub payload: &'a Value,
    #[serde(skip)]
    pub idempotency_key: &'a str,
}

#[derive(Debug, PartialEq, Eq, Deserialize)]
pub struct AcceptedEvent {
    pub id: String,
    pub status: String,
    #[serde(default)]
    pub credit_hold_expires_at: Option<String>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct EventSubmission {
    pub event: AcceptedEvent,
    /// True for a new durable 201 or 202 acceptance, false for a 200 idempotent replay.
    pub created: bool,
}

impl Hookstride {
    pub fn new(api_key: &str) -> Result<Self, ClientError> {
        Self::with_origin(api_key, ORIGIN)
    }

    /// Pass an HTTPS origin you trust. Canonical production and development origins default to
    /// v2; other trusted HTTPS origins default to v1.
    pub fn with_origin(api_key: &str, origin: &str) -> Result<Self, ClientError> {
        Self::configure(api_key, origin, None)
    }

    /// Select the API version explicitly, independently of the trusted origin.
    pub fn with_origin_and_version(api_key: &str, origin: &str, version: ApiVersion) -> Result<Self, ClientError> {
        Self::configure(api_key, origin, Some(version))
    }

    fn configure(api_key: &str, origin: &str, version: Option<ApiVersion>) -> Result<Self, ClientError> {
        Self::configure_with_builder(api_key, origin, version, reqwest::Client::builder())
    }

    fn configure_with_builder(api_key: &str, origin: &str, version: Option<ApiVersion>, builder: reqwest::ClientBuilder) -> Result<Self, ClientError> {
        if api_key.is_empty() || !api_key.bytes().all(|b| (0x21..=0x7e).contains(&b)) {
            return Err(ClientError::InvalidApiKey);
        }
        let mut authorization = HeaderValue::from_str(&format!("Bearer {api_key}"))
            .map_err(|_| ClientError::InvalidApiKey)?;
        authorization.set_sensitive(true);
        let mut events = Url::parse(origin).map_err(|_| ClientError::InvalidOrigin)?;
        // Check the raw authority and suffix too: URL normalization can erase
        // explicit empty userinfo, dot segments, or embedded whitespace.
        let authority = origin
            .strip_prefix("https://")
            .map(|s| s.strip_suffix('/').unwrap_or(s))
            .ok_or(ClientError::InvalidOrigin)?;
        if events.scheme() != "https" || !events.has_host()
            || !events.username().is_empty() || events.password().is_some()
            || events.path() != "/" || events.query().is_some() || events.fragment().is_some()
            || authority.bytes().any(|b| b <= 0x20 || b == 0x7f || b"/\\@?#".contains(&b))
        {
            return Err(ClientError::InvalidOrigin);
        }
        let version = version.unwrap_or_else(|| {
            if authority.eq_ignore_ascii_case("api.hookstride.com")
                || authority.eq_ignore_ascii_case("api.hookstride.com:443")
                || authority.eq_ignore_ascii_case("api-dev.hookstride.com")
                || authority.eq_ignore_ascii_case("api-dev.hookstride.com:443") {
                ApiVersion::V2
            } else {
                ApiVersion::V1
            }
        });
        events.set_path(version.path());
        let http = builder
            .redirect(Policy::none())
            .retry(reqwest::retry::never())
            .timeout(Duration::from_secs(15))
            .build()
            .map_err(|_| ClientError::Transport)?;
        Ok(Self { http, events, authorization, version })
    }

    fn request(&self, input: SendEvent<'_>) -> Result<Request, ClientError> {
        if input.endpoint.is_empty() || input.event_type.is_empty()
            || input.event_type.len() > 160
            || !input.event_type.bytes().all(|b| (0x20..=0x7e).contains(&b))
        {
            return Err(ClientError::InvalidEvent);
        }
        if input.idempotency_key.is_empty() || input.idempotency_key.len() > 255
            || !input.idempotency_key.bytes().all(|b| (0x21..=0x7e).contains(&b))
        {
            return Err(ClientError::InvalidIdempotencyKey);
        }
        // Meter the exact UTF-8 JSON payload bytes, not the outer request.
        let payload = serde_json::to_vec(input.payload).map_err(|_| ClientError::InvalidEvent)?;
        if payload.len() > self.version.payload_limit() {
            return Err(ClientError::InvalidEvent);
        }
        let mut body = br#"{"endpoint":"#.to_vec();
        serde_json::to_writer(&mut body, input.endpoint).map_err(|_| ClientError::InvalidEvent)?;
        body.extend_from_slice(br#","event_type":"#);
        serde_json::to_writer(&mut body, input.event_type).map_err(|_| ClientError::InvalidEvent)?;
        body.extend_from_slice(br#","payload":"#);
        body.extend_from_slice(&payload);
        body.push(b'}');
        let request = self.http.post(self.events.clone())
            .header(AUTHORIZATION, self.authorization.clone())
            .header(CONTENT_TYPE, "application/json")
            .header("Idempotency-Key", input.idempotency_key);
        let request = if self.version == ApiVersion::V2 {
            request.header("X-Hookstride-Accept-Held-Events", "1")
        } else {
            request
        };
        request.body(body).build()
            .map_err(|_| ClientError::InvalidEvent)
    }

    /// Submit an event without redirecting or automatically retrying the POST.
    pub async fn send_event(&self, input: SendEvent<'_>) -> Result<EventSubmission, ClientError> {
        let request = self.request(input)?;
        let mut response = self.http.execute(request).await.map_err(|_| ClientError::Transport)?;
        let status = response.status();
        accepted(self.version, status)?;
        let mut body = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| ClientError::Transport)? {
            if chunk.len() > RESPONSE_LIMIT - body.len() {
                return Err(ClientError::InvalidResponse);
            }
            body.extend_from_slice(&chunk);
        }
        decode_event(self.version, status, &body)
    }
}

fn accepted(version: ApiVersion, status: StatusCode) -> Result<bool, ClientError> {
    match status {
        StatusCode::OK => Ok(false),
        StatusCode::CREATED => Ok(true),
        StatusCode::ACCEPTED if version == ApiVersion::V2 => Ok(true),
        status => Err(ClientError::Http(status.as_u16())),
    }
}

// Validate a calendar date and an explicit RFC3339 UTC designator/offset.
// Use bounded ASCII byte arithmetic to avoid any parsing panic or dependency.
fn valid_hold_deadline(value: &str) -> bool {
    let b = value.as_bytes();
    if !(20..=35).contains(&b.len()) || !value.is_ascii() ||
        b[4] != b'-' || b[7] != b'-' || b[10] != b'T' ||
        b[13] != b':' || b[16] != b':' {
        return false;
    }
    fn number(bytes: &[u8]) -> Option<u32> {
        bytes.iter().try_fold(0u32, |n, &b| b.is_ascii_digit().then(|| n * 10 + u32::from(b - b'0')))
    }
    let (Some(year), Some(month), Some(day), Some(hour), Some(minute), Some(second)) = (
        number(&b[0..4]), number(&b[5..7]), number(&b[8..10]),
        number(&b[11..13]), number(&b[14..16]), number(&b[17..19])
    ) else {
        return false;
    };
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let max_day = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => return false,
    };
    if year == 0 || day == 0 || day > max_day || hour > 23 || minute > 59 || second > 59 {
        return false;
    }
    let mut tail = &b[19..];
    if tail[0] == b'.' {
        let digits = tail[1..].iter().take_while(|b| b.is_ascii_digit()).count();
        if !(1..=9).contains(&digits) {
            return false;
        }
        tail = &tail[digits + 1..];
    }
    tail == b"Z" || (tail.len() == 6 && matches!(tail[0], b'+' | b'-') &&
        tail[3] == b':' && number(&tail[1..3]).is_some_and(|n| n <= 23) &&
        number(&tail[4..6]).is_some_and(|n| n <= 59))
}

fn canonical_uuid(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 36 && bytes.iter().enumerate().all(|(i, b)| {
        if matches!(i, 8 | 13 | 18 | 23) { *b == b'-' } else { b.is_ascii_hexdigit() }
    })
}

fn decode_event(version: ApiVersion, status: StatusCode, body: &[u8]) -> Result<EventSubmission, ClientError> {
    let created = accepted(version, status)?;
    let event: AcceptedEvent = serde_json::from_slice(body).map_err(|_| ClientError::InvalidResponse)?;
    let held = matches!(event.status.as_str(), "held_for_credits" | "expired_for_credits");
    if event.id.is_empty() || event.status.is_empty()
        || (version == ApiVersion::V2 && (!canonical_uuid(&event.id)
            || !matches!(event.status.as_str(), "pending" | "delivering" | "delivered" | "failed" | "held_for_credits" | "expired_for_credits")))
        || (status == StatusCode::ACCEPTED && event.status != "held_for_credits")
        || (held && (version != ApiVersion::V2 || status == StatusCode::CREATED
            || !event.credit_hold_expires_at.as_deref().is_some_and(valid_hold_deadline)))
    {
        return Err(ClientError::InvalidResponse);
    }
    Ok(EventSubmission { event, created })
}

/// The raw request body, exact signature headers and receiver clock.
pub struct SignatureInput<'a> {
    pub body: &'a [u8],
    pub timestamp: &'a str,
    pub signature: &'a str,
    pub signing_secret: &'a [u8],
    pub now_seconds: u64,
    pub tolerance_seconds: u64,
}

#[derive(Debug, PartialEq, Deserialize)]
pub struct Delivery {
    pub id: String,
    #[serde(rename = "type")]
    pub event_type: String,
    pub created_at: String,
    pub data: Value,
}

/// Authenticate raw body bytes and freshness. Does not trust unsigned event headers.
pub fn verify_signature(input: &SignatureInput<'_>) -> bool {
    if input.signing_secret.is_empty() || input.timestamp.is_empty()
        || input.timestamp.len() > 16
        || (input.timestamp.len() > 1 && input.timestamp.starts_with('0'))
        || !input.timestamp.bytes().all(|b| b.is_ascii_digit())
    {
        return false;
    }
    let Ok(timestamp) = input.timestamp.parse::<u64>() else { return false; };
    if timestamp > 9_007_199_254_740_991
        || input.now_seconds.abs_diff(timestamp) > input.tolerance_seconds
    {
        return false;
    }
    let Some(hex) = input.signature.strip_prefix("v1=") else { return false; };
    if hex.len() != 64 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return false;
    }
    let mut signature = [0; 32];
    for (i, byte) in signature.iter_mut().enumerate() {
        let Ok(value) = u8::from_str_radix(&hex[2*i..2*i+2], 16) else {
            return false;
        };
        *byte = value;
    }
    let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(input.signing_secret) else {
        return false;
    };
    mac.update(input.timestamp.as_bytes());
    mac.update(b".");
    mac.update(input.body);
    mac.verify_slice(&signature).is_ok()
}

/// Parse a verified standard envelope and compare its signed ID against X-Webhook-Id.
/// For raw or mapped delivery formats, use [verify_signature] and your own schema.
pub fn verify_delivery(input: &SignatureInput<'_>, webhook_id: &str) -> Option<Delivery> {
    if !verify_signature(input) {
        return None;
    }
    let delivery: Delivery = serde_json::from_slice(input.body).ok()?;
    if delivery.id.is_empty() || delivery.id != webhook_id || delivery.event_type.is_empty() {
        return None;
    }
    Some(delivery)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn constructs_intake_contract_without_making_a_request() {
        let client = Hookstride::new("test-key").unwrap();
        let request = client.request(SendEvent {
            endpoint: "destination-id",
            event_type: "order.completed",
            payload: &json!({"amount": 250}),
            idempotency_key: "order-123",
        }).unwrap();
        assert_eq!(request.method(), reqwest::Method::POST);
        assert_eq!(request.url().as_str(), "https://api.hookstride.com/api/v2/events/");
        assert_eq!(request.headers()[AUTHORIZATION], "Bearer test-key");
        assert!(request.headers()[AUTHORIZATION].is_sensitive());
        assert_eq!(request.headers()["Idempotency-Key"], "order-123");
        assert_eq!(request.headers()["X-Hookstride-Accept-Held-Events"], "1");
        assert_eq!(request.headers()[CONTENT_TYPE], "application/json");
        let body = request.body().and_then(|b| b.as_bytes()).unwrap();
        assert_eq!(serde_json::from_slice::<Value>(body).unwrap(), json!({
            "endpoint": "destination-id", "event_type": "order.completed", "payload": {"amount": 250}
        }));
    }

    #[test]
    fn validates_origin_key_and_response() {
        for origin in ["http://example.test", "https://@example.test", "https://example.test/.",
            "https://example.test/path", "https://example.test/?", "https://example.test/\t"]
        {
            assert!(matches!(Hookstride::with_origin("test", origin), Err(ClientError::InvalidOrigin)));
        }
        assert!(matches!(Hookstride::new("key\n"), Err(ClientError::InvalidApiKey)));
        let client = Hookstride::new("test").unwrap();
        assert!(matches!(client.request(SendEvent {
            endpoint: "destination-id", event_type: "order.completed",
            payload: &Value::Null, idempotency_key: " ",
        }), Err(ClientError::InvalidIdempotencyKey)));
        let accepted_body = br#"{"id":"one","status":"PENDING"}"#;
        assert!(decode_event(ApiVersion::V1, StatusCode::CREATED, accepted_body).unwrap().created);
        assert!(!decode_event(ApiVersion::V1, StatusCode::OK, accepted_body).unwrap().created);
        let held = br#"{"id":"12345678-1234-4234-8234-123456789abc","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}"#;
        let created = decode_event(ApiVersion::V2, StatusCode::ACCEPTED, held).unwrap();
        assert!(created.created);
        assert_eq!(created.event.credit_hold_expires_at.as_deref(), Some("2026-12-22T00:00:00Z"));
        assert!(!decode_event(ApiVersion::V2, StatusCode::OK, held).unwrap().created);
        assert_eq!(decode_event(ApiVersion::V2, StatusCode::ACCEPTED, accepted_body), Err(ClientError::InvalidResponse));
        assert_eq!(accepted(ApiVersion::V2, StatusCode::TOO_MANY_REQUESTS), Err(ClientError::Http(429)));
        assert_eq!(accepted(ApiVersion::V2, StatusCode::CONFLICT), Err(ClientError::Http(409)));
        assert_eq!(accepted(ApiVersion::V2, StatusCode::TEMPORARY_REDIRECT), Err(ClientError::Http(307)));
        assert_eq!(decode_event(ApiVersion::V2, StatusCode::OK, br#"{"id":"","status":"PENDING"}"#), Err(ClientError::InvalidResponse));
    }
    #[test]
    fn defaults_and_explicit_versions() {
        for (origin, expected) in [
            ("https://api-dev.hookstride.com", ApiVersion::V2),
            ("https://API-DEV.HOOKSTRIDE.COM:443/", ApiVersion::V2),
            ("https://api-dev.hookstride.com:8443", ApiVersion::V1),
            ("https://api.hookstride.com", ApiVersion::V2),
            ("https://API.HOOKSTRIDE.COM:443/", ApiVersion::V2),
            ("https://api.hookstride.com:0443", ApiVersion::V1),
            ("https://api.hookstride.com:8443", ApiVersion::V1),
            ("https://example.test", ApiVersion::V1),
        ] {
            let client = Hookstride::with_origin("test", origin).unwrap();
            let request = client.request(SendEvent {
                endpoint: "destination", event_type: "test", payload: &json!({}), idempotency_key: "stable",
            }).unwrap();
            assert_eq!(request.url().path(), expected.path());
            assert_eq!(request.headers().contains_key("X-Hookstride-Accept-Held-Events"), expected == ApiVersion::V2);
            assert_eq!(request.headers()["Idempotency-Key"], "stable");
        }
        let v2 = Hookstride::with_origin_and_version("test", ORIGIN, ApiVersion::V2).unwrap();
        let v1 = Hookstride::with_origin_and_version("test", ORIGIN, ApiVersion::V1).unwrap();
        assert_eq!(v2.events.path(), ApiVersion::V2.path());
        assert_eq!(v1.events.path(), ApiVersion::V1.path());
    }

    #[test]
    fn payload_boundary_is_exact_utf8_not_envelope_bytes() {
        for version in [ApiVersion::V1, ApiVersion::V2] {
            let client = Hookstride::with_origin_and_version("test", ORIGIN, version).unwrap();
            let payload = json!("é".repeat((version.payload_limit() - 2) / 2));
            let request = client.request(SendEvent {
                endpoint: "destination", event_type: "test", payload: &payload, idempotency_key: "stable",
            }).unwrap();
            let body = request.body().unwrap().as_bytes().unwrap();
            assert!(body.len() > version.payload_limit());
            assert_eq!(serde_json::from_slice::<Value>(body).unwrap()["payload"], payload);
            let oversized = json!("é".repeat((version.payload_limit() - 2) / 2) + "x");
            assert!(matches!(client.request(SendEvent {
                endpoint: "destination", event_type: "test", payload: &oversized, idempotency_key: "stable",
            }), Err(ClientError::InvalidEvent)));
        }
    }

    #[test]
    fn version_and_hold_receipt_validation() {
        let held = br#"{"id":"12345678-1234-4234-8234-123456789abc","status":"held_for_credits","credit_hold_expires_at":"2026-12-27T00:00:00.123456789Z"}"#;
        let expired = br#"{"id":"12345678-1234-4234-8234-123456789abc","status":"expired_for_credits","credit_hold_expires_at":"2026-12-27T00:00:00+00:00"}"#;
        for status in [StatusCode::OK, StatusCode::CREATED] {
            assert_eq!(decode_event(ApiVersion::V1, status, held), Err(ClientError::InvalidResponse));
        }
        assert_eq!(decode_event(ApiVersion::V1, StatusCode::ACCEPTED, held), Err(ClientError::Http(202)));
        assert_eq!(decode_event(ApiVersion::V2, StatusCode::CREATED, held), Err(ClientError::InvalidResponse));
        assert_eq!(decode_event(ApiVersion::V2, StatusCode::ACCEPTED, expired), Err(ClientError::InvalidResponse));
        assert_eq!(decode_event(ApiVersion::V2, StatusCode::CREATED, expired), Err(ClientError::InvalidResponse));
        assert!(!decode_event(ApiVersion::V2, StatusCode::OK, expired).unwrap().created);
        assert!(decode_event(ApiVersion::V2, StatusCode::ACCEPTED, held).unwrap().created);
        for deadline in ["bad", "2026-12-27T00:00:00", "2026-02-29T00:00:00Z",
            "2026-12-27T00:00:00+00:99", "2026-12-27T25:00:00Z", "2026-12-27T00:00:00.Z"] {
            let body = serde_json::to_vec(&json!({"id":"12345678-1234-4234-8234-123456789abc","status":"held_for_credits","credit_hold_expires_at":deadline})).unwrap();
            assert_eq!(decode_event(ApiVersion::V2, StatusCode::ACCEPTED, &body), Err(ClientError::InvalidResponse));
        }
        assert!(valid_hold_deadline("2028-02-29T00:00:00-01:30"));
        assert_eq!(accepted(ApiVersion::V1, StatusCode::TOO_MANY_REQUESTS), Err(ClientError::Http(429)));
    }

    #[test]
    fn native_https_wire_compatibility() {
        let Ok(origin) = std::env::var("HOOKSTRIDE_NATIVE_TEST_ORIGIN") else { return; };
        let ca_path = std::env::var("HOOKSTRIDE_NATIVE_TEST_CA").expect("fixture CA path");
        assert!(origin.starts_with("https://127.0.0.1:"));
        let ca = reqwest::Certificate::from_pem(&std::fs::read(ca_path).unwrap()).unwrap();
        let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
        runtime.block_on(async {
            for version in [ApiVersion::V1, ApiVersion::V2] {
                // The exact production builder path sets redirects/retries to never.
                // Only the private test path adds this isolated synthetic CA.
                let client = Hookstride::configure_with_builder(
                    "fixture-key", &origin, (version == ApiVersion::V2).then_some(version),
                    reqwest::Client::builder().add_root_certificate(ca.clone()).no_proxy(),
                ).unwrap();
                let payload = json!({"x":1});
                let send = |key: &'static str| client.send_event(SendEvent {
                    endpoint: "fixture", event_type: "compat.test", payload: &payload, idempotency_key: key,
                });
                assert!(send("same").await.unwrap().created);
                assert!(!send("same").await.unwrap().created);
                assert_eq!(send("rate").await, Err(ClientError::Http(429)));
                assert_eq!(send("redirect").await, Err(ClientError::Http(307)));
                if version == ApiVersion::V2 {
                    let held = send("hold").await.unwrap();
                    assert!(held.created);
                    assert_eq!(held.event.status, "held_for_credits");
                    assert_eq!(held.event.credit_hold_expires_at.as_deref(), Some("2026-12-22T00:00:00Z"));
                    assert!(!send("hold").await.unwrap().created);
                    for key in ["bad-id", "bad-status", "bad-deadline"] {
                        assert_eq!(send(key).await, Err(ClientError::InvalidResponse));
                    }
                } else {
                    assert_eq!(send("hold").await, Err(ClientError::Http(202)));
                }
                assert_eq!(send("malformed").await, Err(ClientError::InvalidResponse));
                let limit = version.payload_limit();
                let exact = json!("é".repeat((limit - 2) / 2));
                let oversized = json!("é".repeat((limit - 2) / 2) + "x");
                assert!(client.send_event(SendEvent {
                    endpoint: "fixture", event_type: "compat.test", payload: &exact, idempotency_key: "cap",
                }).await.unwrap().created);
                assert_eq!(client.send_event(SendEvent {
                    endpoint: "fixture", event_type: "compat.test", payload: &oversized, idempotency_key: "oversized",
                }).await, Err(ClientError::InvalidEvent));
            }
        });
    }

}
