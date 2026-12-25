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

    /// Pass an HTTPS origin you trust with the project key, such as a dev deployment.
    pub fn with_origin(api_key: &str, origin: &str) -> Result<Self, ClientError> {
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
        events.set_path("/api/v2/events/");
        let http = reqwest::Client::builder()
            .redirect(Policy::none())
            .retry(reqwest::retry::never())
            .timeout(Duration::from_secs(15))
            .build()
            .map_err(|_| ClientError::Transport)?;
        Ok(Self { http, events, authorization })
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
        let body = serde_json::to_vec(&input).map_err(|_| ClientError::InvalidEvent)?;
        self.http.post(self.events.clone())
            .header(AUTHORIZATION, self.authorization.clone())
            .header(CONTENT_TYPE, "application/json")
            .header("Idempotency-Key", input.idempotency_key)
            .header("X-Hookstride-Accept-Held-Events", "1")
            .body(body)
            .build()
            .map_err(|_| ClientError::InvalidEvent)
    }

    /// Submit an event without redirecting or automatically retrying the POST.
    pub async fn send_event(&self, input: SendEvent<'_>) -> Result<EventSubmission, ClientError> {
        let request = self.request(input)?;
        let mut response = self.http.execute(request).await.map_err(|_| ClientError::Transport)?;
        let status = response.status();
        accepted(status)?;
        let mut body = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| ClientError::Transport)? {
            if chunk.len() > RESPONSE_LIMIT - body.len() {
                return Err(ClientError::InvalidResponse);
            }
            body.extend_from_slice(&chunk);
        }
        decode_event(status, &body)
    }
}

fn accepted(status: StatusCode) -> Result<bool, ClientError> {
    match status {
        StatusCode::OK => Ok(false),
        StatusCode::CREATED | StatusCode::ACCEPTED => Ok(true),
        status => Err(ClientError::Http(status.as_u16())),
    }
}

fn decode_event(status: StatusCode, body: &[u8]) -> Result<EventSubmission, ClientError> {
    let created = accepted(status)?;
    let event: AcceptedEvent = serde_json::from_slice(body).map_err(|_| ClientError::InvalidResponse)?;
    if event.id.is_empty() || event.status.is_empty()
        || (status == StatusCode::ACCEPTED && event.status != "held_for_credits")
        || (matches!(event.status.as_str(), "held_for_credits" | "expired_for_credits")
            && event.credit_hold_expires_at.as_deref().is_none_or(str::is_empty))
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
        assert!(decode_event(StatusCode::CREATED, accepted_body).unwrap().created);
        assert!(!decode_event(StatusCode::OK, accepted_body).unwrap().created);
        let held = br#"{"id":"one","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}"#;
        let created = decode_event(StatusCode::ACCEPTED, held).unwrap();
        assert!(created.created);
        assert_eq!(created.event.credit_hold_expires_at.as_deref(), Some("2026-12-22T00:00:00Z"));
        assert!(!decode_event(StatusCode::OK, held).unwrap().created);
        assert_eq!(decode_event(StatusCode::ACCEPTED, accepted_body), Err(ClientError::InvalidResponse));
        assert_eq!(accepted(StatusCode::TOO_MANY_REQUESTS), Err(ClientError::Http(429)));
        assert_eq!(accepted(StatusCode::CONFLICT), Err(ClientError::Http(409)));
        assert_eq!(accepted(StatusCode::TEMPORARY_REDIRECT), Err(ClientError::Http(307)));
        assert_eq!(decode_event(StatusCode::OK, br#"{"id":"","status":"PENDING"}"#), Err(ClientError::InvalidResponse));
    }
}
