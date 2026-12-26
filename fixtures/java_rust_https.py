"""Real loopback HTTPS contract for Java packaged consumer and Rust SDK.

Temporary non-production CA; no TLS verification disabling or real keys.
Exact server trace proves a single requested POST and no redirect/fallback.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading

EVENT = "12345678-1234-4234-8234-123456789abc"
HELD = "abcdefab-1234-4234-8234-123456789abc"
DEADLINE = "2026-12-22T00:00:00Z"


def openssl(*args):
    subprocess.run(["openssl", *args], check=True, capture_output=True, timeout=20)


def main():
    runtime = sys.argv[1]
    seen = []
    failures = []

    class Handler(BaseHTTPRequestHandler):
        # Match a real HTTP/1.1 API: all responses are correctly framed with
        # Content-Length, and a completed response need not close the TLS socket.
        # JDK 25's previous run failed after an HTTP/1.0 close following 307.
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                version = self.path.split("/")[2]
                assert self.path == f"/api/{version}/events/" and version in ("v1", "v2")
                assert self.headers.get("Authorization") == "Bearer fixture-key"
                assert self.headers.get("X-Hookstride-Accept-Held-Events") == ("1" if version == "v2" else None)
                assert self.headers.get("Content-Type") == "application/json"
                ident = self.headers.get("Idempotency-Key")
                assert ident in ("same", "rate", "redirect", "hold", "malformed", "cap", "bad-id", "bad-status", "bad-deadline")
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert body["endpoint"] == "fixture" and body["event_type"] == "compat.test"
                if ident == "cap":
                    cap = (64 if version == "v1" else 256) * 1024
                    assert len(json.dumps(body["payload"], ensure_ascii=False).encode()) == cap
                else:
                    assert body["payload"] == {"x": 1}
                old = (version, ident) in seen
                seen.append((version, ident))
                code = 200 if old else 201
                # Intentionally retain legacy v1 non-UUID ID and upper-case status.
                receipt = {"id": EVENT if version == "v2" else "legacy-event",
                           "status": "pending" if version == "v2" else "PENDING"}
                if ident == "rate":
                    code = 429
                elif ident == "redirect":
                    code = 307
                elif ident in ("hold", "bad-deadline"):
                    code = 200 if old else 202
                    receipt = {"id": HELD, "status": "held_for_credits",
                               "credit_hold_expires_at": DEADLINE if ident == "hold" else "2026-02-30T00:00:00Z"}
                elif ident == "malformed":
                    code, receipt = 200, {"id": "", "status": "pending"}
                elif ident == "bad-id":
                    code, receipt = 200, {"id": "not-a-uuid", "status": "pending"}
                elif ident == "bad-status":
                    code, receipt = 200, {"id": EVENT, "status": "PENDING"}
                raw = json.dumps(receipt).encode()
                self.send_response(code)
                if ident == "redirect":
                    self.send_header("Location", "/api/v1/events/")
            except Exception as exc:
                failures.append(type(exc).__name__)
                raw = b"{}"
                self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        ca, ca_key = directory / "ca.pem", directory / "ca.key"
        leaf, leaf_key, csr = directory / "leaf.pem", directory / "leaf.key", directory / "leaf.csr"
        extensions = directory / "leaf.ext"
        extensions.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n")
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                "/CN=Hookstride Synthetic Root", "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", str(ca_key), "-out", str(ca))
        openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
                "-keyout", str(leaf_key), "-out", str(csr))
        openssl("x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
                "-CAcreateserial", "-days", "1", "-extfile", str(extensions), "-out", str(leaf))
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(leaf, leaf_key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"https://127.0.0.1:{server.server_port}"
        env = {k: v for k, v in os.environ.items() if k.lower() not in (
            "http_proxy", "https_proxy", "all_proxy", "java_tool_options", "_java_options", "jdk_java_options",
            "ssl_cert_file", "ssl_cert_dir",
        )}
        env["NO_PROXY"] = "127.0.0.1"
        try:
            if runtime == "java":
                store = directory / "fixture.p12"
                subprocess.run(["keytool", "-importcert", "-noprompt", "-alias", "fixture",
                                "-file", str(ca), "-keystore", str(store), "-storetype", "PKCS12",
                                "-storepass", "fixture-only"], check=True, capture_output=True, timeout=20)
                subprocess.run(["java", "-Djavax.net.ssl.trustStore=" + str(store),
                                "-Djavax.net.ssl.trustStorePassword=fixture-only",
                                "-Djavax.net.ssl.trustStoreType=PKCS12",
                                "-cp", sys.argv[2], "CompatibilitySmoke", origin],
                               env=env, check=True, timeout=90)
            elif runtime == "rust":
                env["HOOKSTRIDE_NATIVE_TEST_ORIGIN"] = origin
                env["HOOKSTRIDE_NATIVE_TEST_CA"] = str(ca)
                subprocess.run(["cargo", "test", "--manifest-path", sys.argv[2], "--lib",
                                "tests::native_https_wire_compatibility", "--", "--exact", "--nocapture"],
                               env=env, check=True, timeout=240)
            else:
                raise ValueError("Expected java or rust")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            # Test-only event labels and request count, never credentials/body.
            print("Failed native fixture trace:", seen, "handler failures:", failures, flush=True)
            raise
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
        expected = [("v1", x) for x in ("same", "same", "rate", "redirect", "hold", "malformed", "cap")]
        expected += [("v2", x) for x in ("same", "same", "rate", "redirect", "hold", "hold",
                                        "bad-id", "bad-status", "bad-deadline", "malformed", "cap")]
        assert not failures, failures
        assert seen == expected, seen
        print(f"{runtime}: verified {len(seen)} exact real TLS POSTs; no fallback, redirect or implicit resend")


if __name__ == "__main__":
    main()
