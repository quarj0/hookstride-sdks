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
import socket
import http.client
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import threading
import time
import unittest
import warnings
import zipfile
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
                if mode == "drop":
                    self.connection.shutdown(socket.SHUT_RDWR); self.connection.close(); self.close_connection = True; return
                status = 429 if mode == "first-rate" else 307 if mode == "redirect" else 201 if len(requests) == 1 else 200
                id_value = "33333333-3333-4333-8333-333333333333" if mode == "different-duplicate" and len(requests) == 2 else EVENT_ID
                result = json.dumps({"id": id_value, "status": "pending"}).encode()
                self.send_response(status)
                if status == 307: self.send_header("Location", "/unexpected-redirect/")
                self.send_header("Content-Type", "application/json"); self.send_header("Connection", "close"); self.send_header("Content-Length", str(len(result))); self.end_headers(); self.wfile.write(result)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key); server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        origin = f"https://127.0.0.1:{server.server_address[1]}"
        try:
            with patch.dict(os.environ, {"SSL_CERT_FILE": str(cert)}), patch.object(evidence, "ORIGINS", {"production": (origin, "v2"), "development": (origin, "v2")}):
                yield requests
        finally:
            server.shutdown(); server.server_close(); thread.join()


def receipt(results, production_version="v2"):
    return {"schema": "hookstride-sdk-live-acceptance-v2", "sdk_commit": evidence.COMMIT, "sdk_version": evidence.VERSION,
            "sdk_wheel_sha256": evidence.WHEEL_SHA256, "sdk_validation_run": evidence.VALIDATION_RUN,
            "owner_validation_run": evidence.BUILD_RUN, "generated_at": evidence.now(), "results": results,
            "no_automatic_retries": True, "no_replay": True, "production_api_version": production_version,
            "sdk_default_production_api_version": "v2", "production_witness_matches_sdk_default": production_version == "v2",
            "production_default_invocation": False}


