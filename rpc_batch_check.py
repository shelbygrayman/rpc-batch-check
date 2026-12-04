"""Audit the IDs and envelopes in one saved JSON-RPC 2.0 batch exchange."""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path


def unique_members(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON object member: " + repr(key))
        obj[key] = value
    return obj


def reject_constant(value):
    raise ValueError("invalid JSON constant: " + value)


def read_json(path, *, allow_no_body=False):
    raw = Path(path).read_text(encoding="utf-8")
    if allow_no_body and not raw.strip(" \t\r\n"):
        return NO_BODY
    try:
        return json.loads(raw, object_pairs_hook=unique_members,
                          parse_float=Decimal, parse_constant=reject_constant)
    except (ValueError, ArithmeticError, RecursionError) as err:
        raise ValueError(f"{path}: {err}") from err


NO_BODY = object()


def supported_id(value):
    return value is None or type(value) in (int, str)


def index_calls(requests):
    if not isinstance(requests, list) or not requests:
        raise ValueError("expected a nonempty request array")
    calls = {}
    for i, call in enumerate(requests):
        if not isinstance(call, dict) or call.get("jsonrpc") != "2.0":
            raise ValueError(f"request[{i}]: expected a JSON-RPC 2.0 object")
        if not isinstance(call.get("method"), str):
            raise ValueError(f"request[{i}]: method must be a string")
        if "params" in call and not isinstance(call["params"], (dict, list)):
            raise ValueError(f"request[{i}]: params must be an object or array")
        if "id" not in call:
            continue
        key = call["id"]
        if not supported_id(key):
            raise ValueError(f"request[{i}]: use a string, integer literal, or null ID")
        if key in calls:
            raise ValueError(f"request[{i}]: ambiguous duplicate ID {key!r}")
        calls[key] = call["method"]
    return calls


def envelope_error(reply):
    if reply.get("jsonrpc") != "2.0":
        return "expected jsonrpc version 2.0"
    if ("result" in reply) == ("error" in reply):
        return "expected exactly one of result or error"
    if "error" in reply:
        error = reply["error"]
        if not isinstance(error, dict) or type(error.get("code")) is not int:
            return "expected an error object with an integer code"
        if not isinstance(error.get("message"), str):
            return "expected a string error message"
    return None


def audit(requests, responses):
    calls = index_calls(requests)
    findings = []
    rpc_errors = []
    seen = set()
    if responses is NO_BODY:
        replies = []
    elif isinstance(responses, list):
        replies = responses
        if not replies:
            findings.append({"kind": "empty_response_array"})
    else:
        replies = []
        findings.append({"kind": "expected_response_array"})

    for i, reply in enumerate(replies):
        if not isinstance(reply, dict) or "id" not in reply or not supported_id(reply["id"]):
            findings.append({"kind": "invalid_response_id", "response_index": i})
            continue
        key = reply["id"]
        location = {"id": key, "response_index": i}
        if key in calls:
            location["method"] = calls[key]
        else:
            findings.append({"kind": "unexpected_id", **location})
        if key in seen:
            findings.append({"kind": "duplicate_id", **location})
        seen.add(key)
        problem = envelope_error(reply)
        if problem:
            findings.append({"kind": "invalid_response", **location, "reason": problem})
        elif "error" in reply:
            rpc_errors.append({**location, "code": reply["error"]["code"]})

    for key, method in calls.items():
        if key not in seen:
            findings.append({"kind": "missing_id", "id": key, "method": method})
    return {"ok": not findings, "calls": len(calls),
            "notifications": len(requests) - len(calls), "replies": len(replies),
            "findings": findings, "rpc_errors": rpc_errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requests", help="JSON file containing one request batch")
    parser.add_argument("responses", help="corresponding response body (may be empty)")
    parser.add_argument("--fail-on-rpc-error", action="store_true",
                        help="also fail on well-formed error replies")
    args = parser.parse_args()
    try:
        report = audit(read_json(args.requests), read_json(args.responses, allow_no_body=True))
    except (ValueError, OSError) as err:
        print(f"Input error: {err}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(not report["ok"] or bool(args.fail_on_rpc_error and report["rpc_errors"]))


if __name__ == "__main__":
    sys.exit(main())
