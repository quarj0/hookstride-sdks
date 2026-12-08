use hookstride::{verify_delivery, verify_signature, SignatureInput, DEFAULT_TOLERANCE_SECONDS};

#[test]
fn verifies_shared_utf8_fixture_and_rejects_tampering_or_replay() {
    let input = SignatureInput {
        body: r#"{"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"}"#.as_bytes(),
        timestamp: "1796515200",
        signature: "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864",
        signing_secret: b"test-secret",
        now_seconds: 1796515500,
        tolerance_seconds: DEFAULT_TOLERANCE_SECONDS,
    };
    let event = verify_delivery(&input, "test-event").unwrap();
    assert_eq!(event.event_type, "payment.completed");
    assert_eq!(event.data["message"], "café");
    assert!(verify_delivery(&input, "different").is_none());
    assert!(!verify_signature(&SignatureInput { now_seconds: 1796515501, ..input }));
    assert!(!verify_signature(&SignatureInput { body: b"{}", ..input }));
    assert!(!verify_signature(&SignatureInput { timestamp: " 1796515200", ..input }));
    assert!(!verify_signature(&SignatureInput { signature: "v1=xyz", ..input }));
}
