"""Loopback-only HTTPS receiver for the PHP SDK transport test."""

import json
import ssl
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Fixture(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        if (
            self.path != "/api/v1/events/"
            or self.headers.get("Authorization") != "Bearer fixture-key"
            or self.headers.get("Content-Type") != "application/json"
            or payload != {
                "endpoint": "destination-42",
                "event_type": "order.completed",
                "payload": {"amount": 250},
            }
        ):
            self.send_error(400)
            return
        key = self.headers.get("Idempotency-Key")
        if key == "redirect":
            self.send_response(307)
            self.send_header("Location", "/must-not-follow")
            self.end_headers()
            return
        if key != "order-42":
            self.send_error(400)
            return
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id":"event-42","status":"PENDING"}')


with HTTPServer(("127.0.0.1", 0), Fixture) as server:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(sys.argv[1], sys.argv[2])
    server.socket = context.wrap_socket(server.socket, server_side=True)
    Path(sys.argv[3]).write_text(str(server.server_port), encoding="ascii")
    server.serve_forever()
