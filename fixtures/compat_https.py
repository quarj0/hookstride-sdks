"""Real, certificate-verified HTTPS wire smoke for the installed SDKs."""
import json
import os
import pathlib
import ssl
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PYTHON = r"""
from hookstride import Hookstride, HookstrideError
import sys
origin = sys.argv[1]
for version in ("v1", "v2"):
    client = Hookstride("fixture-key", base_url=origin, api_version=version)
    def send(key, payload=None):
        return client.send_event(endpoint="fixture", event_type="compat.test",
                                 payload={"x":1} if payload is None else payload,
                                 idempotency_key=key)
    assert send("same").created
    assert not send("same").created
    for key, status in (("rate", 429), ("redirect", 307)):
        try:
            send(key)
            raise AssertionError("accepted rejected request")
        except HookstrideError as exc:
            assert exc.status == status
    if version == "v2":
        held = send("hold")
        assert held.created and held.event["status"] == "held_for_credits"
        assert held.event["credit_hold_expires_at"] == "2026-12-22T00:00:00Z"
        assert not send("hold").created
    else:
        try:
            send("hold")
            raise AssertionError("accepted v1 held receipt")
        except HookstrideError as exc:
            assert exc.status == 202
    try:
        send("malformed")
        raise AssertionError("accepted malformed receipt")
    except ValueError:
        pass
    if version == "v2":
        for key in ("not_uuid", "unknown_state"):
            try:
                send(key)
                raise AssertionError("accepted invalid v2 receipt")
            except ValueError:
                pass
    cap = 64 * 1024 if version == "v1" else 256 * 1024
    assert send("cap", "é" * ((cap - 2) // 2)).created
    try:
        send("oversized", "é" * ((cap - 2) // 2) + "x")
        raise AssertionError("accepted oversized payload")
    except ValueError:
        pass
"""

NODE = r"""
import assert from "node:assert/strict";
const {Hookstride, HookstrideError} = await import(process.argv[1]);
const origin = process.argv[2];
for (const apiVersion of ["v1", "v2"]) {
  const client = new Hookstride({apiKey:"fixture-key", baseUrl:origin, apiVersion});
  const send = (key, payload={x:1}) => client.sendEvent({endpoint:"fixture",eventType:"compat.test",payload,idempotencyKey:key});
  assert.equal((await send("same")).created, true);
  assert.equal((await send("same")).created, false);
  await assert.rejects(send("rate"), e => e instanceof HookstrideError && e.status === 429);
  // Native fetch rejects redirects before returning a response. No second POST.
  await assert.rejects(send("redirect"));
  if (apiVersion === "v2") {
    const held = await send("hold");
    assert.equal(held.created,true);
    assert.equal(held.event.status,"held_for_credits");
    assert.equal(held.event.credit_hold_expires_at,"2026-12-22T00:00:00Z");
    assert.equal((await send("hold")).created,false);
  } else {
    await assert.rejects(send("hold"), e => e instanceof HookstrideError && e.status === 202);
  }
  await assert.rejects(send("malformed"), TypeError);
  if (apiVersion === "v2") {
    await assert.rejects(send("not_uuid"), TypeError);
    await assert.rejects(send("unknown_state"), TypeError);
  }
  const cap = (apiVersion === "v1" ? 64 : 256) * 1024;
  assert.equal((await send("cap","é".repeat((cap-2)/2))).created,true);
  await assert.rejects(send("oversized","é".repeat((cap-2)/2)+"x"), TypeError);
}
"""


def main():
    runtime = sys.argv[1]
    seen = []
    failures = []
    held_receipt = {"id": "9e2f00b1-a3c4-4e44-a431-e0de7bc73a11", "status": "held_for_credits",
                    "credit_hold_expires_at": "2026-12-22T00:00:00Z"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                version = self.path.split("/")[2]
                assert self.path == f"/api/{version}/events/" and version in ("v1", "v2")
                assert self.headers.get("Authorization") == "Bearer fixture-key"
                assert self.headers.get("X-Hookstride-Accept-Held-Events") == ("1" if version == "v2" else None)
                key = self.headers.get("Idempotency-Key")
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert body["endpoint"] == "fixture" and body["event_type"] == "compat.test"
                assert key in ("same", "rate", "redirect", "hold", "malformed", "cap", "not_uuid", "unknown_state")
                old = (version, key) in seen
                seen.append((version, key))
                response = {"id": "a328550e-48eb-4116-8cf4-09dfafd2657d", "status": "pending"}
                code = 200 if old else 201
                if key == "rate":
                    code = 429
                elif key == "redirect":
                    code = 307
                elif key == "hold":
                    code = 200 if old else 202
                    response = held_receipt
                elif key == "malformed":
                    code = 200
                    response = {"id": "", "status": "pending"}
                elif key in ("not_uuid", "unknown_state"):
                    code = 200
                    if key == "not_uuid":
                        response["id"] = "not-an-event"
                    else:
                        response["status"] = "unknown"
                elif key == "cap":
                    cap = (64 if version == "v1" else 256) * 1024
                    assert len(json.dumps(body["payload"], ensure_ascii=False).encode()) == cap
                else:
                    assert body["payload"] == {"x": 1}
                self.send_response(code)
                if key == "redirect":
                    self.send_header("Location", "/must-not-follow")
                raw = json.dumps(response).encode()
            except Exception as exc:
                failures.append(type(exc).__name__)
                self.send_response(500)
                raw = b"{}"
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with tempfile.TemporaryDirectory() as temp:
        cert = pathlib.Path(temp) / "cert.pem"
        key = pathlib.Path(temp) / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"https://127.0.0.1:{server.server_port}"
        env = {k: v for k, v in os.environ.items() if k.lower() not in
               ("http_proxy", "https_proxy", "all_proxy", "node_use_env_proxy")}
        env["NO_PROXY"] = "127.0.0.1"
        env["SSL_CERT_FILE"] = str(cert)
        env["NODE_EXTRA_CA_CERTS"] = str(cert)
        command = ([sys.executable, "-c", PYTHON, origin] if runtime == "python" else
                   ["node", "--input-type=module", "-e", NODE,
                    pathlib.Path(sys.argv[2]).resolve().as_uri(), origin])
        try:
            subprocess.run(command, env=env, check=True, timeout=45)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
        expected = [("v1", x) for x in ("same", "same", "rate", "redirect", "hold", "malformed", "cap")]
        expected += [("v2", x) for x in ("same", "same", "rate", "redirect", "hold", "hold", "malformed", "not_uuid", "unknown_state", "cap")]
        assert not failures, failures
        assert seen == expected, seen
        print(f"{runtime}: verified {len(seen)} exact real TLS POSTs; no fallback, redirect or implicit resend")


if __name__ == "__main__":
    main()
