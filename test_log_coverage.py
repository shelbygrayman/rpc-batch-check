import itertools
import json
import random
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from log_coverage import coverage, summarize
from rpc_batch_check import NO_BODY


def call(i, lo, hi, **fields):
    return {"jsonrpc": "2.0", "id": i, "method": "eth_getLogs",
            "params": [{"fromBlock": hex(lo), "toBlock": hex(hi), **fields}]}


def reply(i, **fields):
    return {"jsonrpc": "2.0", "id": i, **fields}


class CoverageTests(unittest.TestCase):
    def test_split_retry_reordered_and_missing(self):
        first = call(1, 1, 10), reply(1, error={"code": -32005, "message": "range"})
        second = [call(1, 1, 4), call("1", 4, 7), call(3, 8, 10)], [
            reply("1", result=[]), reply(1, result=[])]
        result = coverage([first, second], 1, 10)
        self.assertEqual((result["gaps"], result["repeat_block_reads"]), ([["0x8", "0xa"]], 1))
        self.assertEqual((result["successful_calls"], result["error_calls"], result["missing_replies"]), (2, 1, 1))
        third = call(1, 8, 10), reply(1, result=[])
        self.assertTrue(coverage([first, second, third], 1, 10)["complete"])

    def test_ambiguous_or_malformed_capture(self):
        for req, res in [
            ([call(1, 0, 1)], [reply(1, result=[])] * 2),
            ([call(1, 0, 1)], [reply(2, result=[])]),
            (call(1, 0, 1), reply(1, result=None)),
            (call(1, 0, 1, toBlock="latest"), reply(1, result=[])),
            (call(1, 1, 0), reply(1, result=[])),
            (call(1, 0, 1), [reply(1, result=[])]),
        ]:
            with self.subTest(req=req, res=res), self.assertRaises(ValueError):
                coverage([(req, res)], 0, 1)

    def test_distinct_filters_and_equivalent_addresses(self):
        a, b = "0x" + "ab" * 20, "0x" + "cd" * 20
        pair = lambda q: (q, reply(1, result=[]))
        first = pair(call(1, 0, 0, address=[a, b]))
        second = pair(call(1, 1, 1, address=[b, a[:2] + a[2:].upper()]))
        self.assertTrue(coverage([first, second], 0, 1)["complete"])
        with self.assertRaisesRegex(ValueError, "mixed"):
            coverage([first, pair(call(1, 1, 1, address=a))], 0, 1)

    def test_empty_body_large_bounds_and_clipping(self):
        n = 2 ** 70
        data = [(call(1, n, n), NO_BODY), (call(1, n + 1, n + 100), reply(1, result=[]))]
        result = coverage(data, n, n + 2)
        self.assertEqual((result["covered_blocks"], result["gaps"]), (2, [[hex(n), hex(n)]]))

    def test_every_subset_of_four_block_ranges(self):
        intervals = list(itertools.combinations_with_replacement(range(4), 2))
        for mask in range(1 << len(intervals)):
            spans = [span for i, span in enumerate(intervals) if mask & (1 << i)]
            counts = [sum(a <= n <= b for a, b in spans) for n in range(4)]
            result = summarize(spans, 0, 3)
            gaps = [n for a, b in result["gaps"] for n in range(int(a, 16), int(b, 16) + 1)]
            self.assertEqual(gaps, [i for i, count in enumerate(counts) if count == 0])
            self.assertEqual(result["complete"], all(counts))
            self.assertEqual(result["repeat_block_reads"], sum(max(0, c - 1) for c in counts))


def benchmark():
    """Time the CLI on a deterministic shuffled batch with one missing block."""
    ids = list(range(10000))
    requests = [call(i, 2*i, 2*i+1) for i in ids]
    requests[-1] = call(ids[-1], 19998, 19998)
    random.Random(42).shuffle(ids)
    replies = [reply(i, result=[]) for i in ids]
    with tempfile.TemporaryDirectory() as tmp:
        req, res = (Path(tmp) / name for name in ("requests.json", "responses.json"))
        req.write_text(json.dumps(requests), encoding="utf-8")
        res.write_text(json.dumps(replies), encoding="utf-8")
        command = [sys.executable, str(Path(__file__).with_name("log_coverage.py")),
                   "0x0", hex(19999), "--exchange", str(req), str(res)]
        samples = []
        for i in range(12):
            start = time.perf_counter()
            run = subprocess.run(command, capture_output=True, text=True)
            elapsed = time.perf_counter() - start
            if run.returncode != 1 or json.loads(run.stdout)["gaps"] != [[hex(19999)] * 2]:
                raise RuntimeError("incorrect CLI benchmark result")
            if i:
                samples.append(round(1000 * elapsed, 2))
        print(json.dumps({"python": sys.version.split()[0], "platform": sys.platform,
                          "calls": len(ids), "warmups": 1, "timed_runs": len(samples),
                          "samples_ms": samples, "median_ms": statistics.median(samples)}, indent=2))


if __name__ == "__main__":
    if sys.argv[1:] == ["--benchmark"]:
        benchmark()
    else:
        unittest.main()
