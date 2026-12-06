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

from log_coverage import compare, coverage, summarize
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


def batch(spans, **fields):
    calls = [call(i, lo, hi, **fields) for i, (lo, hi) in enumerate(spans)]
    replies = [reply(i, result=[]) for i in reversed(range(len(calls)))]
    return calls, replies


class ComparisonTests(unittest.TestCase):
    def test_account_for_attempts_and_coverage(self):
        whole = batch([(0, 3)])
        split = batch([(0, 1), (2, 3)])
        failure = call(0, 0, 3), reply(0, error={"code": -32005, "message": "limit"})
        timeout = call(0, 0, 3), NO_BODY
        before = [failure, timeout, split]
        result = compare(before, [whole], 0, 3)
        self.assertEqual((result["verdict"], result["call_delta"]), ("fewer_calls", -3))
        self.assertEqual(compare([whole], before, 0, 3)["verdict"], "more_calls")
        self.assertEqual(compare([whole], [whole], 0, 3)["verdict"], "same_calls")

    def test_fewer_calls_with_a_hole_in_either_run(self):
        full = batch([(0, 2), (3, 3)])
        hole = batch([(0, 2)])
        for left, right in ((full, hole), (hole, full), (hole, hole)):
            self.assertEqual(compare([left], [right], 0, 3)["verdict"], "incomplete_coverage")

    def test_unrelated_work_cannot_make_a_comparison_pass(self):
        full = batch([(0, 3)])
        for candidate in (batch([(0, 4)]), batch([(0, 3)], topics=["0x" + "12" * 32]),
                          ({"jsonrpc": "2.0", "id": 7, "method": "eth_chainId"}, reply(7, result="0x1"))):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                compare([full], [candidate], 0, 3)

    def test_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            def save(name, spans, **fields):
                paths = [Path(tmp) / (name + suffix) for suffix in ("-req.json", "-res.json")]
                for path, body in zip(paths, batch(spans, **fields)):
                    path.write_text(json.dumps(body), encoding="utf-8")
                return paths

            baseline = save("before", [(0, 1), (2, 3)])
            for spans, fields, code, verdict in [
                ([(0, 3)], {}, 0, "fewer_calls"),
                ([(0, 1), (2, 3)], {}, 0, "same_calls"),
                ([(0, 0), (1, 1), (2, 3)], {}, 1, "more_calls"),
                ([(0, 2)], {}, 1, "incomplete_coverage"),
                ([(0, 3)], {"address": "0x" + "ab" * 20}, 2, None),
            ]:
                with self.subTest(verdict=verdict):
                    candidate = save("after", spans, **fields)
                    command = [sys.executable, str(Path(__file__).with_name("log_coverage.py")),
                               "0x0", "0x3", "--baseline-exchange", *baseline, "--exchange", *candidate]
                    run = subprocess.run(command, capture_output=True, text=True)
                    self.assertEqual(run.returncode, code, run.stderr)
                    if verdict:
                        self.assertEqual(json.loads(run.stdout)["verdict"], verdict)
                    else:
                        self.assertIn("same address and topic", run.stderr)


def compare_benchmark():
    """Replay 10,000 one-block reads and 2,500 four-block reads on the same window."""
    with tempfile.TemporaryDirectory() as tmp:
        command = [sys.executable, str(Path(__file__).with_name("log_coverage.py")), "0x0", hex(9999)]
        for option, width in (("--baseline-exchange", 1), ("--exchange", 4)):
            command.append(option)
            spans = [(lo, lo + width - 1) for lo in range(0, 10000, width)]
            for suffix, body in zip(("requests", "replies"), batch(spans)):
                path = Path(tmp) / f"{width}-{suffix}.json"
                path.write_text(json.dumps(body), encoding="utf-8")
                command.append(str(path))
        samples = []
        for trial in range(12):
            start = time.perf_counter()
            run = subprocess.run(command, capture_output=True, text=True, check=True)
            elapsed = (time.perf_counter() - start) * 1000
            result = json.loads(run.stdout)
            if result["verdict"] != "fewer_calls" or result["call_delta"] != -7500:
                raise RuntimeError("incorrect comparison result")
            if trial:
                samples.append(round(elapsed, 2))
        print(json.dumps({"baseline_calls": 10000, "candidate_calls": 2500, "blocks": 10000,
                          "verdict": result["verdict"], "python": sys.version.split()[0],
                          "samples_ms": samples, "median_ms": statistics.median(samples)}, indent=2))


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
    elif sys.argv[1:] == ["--compare-benchmark"]:
        compare_benchmark()
    else:
        unittest.main()
