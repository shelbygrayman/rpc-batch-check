// Run from the repository root after installing ethers@6.17.0.
// This fixture exercises the real ethers batching client with an in-memory transport.
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { mkdtempSync, rmSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { JsonRpcProvider, version } = require("ethers");

const methods = new Map([
  ["eth_chainId", "0x1"],
  ["eth_blockNumber", "0xcafe"],
  ["eth_gasPrice", "0x12a"],
  ["net_version", "1"],
]);

class ReplayProvider extends JsonRpcProvider {
  async _send(payload) {
    assert.ok(Array.isArray(payload), "expected one batch");
    assert.equal(payload.length, methods.size);
    this.requests = payload;
    this.responses = payload.map(({ id, method }) => {
      assert.ok(methods.has(method));
      return { jsonrpc: "2.0", id, result: methods.get(method) };
    }).reverse();
    return this.responses;
  }
}

function checkCapture(dir, requests, responses, expectedStatus) {
  const requestFile = path.join(dir, "requests.json");
  const responseFile = path.join(dir, "responses.json");
  writeFileSync(requestFile, JSON.stringify(requests));
  writeFileSync(responseFile, JSON.stringify(responses));
  const script = path.join(__dirname, "..", "rpc_batch_check.py");
  const run = spawnSync("python3", [script, requestFile, responseFile], { encoding: "utf8" });
  if (run.error) throw run.error;
  assert.equal(run.status, expectedStatus, run.stderr || run.stdout);
  return JSON.parse(run.stdout);
}

async function main() {
  const dir = mkdtempSync(path.join(tmpdir(), "ethers-batch-"));
  const provider = new ReplayProvider(undefined, 1, { staticNetwork: true });
  try {
    const results = await Promise.all([...methods.keys()].map(method => provider.send(method, [])));
    assert.deepEqual(results, [...methods.values()]);
    const { requests, responses } = provider;
    const valid = checkCapture(dir, requests, responses, 0);
    assert.equal(valid.calls, methods.size);
    assert.deepEqual(valid.findings, []);

    // Damage a copy of the saved exchange after ethers has completed.
    const broken = responses.slice();
    broken[3] = broken[1];
    const partial = checkCapture(dir, requests, broken, 1);
    const expected = [["duplicate_id", broken[1].id], ["missing_id", responses[3].id]];
    assert.deepEqual(partial.findings.map(f => [f.kind, f.id]), expected);
    console.log(JSON.stringify({ ethers: version, matched: valid.calls, findings: partial.findings }, null, 2));
  } finally {
    provider.destroy();
    rmSync(dir, { recursive: true, force: true });
  }
}

main().catch(err => { console.error(err); process.exitCode = 1; });