class EvidenceTests(unittest.TestCase):
    def test_verified_tls_201_and_same_key_200_both_versions(self):
        for env, version in (("production", "v1"), ("development", "v2")):
            with self.subTest(env=env), tls_server() as trace, tempfile.TemporaryFile(mode="w+") as journal:
                result = evidence.run_pair(hookstride, env, KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal, "v1")
                self.assertEqual((result["initial_http_status"], result["duplicate_http_status"], result["https_posts_observed"]), (201, 200, 2))
                self.assertEqual(len(trace), 2); self.assertEqual(trace[0], trace[1]); self.assertEqual(trace[0][0], f"/api/{version}/events/")
                self.assertEqual(trace[0][3], "1" if version == "v2" else None)
                self.assertEqual(trace[0][2]["payload"], PAYLOAD)
                self.assertNotIn(KEY, json.dumps(result)); self.assertNotIn(DEST_ID, json.dumps(result)); self.assertNotIn(IDEMPOTENCY, json.dumps(result)); self.assertNotIn(EVENT_ID, json.dumps(result)); self.assertNotIn("fixture-only", json.dumps(result))

    def test_default_production_witness_omits_selector(self):
        # Select the real canonical production default first; only then redirect
        # the test instance's connection to the local trusted TLS fixture.
        with tls_server() as trace, tempfile.TemporaryFile(mode="w+") as journal:
            local = urlsplit(evidence.ORIGINS["production"][0])
            original = hookstride.Hookstride
            def loopback_constructor(*args, **kwargs):
                client = original(*args, **kwargs)
                self.assertEqual(client._api_version, "v2")
                client._host, client._port = local.hostname, local.port
                return client
            with patch.dict(evidence.ORIGINS, {"production": ("https://api.hookstride.com", "v2")}), patch.object(
                hookstride, "Hookstride", side_effect=loopback_constructor
            ) as constructor:
                result = evidence.run_pair(hookstride, "production", KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal, "v2", True)
                self.assertNotIn("api_version", constructor.call_args.kwargs)
            self.assertEqual(len(trace), 2)
            self.assertEqual(trace[0][0], "/api/v2/events/")
            self.assertEqual(result["api_version"], "v2")

    def test_explicit_production_v2_witness_cannot_claim_default_invocation(self):
        results = []
        for env in evidence.ORIGINS:
            with tls_server() as trace, tempfile.TemporaryFile(mode="w+") as journal:
                result = evidence.run_pair(hookstride, env, KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal, "v2")
                self.assertEqual(len(trace), 2)
                self.assertEqual(trace[0][0], "/api/v2/events/")
                self.assertEqual(trace[0], trace[1])
                self.assertEqual(trace[0][3], "1")
            result["api_origin"] = evidence.ORIGINS[env][0]; results.append(result)
        value = receipt(results, "v2")
        self.assertTrue(evidence.validate_receipt(value)["production_witness_matches_sdk_default"])
        self.assertFalse(evidence.validate_receipt(value)["production_default_invocation"])
        with self.assertRaises(evidence.EvidenceError):
            evidence.validate_receipt(value | {"production_witness_matches_sdk_default": False})
        with self.assertRaises(evidence.EvidenceError):
            evidence.validate_receipt(value | {"production_api_version": "v1"})

    def test_failed_initial_response_stops_single_post(self):
        with tls_server("first-rate") as trace, tempfile.TemporaryFile(mode="w+") as journal:
            with self.assertRaises(hookstride.HookstrideError):
                evidence.run_pair(hookstride, "production", KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal)
            self.assertEqual(len(trace), 1)

    def test_redirect_and_uncertain_drop_stop_single_post(self):
        for mode, error in (("redirect", hookstride.HookstrideError), ("drop", (OSError, http.client.HTTPException))):
            with self.subTest(mode=mode), tls_server(mode) as trace, tempfile.TemporaryFile(mode="w+") as journal:
                with self.assertRaises(error): evidence.run_pair(hookstride, "development", KEY, DEST_ID, IDEMPOTENCY, PAYLOAD, journal)
                self.assertEqual(len(trace), 1); self.assertEqual(trace[0][0], "/api/v2/events/")

    def test_directory_fsync_failure_prevents_any_send(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(evidence.os, "fsync", side_effect=OSError("synthetic sync failed")), patch.object(evidence, "run_pair") as send:
            with self.assertRaises(OSError): evidence.run_plans(hookstride, {}, {}, pathlib.Path(tmp) / "private.jsonl")
            send.assert_not_called()

    def test_live_action_rejects_ambient_ca_or_tls_key_logging(self):
        with patch.dict(os.environ, {}, clear=True): evidence.require_system_tls()
        for var in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "all_proxy"):
            with self.subTest(var=var), patch.dict(os.environ, {var: "synthetic-example"}, clear=True), self.assertRaises(evidence.EvidenceError):
                evidence.require_system_tls()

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
                evidence.journal_record(journal, {"sdk_commit": evidence.COMMIT, "production_api_version": "v2", "production_default_invocation": False, "plans": {"production": {"payload": PAYLOAD}, "development": {"payload": PAYLOAD}}})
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
            for key, value in (("initial_http_status", 201.0), ("duplicate_http_status", 200.0), ("https_posts_observed", 2.0)):
                bad = data | {"results": [data["results"][0] | {key: value}, data["results"][1]]}
                with self.assertRaises(evidence.EvidenceError): evidence.validate_receipt(bad)

    def test_verified_wheel_private_copy_survives_original_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "hookstride-0.2.0-py3-none-any.whl"
            with zipfile.ZipFile(path, "w") as archive: archive.writestr("hookstride/__init__.py", "VERIFIED = True\n")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with patch.dict(sys.modules, {}, clear=False), patch.object(evidence, "WHEEL_SHA256", digest):
                del sys.modules["hookstride"]
                with evidence.load_reviewed_wheel(path) as module:
                    copy = pathlib.Path(str(module.__file__).split(".whl/")[0] + ".whl")
                    self.assertNotEqual(copy, path)
                    self.assertEqual(copy.stat().st_mode & 0o777, 0o400)
                    path.write_bytes(b"changed caller file")
                    self.assertTrue(module.VERIFIED)
                    self.assertEqual(hashlib.sha256(copy.read_bytes()).hexdigest(), digest)
                self.assertFalse(copy.exists())

    def test_getpass_warning_never_enters_echo_fallback(self):
        def warning(_):
            warnings.warn("fixture echo fallback", evidence.getpass.GetPassWarning)
            self.fail("Echo fallback proceeded")
        with patch.object(evidence.sys.stdin, "isatty", return_value=True), patch.object(evidence.getpass, "getpass", side_effect=warning), self.assertRaises(evidence.EvidenceError):
            evidence.secret_prompt("fixture prompt")
        with patch.object(evidence.sys.stdin, "isatty", return_value=False), patch.object(evidence.getpass, "getpass") as prompt:
            with self.assertRaises(evidence.EvidenceError): evidence.secret_prompt("fixture prompt")
            prompt.assert_not_called()

    def test_canonical_uuid_required_in_evidence_only(self):
        with self.assertRaises(evidence.EvidenceError): evidence.funded_status(hookstride.SendResult({"id": "legacy-opaque", "status": "PENDING"}, True))
        self.assertEqual(evidence.funded_status(hookstride.SendResult({"id": EVENT_ID, "status": "PENDING"}, True)), (EVENT_ID, "pending"))

    def test_wrong_wheel_rejected_before_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "hookstride-0.2.0-py3-none-any.whl"; path.write_bytes(b"not reviewed")
            with self.assertRaises(evidence.EvidenceError):
                with evidence.load_reviewed_wheel(path): self.fail("Unexpected unverified wheel import")


if __name__ == "__main__": unittest.main()
