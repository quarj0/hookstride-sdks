"""Loopback-only HTTPS receiver for the Ruby SDK transport test."""

import json
import ssl
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Fixture(BaseHTTPRequestHandler):
    requests = []
    expected = [
        ("/api/v1/events/", "order-42"),
        ("/api/v1/events/", "hold"),
        ("/api/v2/events/", "order-42"),
        ("/api/v2/events/", "hold"),
        ("/api/v2/events/", "capacity"),
        ("/api/v2/events/", "redirect"),
        ("/api/v2/events/", "assert-count"),
    ]
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.requests.append((self.path, "unexpected GET"))
        self.send_error(418)

    def do_POST(self):
        self.requests.append((self.path, self.headers.get("Idempotency-Key")))
        if self.requests != self.expected[:len(self.requests)]:
            self.send_error(418)
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        if (
            self.path not in ("/api/v1/events/", "/api/v2/events/")
            or self.headers.get("Authorization") != "Bearer fixture-key"
            or self.headers.get("Content-Type") != "application/json"
            or self.headers.get("X-Hookstride-Accept-Held-Events") != ("1" if self.path.startswith("/api/v2/") else None)
            or payload != {
                "endpoint": "destination-42",
                "event_type": "order.completed",
                "payload": {"amount": 250},
            }
        ):
            self.send_error(400)
            return
        key = self.headers.get("Idempotency-Key")
        if key == "capacity":
            self.send_response(429)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if key == "redirect":
            self.send_response(307)
            self.send_header("Location", "/must-not-follow")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if key not in {"order-42", "hold", "assert-count"}:
            self.send_error(400)
            return
        body = (b'{"id":"8ab23a05-0abe-4d01-956e-d97f6e0b62bd","status":"held_for_credits",'
                b'"credit_hold_expires_at":"2026-12-22T00:00:00Z"}') if key == "hold" else (
                    b'{"id":"event-42","status":"PENDING"}' if self.path.startswith("/api/v1/") else b'{"id":"58323a05-0abe-4d01-956e-d97f6e0b62bd","status":"pending"}')
        self.send_response(202 if key == "hold" else 201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


with HTTPServer(("127.0.0.1", 0), Fixture) as server:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(sys.argv[1], sys.argv[2])
    server.socket = context.wrap_socket(server.socket, server_side=True)
    Path(sys.argv[3]).write_text(str(server.server_port), encoding="ascii")
    server.serve_forever()
