import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rpc_batch_check import NO_BODY, audit, read_json

ROOT = Path(__file__).resolve().parent


def call(key):
    return {"jsonrpc": "2.0", "method": "eth_chainId", "id": key}


def reply(key):
    return {"jsonrpc": "2.0", "result": None, "id": key}


class BatchTests(unittest.TestCase):
    def test_typed_ids_and_large_integers(self):
        ids = [1, "1", None, 2**80, 2**80 + 1]
        self.assertTrue(audit(list(map(call, ids)), list(map(reply, reversed(ids))))["ok"])

    def test_notifications_and_empty_body(self):
        notification = {"jsonrpc": "2.0", "method": "tick"}
        self.assertTrue(audit([notification], NO_BODY)["ok"])
        self.assertTrue(audit([notification, call(1)], [reply(1)])["ok"])
        self.assertFalse(audit([notification], [])["ok"])
        self.assertFalse(audit([notification], [reply(None)])["ok"])
        self.assertFalse(audit([call(1)], NO_BODY)["ok"])

    def test_request_profile(self):
        for batch in [[], {}, [call(True)], [call(1.5)], [call(1), call(1)],
                      [{**call(1), "params": 2}], [None], [{"jsonrpc": "2.0"}]]:
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                audit(batch, [])

    def test_response_envelopes(self):
        for response in [None, {}, [], [True], [reply(True)], [reply("1")],
                         [{**reply(1), "jsonrpc": "1.0"}], [{"id": 1, "jsonrpc": "2.0"}],
                         [{**reply(1), "error": {}}], [{"jsonrpc": "2.0", "id": 1,
                           "error": {"code": False, "message": "oops"}}]]:
            with self.subTest(response=response):
                self.assertFalse(audit([call(1)], response)["ok"])

    def test_demo_diagnoses_both_calls(self):
        report = audit(read_json(ROOT / "examples/requests.json"),
                       read_json(ROOT / "examples/partial.json"))
        self.assertEqual([(f["kind"], f["id"], f["method"]) for f in report["findings"]],
                         [("duplicate_id", 2, "eth_blockNumber"), ("missing_id", 3, "eth_gasPrice")])

    def test_cli_exit_codes_and_output(self):
        with tempfile.TemporaryDirectory() as directory:
            req = Path(directory, "requests")
            res = Path(directory, "responses")
            req.write_text(json.dumps([call(1)]))
            command = [sys.executable, str(ROOT / "rpc_batch_check.py"), str(req), str(res)]
            error = [{"id": 1, "jsonrpc": "2.0", "error": {"code": -32000, "message": "failure"}}]
            for body, flags, status in [
                (json.dumps(error), [], 0), (json.dumps(error), ["--fail-on-rpc-error"], 1),
                ("", [], 1), ("null", [], 1), ("[]", [], 1), ("[", [], 2),
                ('[{"id":1,"id":2}]', [], 2), ("NaN", [], 2)]:
                with self.subTest(body=body, flags=flags):
                    res.write_text(body)
                    run = subprocess.run(command + flags, capture_output=True, text=True)
                    self.assertEqual(run.returncode, status, run.stderr)
                    if status == 2:
                        self.assertIn("Input error", run.stderr)
                    else:
                        report = json.loads(run.stdout)
                        if body == json.dumps(error):
                            self.assertEqual(report["rpc_errors"][0]["code"], -32000)


if __name__ == "__main__":
    unittest.main()
