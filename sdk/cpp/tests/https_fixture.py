"""Exercise the built SDK over verified loopback TLS; never call an outside host."""

import http.server
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path


def main() -> None:
    openssl, executable = sys.argv[1:]
    records: list[tuple] = []

    class Receiver(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            key = self.headers.get("Idempotency-Key")
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            records.append((self.path, self.headers.get("Authorization"), key,
                            self.headers.get("Content-Type"),
                            self.headers.get("X-Hookstride-Accept-Held-Events"), body))
            if key == "hold":
                code = 202 if sum(record[2] == "hold" for record in records) == 1 else 200
            elif key == "conflict":
                code = 409
            elif key == "capacity":
                code = 429
            elif key in ("v1-hold", "bad-deadline", "bad-calendar", "no-zone", "long-fraction", "expired-202"):
                code = 202
            elif key in ("new-held", "empty-status", "bad-id", "bad-status", "numeric-id", "numeric-status", "v1-accepted", "v1-limit", "v2-limit"):
                code = 201
            elif key == "redirect":
                code = 302
            else:
                code = 201 if len(records) == 1 else 200
            if key == "hold":
                response = (b'{"id":"8ab23a05-0abe-4d01-956e-d97f6e0b62bd","status":"held_for_credits",'
                            b'"credit_hold_expires_at":"2026-12-22T00:00:00Z"}')
            else:
                response = (
                    (b'{"id":"event","status":"PENDING"}' if self.path.startswith("/api/v1/") else
                     b'{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"pending"}')
                    if code in (200, 201) else b"private response"
                )
            if key in ("v1-hold", "bad-deadline", "bad-calendar", "no-zone", "long-fraction", "new-held", "expired-202", "empty-status"):
                status = "expired_for_credits" if key == "expired-202" else "held_for_credits"
                if key == "empty-status":
                    status = ""
                deadline = {"bad-deadline": "tomorrow", "bad-calendar": "2026-02-30T00:00:00Z",
                            "no-zone": "2026-12-22T00:00:00", "long-fraction": "2026-12-22T00:00:00.1234567890Z"}.get(key, "2026-12-22T00:00:00Z")
                response = json.dumps({"id": "8ab23a05-0abe-4d01-956e-d97f6e0b62bd", "status": status, "credit_hold_expires_at": deadline}).encode()
            if key in ("bad-id", "bad-status", "numeric-id", "numeric-status"):
                bad_id = "bad" if key == "bad-id" else 9223372036854775808 if key == "numeric-id" else "58323a05-0abe-4d01-956e-d97f6e0b62bd"
                bad_status = "PENDING" if key == "bad-status" else 9223372036854775808 if key == "numeric-status" else "pending"
                response = json.dumps({"id": bad_id, "status": bad_status}).encode()
            self.send_response(code)
            if code == 302:
                self.send_header("Location", "/must-not-follow")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def do_GET(self):
            # A 302 can rewrite POST to GET if accidental redirect following is enabled.
            records.append((self.path, self.headers.get("Authorization"), None, None, None))
            self.send_error(418)

        def log_message(self, *_args):
            pass

    with (
        tempfile.TemporaryDirectory() as folder,
        http.server.ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server,
    ):
        cert, key = Path(folder) / "certificate.pem", Path(folder) / "key.pem"
        subprocess.run(
            [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
             "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True,
        )
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
            subprocess.run([executable, f"https://127.0.0.1:{server.server_port}", str(cert)],
                           check=True, timeout=25, env=env)
        finally:
            server.shutdown()
            thread.join(timeout=2)

    expected = {
        "endpoint": "58323a05-0abe-4d01-956e-d97f6e0b62bd",
        "event_type": "payment.completed",
        "payload": {"amount": 250},
    }
    assert records == [
        ("/api/v2/events/", "Bearer test-api-key", idempotency, "application/json", "1", expected)
        for idempotency in (
            "payment-order-123", "payment-order-123", "hold", "hold", "conflict", "redirect", "capacity",
        )
    ] + [
        ("/api/v1/events/", "Bearer test-api-key", key, "application/json", None, expected)
        for key in ("v1-accepted", "v1-hold")
    ] + [
        ("/api/v2/events/", "Bearer test-api-key", key, "application/json", "1", expected)
        for key in ("bad-deadline", "bad-calendar", "no-zone", "long-fraction", "new-held", "expired-202", "empty-status",
                    "bad-id", "bad-status", "numeric-id", "numeric-status")
    ] + [
        (f"/api/{version}/events/", "Bearer test-api-key", f"{version}-limit", "application/json",
         flag, {**expected, "payload": "a" * (size - 2)})
        for version, size, flag in (("v1", 65536, None), ("v2", 262144, "1"))
    ], "HTTPS fixture received an unexpected request"


if __name__ == "__main__":
    main()
