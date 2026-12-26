#!/usr/bin/env python3
"""Owner-local test only: create sanitized evidence using the reviewed SDK wheel.

No registry publishing, release creation, customer payloads, or credential output.
Network calls occur only after explicit confirmation of two owned, disposable
receiver destinations; no retries after an uncertain result.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import getpass
import hashlib
import importlib
import json
import os
import pathlib
import re
import ssl
import sys
import tempfile
import warnings
import uuid

COMMIT = "87c16f5c9aab39622cbb3b44f1ae0810c4ed0d21"
VALIDATION_RUN = 51978847150
BUILD_RUN = 51979072097
WHEEL_SHA256 = "8690b69fce797bc92bcf7f749f0c6560797d1ef1ff73c8dee425f9c7645bd144"
VERSION = "0.2.0"
EVENT_TYPE = "hookstride.sdk.release_acceptance"
ORIGINS = {"production": ("https://api.hookstride.com", "v2"), "development": ("https://api-dev.hookstride.com", "v2")}
SDK_DEFAULT_PRODUCTION_VERSION = "v2"  # exact currently reviewed wheel, not a deployment claim


def selected_origin(environment, production_version):
    require(production_version in ("v1", "v2"), "Choose an explicit reviewed production API version.")
    origin, version = ORIGINS[environment]
    return origin, production_version if environment == "production" else version
FUNDED_STATES = {"pending", "delivering", "delivered", "failed"}


class EvidenceError(Exception):
    """Never include a raw upstream response, secret, ID or body."""


def require(condition, message):
    if not condition:
        raise EvidenceError(message)


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


@contextlib.contextmanager
def load_reviewed_wheel(path):
    path = pathlib.Path(path)
    require(path.name == "hookstride-0.2.0-py3-none-any.whl", "Use the exact reviewed Python 0.2.0 wheel from owner validation run 51979072097.")
    # Hash the bounded bytes once; import a private read-only copy of those
    # exact verified bytes, never the caller's mutable path after verification.
    limit = 4 * 1024 * 1024
    with path.open("rb") as original:
        verified_bytes = original.read(limit + 1)
    require(0 < len(verified_bytes) <= limit and sha256(verified_bytes) == WHEEL_SHA256,
            "Reviewed wheel SHA-256 does not match; no request was sent.")
    require("hookstride" not in sys.modules, "Start a fresh Python process; do not preload an SDK.")
    with tempfile.TemporaryDirectory(prefix="hookstride-reviewed-sdk-") as directory:
        copy = pathlib.Path(directory) / path.name
        fd = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "wb") as file:
            file.write(verified_bytes); file.flush(); os.fsync(file.fileno())
        sys.path.insert(0, str(copy))
        try:
            module = importlib.import_module("hookstride")
            require(str(module.__file__).startswith(str(copy) + os.sep), "SDK did not load from the exact verified wheel.")
            yield module
        finally:
            sys.path.remove(str(copy))
            sys.modules.pop("hookstride", None)


def owned_destination(value):
    try:
        parsed = uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise argparse.ArgumentTypeError("Destination must be its canonical UUID.") from None
    if str(parsed) != value:
        raise argparse.ArgumentTypeError("Destination must be its canonical lowercase UUID.")
    return value


def open_private_new(path):
    # No reuse, symlink overwrite, or replacing an existing evidence/journal.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    # Durably persist the directory entry before any live send. A file fsync
    # alone cannot guarantee that a newly created journal survives power loss.
    try:
        parent_fd = os.open(pathlib.Path(path).parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "w", encoding="utf-8")


def journal_record(journal, item):
    journal.write(json.dumps(item, separators=(",", ":"), ensure_ascii=True) + "\n")
    journal.flush()
    os.fsync(journal.fileno())


@contextlib.contextmanager
def observe_sdk_transport(sdk):
    """Observe actual standard-library HTTPS, without changing URL/TLS/retries.

    The subclass delegates every request/connect/response to the exact SDK
    transport. Only method/path, TLS validation and HTTP status are retained;
    Authorization, idempotency keys, request/response body are not captured.
    """
    original = sdk.HTTPSConnection
    requests = []

    class ObservedConnection(original):
        def request(self, method, url, *args, **kwargs):
            entry = {"method": method, "path": url, "tls": None, "http_status": None}
            requests.append(entry)
            self._evidence_entry = entry
            return super().request(method, url, *args, **kwargs)

        def connect(self):
            require(self._tunnel_host is None and self._context.check_hostname and self._context.verify_mode == ssl.CERT_REQUIRED,
                    "The SDK TLS verifier is not in its required secure mode.")
            super().connect()
            require(self.sock is not None and self.sock.getpeercert(), "No verified HTTPS peer certificate.")
            tls = self.sock.version()
            require(tls in ("TLSv1.2", "TLSv1.3"), "Unsupported TLS protocol.")
            self._evidence_entry["tls"] = tls

        def getresponse(self):
            response = super().getresponse()
            self._evidence_entry["http_status"] = response.status
            return response

    sdk.HTTPSConnection = ObservedConnection
    try:
        yield requests
    finally:
        sdk.HTTPSConnection = original


def funded_status(result):
    event = getattr(result, "event", None)
    require(isinstance(event, dict) and isinstance(event.get("id"), str) and event["id"] and
            isinstance(event.get("status"), str) and event["status"].lower() in FUNDED_STATES,
            "The event did not receive a funded acceptance receipt. Stop and inspect your private journal.")
    try:
        canonical = str(uuid.UUID(event["id"])) == event["id"]
    except ValueError:
        canonical = False
    require(canonical, "Acceptance evidence did not include a canonical event UUID; stop and reconcile.")
    return event["id"], event["status"].lower()


def run_pair(sdk, environment, api_key, destination, idempotency_key, payload, journal, production_version=SDK_DEFAULT_PRODUCTION_VERSION, production_default_invocation=False):
    origin, version = selected_origin(environment, production_version)
    if environment == "production" and production_default_invocation:
        require(version == SDK_DEFAULT_PRODUCTION_VERSION, "Default witness must use the pinned production default.")
        client = sdk.Hookstride(api_key, base_url=origin)
    else:
        client = sdk.Hookstride(api_key, base_url=origin, api_version=version)
    started_at = now()
    with observe_sdk_transport(sdk) as requests:
        journal_record(journal, {"phase": "before_first", "environment": environment, "at": started_at})
        first = client.send_event(endpoint=destination, event_type=EVENT_TYPE, payload=payload, idempotency_key=idempotency_key)
        event_id, initial_state = funded_status(first)
        require(first.created is True and len(requests) == 1 and requests[0] == {
            "method": "POST", "path": f"/api/{version}/events/", "tls": requests[0]["tls"], "http_status": 201,
        } and requests[0]["tls"] in ("TLSv1.2", "TLSv1.3"),
            "First request was not exactly one verified HTTPS HTTP 201. Stop; do not resubmit.")
        journal_record(journal, {"phase": "first_verified", "environment": environment, "event_id": event_id, "at": now()})
        # The only deliberate second request verifies duplicate semantics with
        # precisely the original key/endpoint/event/data, after a proven 201.
        journal_record(journal, {"phase": "before_duplicate", "environment": environment, "at": now()})
        duplicate = client.send_event(endpoint=destination, event_type=EVENT_TYPE, payload=payload, idempotency_key=idempotency_key)
        duplicate_id, duplicate_state = funded_status(duplicate)
        require(duplicate.created is False and duplicate_id == event_id and len(requests) == 2 and requests[1] == {
            "method": "POST", "path": f"/api/{version}/events/", "tls": requests[1]["tls"], "http_status": 200,
        } and requests[1]["tls"] in ("TLSv1.2", "TLSv1.3"),
            "Duplicate did not return precisely the original accepted receipt. Stop and reconcile.")
        journal_record(journal, {"phase": "duplicate_verified", "environment": environment, "event_id": event_id, "at": now()})
    return {"environment": environment, "api_origin": origin, "api_version": version,
            "initial_http_status": 201, "duplicate_http_status": 200, "initial_state": initial_state,
            "duplicate_state": duplicate_state, "same_event_id": True, "same_idempotency_key_and_data": True,
            "event_id_sha256": sha256(event_id.encode()), "https_posts_observed": len(requests),
            "tls_protocols": sorted({entry["tls"] for entry in requests}), "started_at": started_at,
            "finished_at": now(), "signed_receiver_proof": None}


def valid_timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        return dt.datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def validate_receipt(value):
    require(type(value) is dict and set(value) == {"schema", "sdk_commit", "sdk_version", "sdk_wheel_sha256", "sdk_validation_run", "owner_validation_run", "generated_at", "results", "no_automatic_retries", "no_replay", "production_api_version", "sdk_default_production_api_version", "production_witness_matches_sdk_default", "production_default_invocation"}, "Unexpected receipt fields.")
    require(value["schema"] == "hookstride-sdk-live-acceptance-v2" and value["sdk_commit"] == COMMIT and
            value["sdk_version"] == VERSION and value["sdk_wheel_sha256"] == WHEEL_SHA256 and
            type(value["sdk_validation_run"]) is int and value["sdk_validation_run"] == VALIDATION_RUN and
            type(value["owner_validation_run"]) is int and value["owner_validation_run"] == BUILD_RUN and
            value["no_automatic_retries"] is True and value["no_replay"] is True and valid_timestamp(value["generated_at"]), "Wrong reviewed release receipt identity.")
    production_version = value["production_api_version"]
    require(production_version in ("v1", "v2") and value["sdk_default_production_api_version"] == SDK_DEFAULT_PRODUCTION_VERSION and
            value["production_witness_matches_sdk_default"] is (production_version == SDK_DEFAULT_PRODUCTION_VERSION) and
            type(value["production_default_invocation"]) is bool and
            (not value["production_default_invocation"] or production_version == SDK_DEFAULT_PRODUCTION_VERSION),
            "Production witness/default SDK relationship is invalid.")
    require(type(value["results"]) is list and len(value["results"]) == 2, "Expected two environment results.")
    seen = set()
    for result in value["results"]:
        require(type(result) is dict and set(result) == {"environment", "api_origin", "api_version", "initial_http_status", "duplicate_http_status", "initial_state", "duplicate_state", "same_event_id", "same_idempotency_key_and_data", "event_id_sha256", "https_posts_observed", "tls_protocols", "started_at", "finished_at", "signed_receiver_proof"}, "Unexpected environment receipt fields.")
        env = result["environment"]
        require(type(env) is str and env in ORIGINS and env not in seen, "Invalid or duplicate environment receipt.")
        seen.add(env)
        require((result["api_origin"], result["api_version"]) == selected_origin(env, production_version) and type(result["initial_http_status"]) is int and result["initial_http_status"] == 201 and
                type(result["duplicate_http_status"]) is int and result["duplicate_http_status"] == 200 and type(result["initial_state"]) is str and result["initial_state"] in FUNDED_STATES and
                type(result["duplicate_state"]) is str and result["duplicate_state"] in FUNDED_STATES and result["same_event_id"] is True and
                result["same_idempotency_key_and_data"] is True and type(result["event_id_sha256"]) is str and
                re.fullmatch(r"[0-9a-f]{64}", result["event_id_sha256"]) and type(result["https_posts_observed"]) is int and result["https_posts_observed"] == 2 and
                type(result["tls_protocols"]) is list and 1 <= len(result["tls_protocols"]) <= 2 and
                all(p in ("TLSv1.2", "TLSv1.3") for p in result["tls_protocols"]) and
                valid_timestamp(result["started_at"]) and valid_timestamp(result["finished_at"]) and
                dt.datetime.fromisoformat(result["started_at"]) <= dt.datetime.fromisoformat(result["finished_at"]), "Invalid acceptance evidence.")
        proof = result["signed_receiver_proof"]
        require(proof is None or (type(proof) is dict and set(proof) == {"verified", "verified_at", "same_event_and_synthetic_payload"} and
                proof["verified"] is True and valid_timestamp(proof["verified_at"]) and proof["same_event_and_synthetic_payload"] is True), "Unexpected receiver evidence.")
    return value


def run_plans(sdk, keys, plans, journal_path, production_version=SDK_DEFAULT_PRODUCTION_VERSION, production_default_invocation=False):
    with open_private_new(journal_path) as journal:
        journal_record(journal, {"sdk_commit": COMMIT, "production_api_version": production_version, "production_default_invocation": production_default_invocation, "created_at": now(), "plans": plans})
        return [run_pair(sdk, env, keys[env], plans[env]["destination"], plans[env]["idempotency_key"], plans[env]["payload"], journal, production_version, production_default_invocation) for env in ORIGINS]


def require_system_tls():
    # Python isolated mode does not ignore OpenSSL ambient trust overrides.
    # A local synthetic CA must never become live canonical TLS evidence.
    require(not any(os.environ.get(var) for var in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")),
            "Use a fresh terminal with system TLS trust and no CA, proxy or TLS key logging overrides.")


def write_receipt(path, value):
    body = (json.dumps(validate_receipt(value), indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode()
    require(0 < len(body) <= 64 * 1024, "Evidence receipt exceeds the permitted size.")
    with open_private_new(path) as file:
        file.write(body.decode("ascii")); file.flush(); os.fsync(file.fileno())
    print("Sanitized acceptance evidence SHA256:", sha256(body))


def read_private_json(path, limit):
    with pathlib.Path(path).open("rb") as file:
        data = file.read(limit + 1)
    require(len(data) <= limit, "Local evidence input exceeds the permitted size.")
    return json.loads(data)


def verify_receiver(sdk, receipt, journal_path, environment, capture_path, signing_secret):
    """Offline optional proof from owner's real receiver: never upload raw capture."""
    import base64
    with pathlib.Path(journal_path).open("rb") as journal_file:
        journal_data = journal_file.read(32 * 1024 + 1)
    require(len(journal_data) <= 32 * 1024, "Private journal is oversized.")
    entries = [json.loads(line) for line in journal_data.splitlines()]
    require(entries and entries[0].get("sdk_commit") == COMMIT and entries[0].get("production_api_version") == receipt["production_api_version"] and
            entries[0].get("production_default_invocation", False) is receipt["production_default_invocation"],
            "Journal does not match the exact SDK commit and chosen production API version.")
    accepted = [entry for entry in entries if entry.get("phase") == "duplicate_verified" and entry.get("environment") == environment]
    require(len(accepted) == 1, "No verified duplicate receipt for this environment in the private journal.")
    event_id = accepted[0]["event_id"]
    payload = entries[0]["plans"][environment]["payload"]
    capture = read_private_json(capture_path, 1024 * 1024)
    require(type(capture) is dict and set(capture) == {"body_base64", "timestamp", "signature", "webhook_id"},
            "Expected the original receiver capture with body_base64, timestamp, signature and webhook_id.")
    raw = base64.b64decode(capture["body_base64"], validate=True)
    verified = sdk.verify_delivery(body=raw, timestamp=capture["timestamp"], signature=capture["signature"],
                                   webhook_id=capture["webhook_id"], signing_secret=signing_secret)
    require(verified is not None and verified["id"] == event_id and verified["type"] == EVENT_TYPE and verified["data"] == payload,
            "Receiver signature, event identity, payload or freshness could not be verified.")
    matches = [item for item in receipt["results"] if item["environment"] == environment]
    require(len(matches) == 1 and matches[0]["event_id_sha256"] == sha256(event_id.encode()), "Sanitized receipt and private journal do not match.")
    matches[0]["signed_receiver_proof"] = {"verified": True, "verified_at": now(), "same_event_and_synthetic_payload": True}
    return receipt


