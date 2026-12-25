import json
import unittest
from unittest.mock import patch

from hookstride import Hookstride, HookstrideError, verify_delivery, verify_signature

STAMP = "1796515200"
# Same canonical envelope, raw, and mapped contract fixtures as sdk/node.
BODY = ('{"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},'
        '"id":"test-event","type":"payment.completed"}').encode()
SIGNATURE = "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864"
FIXTURE = dict(body=BODY, timestamp=STAMP, signature=SIGNATURE,
               signing_secret="test-secret", now_seconds=int(STAMP))
REQUEST = dict(endpoint="destination-id", event_type="payment.completed",
               payload={"amount": 250}, idempotency_key="payment-order-123")


class ClientTest(unittest.TestCase):
    @patch("hookstride.HTTPSConnection")
    def test_new_event_and_idempotent_repeat(self, build_connection):
        client = Hookstride("test-api-key")
        conn = build_connection.return_value
        response = conn.getresponse.return_value
        response.read.return_value = b'{"id":"test-event","status":"PENDING"}'
        for status in (201, 200):
            response.status = status
            result = client.send_event(**REQUEST)
            self.assertEqual(result.created, status == 201)
            self.assertEqual(result.event["id"], "test-event")

        build_connection.assert_called_with("api.hookstride.com", port=None, timeout=15.0)
        method, path, body, headers = conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/v2/events/"))
        self.assertEqual(json.loads(body), {
            "endpoint": "destination-id", "event_type": "payment.completed",
            "payload": {"amount": 250},
        })
        self.assertEqual(headers, {
            "Authorization": "Bearer test-api-key", "Content-Type": "application/json",
            "Idempotency-Key": "payment-order-123",
            "X-Hookstride-Accept-Held-Events": "1",
        })
        self.assertEqual(conn.close.call_count, 2)

    @patch("hookstride.HTTPSConnection")
    def test_negotiated_hold_receipt_and_retry(self, build_connection):
        client = Hookstride("fixture")
        response = build_connection.return_value.getresponse.return_value
        response.read.return_value = (b'{"id":"one","status":"held_for_credits",'
                                      b'"credit_hold_expires_at":"2026-12-22T00:00:00Z"}')
        for code, created in ((202, True), (200, False)):
            response.status = code
            result = client.send_event(**REQUEST)
            self.assertEqual(result.created, created)
            self.assertEqual(result.event["status"], "held_for_credits")
            self.assertEqual(result.event["credit_hold_expires_at"], "2026-12-22T00:00:00Z")
        response.status = 202
        response.read.return_value = b'{"id":"one","status":"pending"}'
        with self.assertRaises(ValueError):
            client.send_event(**REQUEST)
        response.read.return_value = b'{"id":"one","status":"held_for_credits"}'
        with self.assertRaises(ValueError):
            client.send_event(**REQUEST)
        response.status = 429
        with self.assertRaises(HookstrideError) as error:
            client.send_event(**REQUEST)
        self.assertEqual(error.exception.status, 429)

    @patch("hookstride.HTTPSConnection")
    def test_rejects_redirect_and_conflict_without_reading_body(self, build_connection):
        client = Hookstride("test-api-key")
        conn = build_connection.return_value
        response = conn.getresponse.return_value
        for status in (307, 409):
            response.status = status
            with self.assertRaises(HookstrideError) as error:
                client.send_event(**REQUEST)
            self.assertEqual(error.exception.status, status)
        response.read.assert_not_called()
        self.assertEqual(conn.request.call_count, 2)
        self.assertEqual(conn.close.call_count, 2)

    @patch("hookstride.HTTPSConnection")
    def test_rejects_invalid_input_without_connecting(self, build_connection):
        client = Hookstride("test-api-key")
        with self.assertRaises(ValueError):
            client.send_event(**(REQUEST | {"idempotency_key": "x" * 256}))
        with self.assertRaises(ValueError):
            client.send_event(**(REQUEST | {"payload": {"value": float("inf")}}))
        with self.assertRaises(ValueError):
            Hookstride("key", base_url="http://api.hookstride.com")
        build_connection.assert_not_called()


class VerifyTest(unittest.TestCase):
    def test_matches_canonical_envelope_and_binds_header_id(self):
        result = verify_delivery(**FIXTURE, webhook_id="test-event")
        self.assertEqual(result, json.loads(BODY))
        self.assertIsNone(verify_delivery(**FIXTURE, webhook_id="different"))
        self.assertIsNone(verify_delivery(**FIXTURE, webhook_id=None))
        self.assertTrue(verify_signature(**(FIXTURE | {"now_seconds": int(STAMP) + 300})))

    def test_authenticates_raw_and_mapped_without_assuming_envelope(self):
        for payload, digest in [
            (
                '{"message":"café"}',
                "af5455b06b2e10bc07ac12c300f8027ab1f8608df54aa15f7c474ff6d84a3915",
            ),
            (
                '{"v":"test-event"}',
                "49be88f6e8ed025b56290fe5fcc0495c9aa3ed8dcd656f3d48d4cd427820985b",
            ),
        ]:
            args = FIXTURE | {"body": payload.encode("utf-8"), "signature": "v1=" + digest}
            self.assertTrue(verify_signature(**args))
            self.assertIsNone(verify_delivery(**args, webhook_id="test-event"))

    def test_rejects_stale_future_malformed_and_tampered_requests(self):
        for change in (
            {"now_seconds": int(STAMP) + 301}, {"now_seconds": int(STAMP) - 301},
            {"timestamp": " " + STAMP}, {"timestamp": STAMP + "," + STAMP},
            {"signature": SIGNATURE + "\n"}, {"signature": SIGNATURE + "," + SIGNATURE},
            {"signature": "v2=" + SIGNATURE[3:]}, {"signature": "v1=" + "z" * 64},
            {"body": json.dumps(json.loads(BODY), indent=2).encode()}, {"signing_secret": "wrong"},
        ):
            with self.subTest(change=change):
                self.assertFalse(verify_signature(**(FIXTURE | change)))


if __name__ == "__main__":
    unittest.main()
