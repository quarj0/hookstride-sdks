"""Real loopback TLS regression. Never contacts Hookstride or any remote service."""
import base64
import contextlib
import hashlib
import hmac
import importlib.util
import json
import os
import pathlib
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sdk/python/src"))
import hookstride

spec = importlib.util.spec_from_file_location("sdk_evidence", pathlib.Path(__file__).with_name("live_sdk_receipt.py"))
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)
EVENT_ID = "11111111-1111-4111-8111-111111111111"
DEST_ID = "22222222-2222-4222-8222-222222222222"
KEY = "fixture-only-key"
PAYLOAD = {"sdk_acceptance": True, "nonce": "fixture-only"}
IDEMPOTENCY = "fixture-stable-key"


@contextlib.contextmanager
def tls_server(mode="good"):
    with tempfile.TemporaryDirectory() as tmp:
        key, cert = pathlib.Path(tmp) / "key.pem", pathlib.Path(tmp) / "cert.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                        "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        requests = []
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *args): pass
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.path, self.headers["Idempotency-Key"], json.loads(body), self.headers.get("X-Hookstride-Accept-Held-Events"), self.headers.get("Authorization")))
                status = 429 if mode == "first-rate" else 201 if len(requests) == 1 else 200
                id_value = "33333333-3333-4333-8333-333333333333" if mode == "different-duplicate" and len(requests) == 2 else EVENT_ID
                result = json.dumps({"id": id_value, "status": "pending"}).encode()
                self.send_response(status); self.send_header("Content-Type", "application/json"); self.send_header("Connection", "close"); self.send_header("Content-Length", str(len(result))); self.end_headers(); self.wfile.write(result)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key); server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        origin = f"https://127.0.0.1:{server.server_address[1]}"
        try:
            with patch.dict(os.environ, {"SSL_CERT_FILE": str(cert)}), patch.object(evidence, "ORIGINS", {"production": (origin, "v1"), "development": (origin, "v2")}):
                yield requests
        finally:
            server.shutdown(); server.server_close(); thread.join()


def receipt(results):
    return {"schema": "hookstride-sdk-live-acceptance-v1", "sdk_commit": evidence.COMMIT, "sdk_version": evidence.VERSION,
            "sdk_wheel_sha256": evidence.WHEEL_SHA256, "sdk_validation_run": evidence.VALIDATION_RUN,
            "owner_validation_run": evidence.BUILD_RUN, "generated_at": evidence.now(), "results": results,
            "no_automatic_retries": True, "no_replay": True}


class EvidenceTests(unittest.TestCase):
    def test_verified_tls_201_and_same_key_200_both_versions(self):
        for env, version in (("production", "v1"), ("development", "v2")):
            with self.subTest(env=env), tls_server() as trace, tempfile.TemporaryFile(mode="w+") as journal:
                result = evidence.run_pair(hookstride, env, KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal)
                self.assertEqual((result["initial_http_status"], result["duplicate_http_status"], result["https_posts_observed"]), (201, 200, 2))
                self.assertEqual(len(trace), 2); self.assertEqual(trace[0], trace[1]); self.assertEqual(trace[0][0], f"/api/{version}/events/")
                self.assertEqual(trace[0][3], "1" if version == "v2" else None)
                self.assertEqual(trace[0][2]["payload"], PAYLOAD)
                self.assertNotIn(KEY, json.dumps(result)); self.assertNotIn(DEST_ID, json.dumps(result)); self.assertNotIn(IDEMPOTENCY, json.dumps(result)); self.assertNotIn(EVENT_ID, json.dumps(result)); self.assertNotIn("fixture-only", json.dumps(result))

    def test_failed_initial_response_stops_single_post(self):
        with tls_server("first-rate") as trace, tempfile.TemporaryFile(mode="w+") as journal:
            with self.assertRaises(hookstride.HookstrideError):
                evidence.run_pair(hookstride, "production", KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal)
            self.assertEqual(len(trace), 1)

    def test_wrong_duplicate_id_never_sends_third(self):
        with tls_server("different-duplicate") as trace, tempfile.TemporaryFile(mode="w+") as journal:
            with self.assertRaises(evidence.EvidenceError):
                evidence.run_pair(hookstride, "development", KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal)
            self.assertEqual(len(trace), 2)

    def test_real_receiver_hmac_and_sanitized_output(self):
        results = []
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = pathlib.Path(tmp) / "journal.jsonl"
            with evidence.open_private_new(journal_path) as journal:
                evidence.journal_record(journal, {"sdk_commit": evidence.COMMIT, "plans": {"production": {"payload": PAYLOAD}, "development": {"payload": PAYLOAD}}})
                for env in evidence.ORIGINS:
                    with tls_server() as trace:
                        result = evidence.run_pair(hookstride, env, KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal)
                    result["api_origin"], result["api_version"] = evidence.ORIGINS[env]
                    results.append(result)
            self.assertEqual(journal_path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError): evidence.open_private_new(journal_path)
            data = receipt(results); evidence.validate_receipt(data)
            timestamp = str(int(time.time())); secret = "fixture-receiver-secret"
            body = json.dumps({"id": EVENT_ID, "type": evidence.EVENT_TYPE, "created_at": evidence.now(), "data": PAYLOAD}).encode()
            signature = "v1=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
            capture_path = pathlib.Path(tmp) / "capture.json"
            capture_path.write_text(json.dumps({"body_base64": base64.b64encode(body).decode(), "timestamp": timestamp, "signature": signature, "webhook_id": EVENT_ID}))
            with self.assertRaises(evidence.EvidenceError): evidence.verify_receiver(hookstride, data, journal_path, "production", capture_path, "wrong-secret")
            data = evidence.verify_receiver(hookstride, data, journal_path, "production", capture_path, secret)
            self.assertTrue(data["results"][0]["signed_receiver_proof"]["verified"])
            final = pathlib.Path(tmp) / "evidence.json"; evidence.write_receipt(final, data)
            self.assertLess(final.stat().st_size, 64 * 1024)
            self.assertNotIn(secret, final.read_text()); self.assertNotIn(signature, final.read_text()); self.assertNotIn(EVENT_ID, final.read_text())
            with self.assertRaises(evidence.EvidenceError): evidence.write_receipt(pathlib.Path(tmp) / "bad.json", data | {"secret": secret})

    def test_wrong_wheel_rejected_before_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "hookstride-0.2.0-py3-none-any.whl"; path.write_bytes(b"not reviewed")
            with self.assertRaises(evidence.EvidenceError): evidence.load_reviewed_wheel(path)


if __name__ == "__main__": unittest.main()