def secret_prompt(label):
    require(sys.stdin.isatty(), "Use a local interactive terminal for secrets; never paste credentials into chat or command arguments.")
    # getpass issues GetPassWarning before its echoing fallback. Abort rather
    # than ever permit a project key or signing secret to be echoed.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(label)
        except getpass.GetPassWarning:
            raise EvidenceError("Secure hidden terminal input unavailable; no credential was accepted.") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=pathlib.Path)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run", help="Send exactly one new synthetic test event and its deliberate duplicate per environment")
    run.add_argument("--production-api-version", choices=("v1", "v2"), default=None,
                     help="Explicit compatibility selector. Omit to exercise the pinned SDK default without an API-version override.")
    run.add_argument("--production-destination", required=True, type=owned_destination)
    run.add_argument("--development-destination", required=True, type=owned_destination)
    run.add_argument("--journal", required=True, type=pathlib.Path)
    run.add_argument("--receipt", required=True, type=pathlib.Path)
    run.add_argument("--confirm-owned-test-receivers", action="store_true", required=True)
    receiver = sub.add_parser("verify-receiver", help="Offline verify original signed capture and write a new sanitized evidence file")
    receiver.add_argument("--environment", required=True, choices=ORIGINS)
    receiver.add_argument("--journal", required=True, type=pathlib.Path)
    receiver.add_argument("--receipt", required=True, type=pathlib.Path)
    receiver.add_argument("--capture", required=True, type=pathlib.Path)
    receiver.add_argument("--output", required=True, type=pathlib.Path)
    args = parser.parse_args()
    try:
        with load_reviewed_wheel(args.wheel) as sdk:
            if args.action == "verify-receiver":
                receipt = validate_receipt(read_private_json(args.receipt, 64 * 1024))
                secret = secret_prompt("Receiver signing secret (local; never echoed): ")
                write_receipt(args.output, verify_receiver(sdk, receipt, args.journal, args.environment, args.capture, secret))
                return 0
            require_system_tls()
            require(args.journal.resolve() != args.receipt.resolve() and not args.journal.exists() and not args.receipt.exists(),
                    "Use new separate journal and receipt paths. Never repeat an uncertain test with a new key.")
            require(args.production_destination != args.development_destination, "Select separate disposable receivers for production and development.")
            # Only explicit owned-project credentials are used. The script never
            # registers a destination, creates a new project, changes billing or replays.
            print("This test may consume one credit per accepted synthetic event in a dedicated funded test project. It sends exactly two new events total and one deliberate duplicate of each; it never retries an uncertain request.")
            keys = {env: os.environ.get(f"HOOKSTRIDE_{env.upper()}_API_KEY") or secret_prompt(f"{env} project delivery API key (local; never echoed): ") for env in ORIGINS}
            require(all(keys.values()) and keys["production"] != keys["development"], "Separate scoped project API keys are required.")
            plans = {env: {"destination": getattr(args, env + "_destination"), "idempotency_key": "sdk-release-evidence:" + uuid.uuid4().hex,
                           "payload": {"sdk_acceptance": True, "nonce": uuid.uuid4().hex}} for env in ORIGINS}
            production_default_invocation = args.production_api_version is None
            production_version = args.production_api_version or SDK_DEFAULT_PRODUCTION_VERSION
            results = run_plans(sdk, keys, plans, args.journal, production_version, production_default_invocation)
            write_receipt(args.receipt, {"schema": "hookstride-sdk-live-acceptance-v2", "sdk_commit": COMMIT, "sdk_version": VERSION,
                "sdk_wheel_sha256": WHEEL_SHA256, "sdk_validation_run": VALIDATION_RUN, "owner_validation_run": BUILD_RUN,
                "generated_at": now(), "results": results, "no_automatic_retries": True, "no_replay": True,
                "production_api_version": production_version, "sdk_default_production_api_version": SDK_DEFAULT_PRODUCTION_VERSION,
                "production_witness_matches_sdk_default": production_version == SDK_DEFAULT_PRODUCTION_VERSION,
                "production_default_invocation": production_default_invocation})
            return 0
    except EvidenceError as error:
        print(str(error), file=sys.stderr)
    except (Exception, KeyboardInterrupt):
        # Never expose an exception that might contain a secret, endpoint,
        # receiver body or local identifiers. Reconcile with the local journal.
        print("Evidence could not be completed. Do not blindly rerun: inspect the private journal and reconcile any uncertain submission with the same key and unchanged data.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
