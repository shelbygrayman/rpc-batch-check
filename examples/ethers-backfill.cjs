// Run from a checkout with ethers@6.17.0 installed or available through NODE_PATH.
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { mkdirSync, mkdtempSync, rmSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { JsonRpcProvider, version } = require("ethers");

const address = "0x" + "12".repeat(20);
const eventBlocks = [101, 106];
const hex = n => "0x" + n.toString(16);
const hash = n => "0x" + n.toString(16).padStart(64, "0");

function eventAt(n) {
  return {
    address, topics: [], data: "0x", removed: false,
    blockNumber: hex(n), blockHash: hash(n), transactionHash: hash(n + 1000),
    transactionIndex: "0x0", logIndex: "0x0",
  };
}

class CaptureProvider extends JsonRpcProvider {
  constructor() {
    super(undefined, 1, { staticNetwork: true, cacheTimeout: -1 });
    this.exchanges = [];
  }

  async _send(payload) {
    const batch = Array.isArray(payload);
    const calls = batch ? payload : [payload];
    const replies = calls.map(({ id, method, params }) => {
      if (method === "eth_chainId") return { jsonrpc: "2.0", id, result: "0x1" };
      assert.equal(method, "eth_getLogs");
      const [filter] = params;
      assert.deepEqual([].concat(filter.address), [address]);
      const lo = Number(BigInt(filter.fromBlock));
      const hi = Number(BigInt(filter.toBlock));
      const result = eventBlocks.filter(n => lo <= n && n <= hi).map(eventAt);
      return { jsonrpc: "2.0", id, result };
    }).reverse();
    this.exchanges.push({ requests: payload, responses: batch ? replies : replies[0] });
    return replies;
  }
}

async function capture(dir, label, spans) {
  const provider = new CaptureProvider();
  try {
    const pages = await Promise.all(spans.map(([fromBlock, toBlock]) =>
      provider.getLogs({ address, fromBlock, toBlock })));
    const files = provider.exchanges.map(({ requests, responses }, i) => {
      const prefix = path.join(dir, label + "-" + (i + 1));
      const pair = [prefix + "-requests.json", prefix + "-responses.json"];
      writeFileSync(pair[0], JSON.stringify(requests, null, 2));
      writeFileSync(pair[1], JSON.stringify(responses, null, 2));
      return pair;
    });
    return { files, events: pages.flat().map(log => [log.blockNumber, log.transactionHash, log.index]) };
  } finally {
    provider.destroy();
  }
}

function compare(before, after, expectedCode) {
  const args = [path.join(__dirname, "..", "log_coverage.py"), hex(100), hex(107)];
  for (const pair of before.files) args.push("--baseline-exchange", ...pair);
  for (const pair of after.files) args.push("--exchange", ...pair);
  const run = spawnSync("python3", args, { encoding: "utf8" });
  if (run.error) throw run.error;
  assert.equal(run.status, expectedCode, run.stderr || run.stdout);
  return JSON.parse(run.stdout);
}

async function main() {
  const args = process.argv.slice(2);
  if (args.length && (args.length !== 2 || args[0] !== "--save")) {
    throw Error("Usage: node examples/ethers-backfill.cjs [--save NEW_DIRECTORY]");
  }
  const keep = args.length === 2;
  const dir = keep ? path.resolve(args[1]) : mkdtempSync(path.join(tmpdir(), "ethers-backfill-"));
  if (keep) mkdirSync(dir); // Require a fresh directory so existing captures are never overwritten.
  try {
    const baseline = await capture(dir, "baseline", Array.from({ length: 8 }, (_, i) => [100 + i, 100 + i]));
    const candidate = await capture(dir, "candidate", [[100, 103], [104, 107]]);
    const skipped = await capture(dir, "skipped", [[100, 103], [105, 107]]);
    assert.deepEqual(baseline.events.map(event => event[0]), eventBlocks);
    assert.deepEqual(candidate.events, baseline.events);
    assert.deepEqual(skipped.events, baseline.events);

    const good = compare(baseline, candidate, 0);
    assert.equal(good.verdict, "fewer_calls");
    assert.equal(good.baseline.attempted_calls, 8);
    assert.equal(good.candidate.attempted_calls, 2);
    assert.equal(good.call_delta, -6);
    const bad = compare(baseline, skipped, 1);
    assert.equal(bad.verdict, "incomplete_coverage");
    assert.deepEqual(bad.candidate.gaps, [[hex(104), hex(104)]]);
    console.log("ethers " + version + " | synthetic blocks 100–107 | in-memory transport");
    console.table([
      { run: "baseline", calls: good.baseline.attempted_calls, events: baseline.events.length,
        covered: good.baseline.covered_blocks, gap: "" },
      { run: good.verdict, calls: good.candidate.attempted_calls, events: candidate.events.length,
        covered: good.candidate.covered_blocks, gap: "" },
      { run: bad.verdict, calls: bad.candidate.attempted_calls, events: skipped.events.length,
        covered: bad.candidate.covered_blocks, gap: "104" },
    ]);
    if (keep) console.log("Saved request and response files in " + dir);
  } finally {
    if (!keep) rmSync(dir, { recursive: true, force: true });
  }
}

main().catch(err => { console.error(err); process.exitCode = 1; });
