"""Exhaustive four-ID comparison plus end-to-end timings on synthetic batches."""

import itertools
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from rpc_batch_check import audit

ROOT = Path(__file__).resolve().parent


def request(key):
    return {"jsonrpc": "2.0", "id": key, "method": "eth_blockNumber", "params": []}


def response(key):
    return {"jsonrpc": "2.0", "id": key, "result": "0x1234"}


def correctness():
    ids = (1, 2, 3, 4)
    valid = set(itertools.permutations(ids))
    requests = list(map(request, ids))
    totals = {name: {"valid_accepted": 0, "invalid_rejected": 0}
              for name in ["count_only", "same_position", "rpc_batch_check"]}
    for sequence in itertools.product(ids, repeat=len(ids)):
        expected = sequence in valid
        report = audit(requests, list(map(response, sequence)))
        decisions = [len(sequence) == len(ids), sequence == ids, report["ok"]]
        for counts, accepted in zip(totals.values(), decisions):
            if expected and accepted:
                counts["valid_accepted"] += 1
            elif not expected and not accepted:
                counts["invalid_rejected"] += 1
    if totals["rpc_batch_check"] != {"valid_accepted": 24, "invalid_rejected": 232}:
        raise RuntimeError("four-ID conformance check failed")
    return totals


def timings(size, folder, samples):
    requests = folder / "requests.json"
    replies = folder / "replies.json"
    requests.write_text(json.dumps([request(i) for i in range(size)]))
    replies.write_text(json.dumps([response(i) for i in reversed(range(size))]))
    args = [sys.executable, str(ROOT / "rpc_batch_check.py"), str(requests), str(replies)]
    subprocess.run(args, stdout=subprocess.DEVNULL, check=True)
    durations = []
    for _ in range(samples):
        start = time.perf_counter()
        subprocess.run(args, stdout=subprocess.DEVNULL, check=True)
        durations.append(1000 * (time.perf_counter() - start))
    return {"calls": size, "samples": samples, "median_ms": round(statistics.median(durations), 2)}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        result = {"python": platform.python_version(), "os": platform.system(),
                  "arch": platform.machine(), "comparison": correctness(),
                  "cli_timings": [timings(n, Path(folder), 21) for n in (100, 1000, 10000)]}
        print(json.dumps(result, indent=2))
