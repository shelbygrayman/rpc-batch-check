"""Audit fixed-block eth_getLogs coverage across saved exchanges on one chain."""

import argparse
import json
import re
import sys

from rpc_batch_check import NO_BODY, audit, read_json


def block(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", value):
        raise ValueError("expected a canonical hex block number such as 0x0 or 0x10")
    return int(value, 16)


def filter_key(query):
    if set(query) - {"fromBlock", "toBlock", "address", "topics"}:
        raise ValueError("only fixed block ranges, address and topics are supported")

    def normalize(value, digits):
        options = value if isinstance(value, list) else [value]
        if not options or any(not isinstance(x, str) or
                              not re.fullmatch(r"0x[0-9a-fA-F]{%d}" % digits, x)
                              for x in options):
            raise ValueError("invalid address or topic in filter")
        return tuple(sorted({x.lower() for x in options}))

    address = query.get("address")
    topics = query.get("topics")
    if topics is None:
        topics = []
    if not isinstance(topics, list) or len(topics) > 4:
        raise ValueError("expected zero to four topic positions")
    return (None if address is None else normalize(address, 40),
            tuple(None if x is None else normalize(x, 64) for x in topics))


def summarize(ranges, first, last):
    """Measure inclusive intervals clipped to the requested window."""
    cursor = first
    gaps = []
    scanned = covered = 0
    for lo, hi in sorted(ranges):
        lo, hi = max(first, lo), min(last, hi)
        if lo > hi:
            continue
        scanned += hi - lo + 1
        if lo > cursor:
            gaps.append([hex(cursor), hex(lo - 1)])
        covered += max(0, hi - max(cursor, lo) + 1)
        cursor = max(cursor, hi + 1)
    if cursor <= last:
        gaps.append([hex(cursor), hex(last)])
    return {"complete": not gaps, "covered_blocks": covered,
            "missing_blocks": last - first + 1 - covered,
            "repeat_block_reads": scanned - covered, "gaps": gaps}


def coverage(exchanges, first, last):
    if first > last:
        raise ValueError("expected first block <= last block")
    ranges = []
    filter_seen = None
    success = errors = missing = 0
    for number, (requests, responses) in enumerate(exchanges, 1):
        if isinstance(requests, dict):
            requests = [requests]
            if responses is not NO_BODY:
                if not isinstance(responses, dict):
                    raise ValueError(f"exchange {number}: single call requires a single reply")
                responses = [responses]
        report = audit(requests, responses)
        for finding in report["findings"]:
            if finding["kind"] != "missing_id":
                raise ValueError(f"exchange {number}: {finding['kind']}")
        replies = {} if responses is NO_BODY else {r["id"]: r for r in responses}
        for call in requests:
            if call["method"] != "eth_getLogs" or "id" not in call:
                continue
            params = call.get("params")
            if not isinstance(params, list) or len(params) != 1 or not isinstance(params[0], dict):
                raise ValueError("eth_getLogs expects one filter object")
            query = params[0]
            lo, hi = block(query.get("fromBlock")), block(query.get("toBlock"))
            if lo > hi:
                raise ValueError("eth_getLogs has a reversed block range")
            key = filter_key(query)
            if filter_seen is not None and key != filter_seen:
                raise ValueError("mixed log filters: supply captures for one stream")
            filter_seen = key
            reply = replies.get(call["id"])
            if reply is None:
                missing += 1
            elif "error" in reply:
                errors += 1
            else:
                logs = reply["result"]
                if not isinstance(logs, list) or any(not isinstance(log, dict) for log in logs):
                    raise ValueError("eth_getLogs result must be an array of objects")
                ranges.append((lo, hi))
                success += 1
    return {"from": hex(first), "to": hex(last), "successful_calls": success,
            "error_calls": errors, "missing_replies": missing, **summarize(ranges, first, last)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", help="first expected block (hex, inclusive)")
    parser.add_argument("last", help="last expected block (hex, inclusive)")
    parser.add_argument("--exchange", metavar=("REQUESTS", "RESPONSES"), nargs=2,
                        action="append", required=True, help="repeat for each saved HTTP exchange")
    args = parser.parse_args()
    try:
        exchanges = ((read_json(req), read_json(res, allow_no_body=True)) for req, res in args.exchange)
        result = coverage(exchanges, block(args.first), block(args.last))
    except (ValueError, OSError) as err:
        print(f"Input error: {err}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return int(not result["complete"])


if __name__ == "__main__":
    sys.exit(main())
