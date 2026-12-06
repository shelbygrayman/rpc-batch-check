# RPC Batch Check

Four Ethereum RPC requests go out. Four replies come back. Did every method get its reply?

Give this offline CLI the request and response bodies from one exchange. It reports missing, duplicate and unexpected IDs, identifies the affected method when available, and accepts reordered replies. Its JSON output omits call parameters, result payloads and error messages.

## Try it

Clone and run with Python 3.9+ and its standard library.

```sh
git clone https://github.com/shelbygrayman/rpc-batch-check.git
cd rpc-batch-check
```

```sh
python3 rpc_batch_check.py examples/requests.json examples/reordered.json
python3 rpc_batch_check.py examples/requests.json examples/partial.json
```

The first command exits 0. The second exits 1 and identifies the second reply for ID 2 (`eth_blockNumber`) and the missing reply for ID 3 (`eth_gasPrice`). Use the same two arguments with your own saved request and response files.

| Exit | Meaning |
| --- | --- |
| 0 | Batch matches. Well-formed RPC errors appear under `rpc_errors`. |
| 1 | The exchange has a finding, or `--fail-on-rpc-error` was set and the provider returned a well-formed error. |
| 2 | CLI usage, file access, JSON parsing, or request validation failed. See stderr. |

The report's `ok` describes ID matching and response shape. Use the exit status to include your chosen RPC error policy in CI. Response indexes start at zero.

## Check an indexer's backfill

Did a retry leave a block uncovered? `log_coverage.py` reads saved JSON-RPC exchanges and prints the gaps in an inclusive block window. Try it with a four-block window and a successful request for only the first three:

```sh
echo '{"jsonrpc":"2.0","id":1,"method":"eth_getLogs","params":[{"fromBlock":"0x10","toBlock":"0x12"}]}' > /tmp/log-request.json
echo '{"jsonrpc":"2.0","id":1,"result":[]}' > /tmp/log-reply.json
python3 log_coverage.py 0x10 0x13 --exchange /tmp/log-request.json /tmp/log-reply.json
```

The report shows 3 covered blocks and one gap, `[["0x13", "0x13"]]`. Exit 0 means full request coverage, 1 means gaps, and 2 means invalid input. Repeat `--exchange REQUESTS RESPONSES` for each retry or batch. IDs may be reused between exchanges. An empty response body or RPC error earns no coverage. A successful empty log array counts. Overlapping successful reads appear in `repeat_block_reads`.

Use captures from one chain and one address/topic filter with explicit hex block bounds. Chain identity comes from your capture source. The report measures which ranges received an array reply. Verifying log contents, provider completeness and chain reorganizations requires independent chain evidence.

### Compare two indexer versions

Save both versions' requests and replies for the same chain, address/topic filter and inclusive block window. Supply the old version as the baseline and the new version as the candidate. Repeat either flag for retries or additional batches.

```sh
python3 log_coverage.py 0x10 0x13 \
  --baseline-exchange before-requests.json before-replies.json \
  --exchange after-requests.json after-replies.json
```

The comparison counts every response-requesting `eth_getLogs` call, including errors and missing replies. `call_delta` is candidate attempts minus baseline attempts. An empty successful array counts toward block coverage. Source the chain identity from your capture setup.

| Exit | Verdict | Meaning |
| --- | --- | --- |
| 0 | `fewer_calls` or `same_calls` | Both runs covered the window and the candidate used at most as many calls. |
| 1 | `more_calls` | Both covered the window and the candidate made extra calls. |
| 1 | `incomplete_coverage` | At least one run has a gap. Its report lists the exact block ranges. |
| 2 | Input error | Check the files, filters and bounds. Comparison mode requires both workloads to stay inside the window. |

Try a full comparison without RPC credentials or saved files:

```sh
python3 test_log_coverage.py --compare-benchmark
```

The synthetic baseline reads 10,000 blocks individually. The candidate reads the same blocks four at a time. The checker verifies both cover the window, then reports 7,500 fewer calls. One local Linux run with Python 3.12.16 measured a 133 ms median across eleven fresh CLI processes after one warm-up.

### Replay a skipped block with ethers.js

Two indexers can return the same events while one silently skips a block. This example uses the ethers 6.17.0 `getLogs` API and an in-memory Ethereum JSON-RPC transport. From the repository root, run:

```sh
deps=$(mktemp -d)
npm install --prefix "$deps" --ignore-scripts --no-audit --no-fund ethers@6.17.0
NODE_PATH="$deps/node_modules" node examples/ethers-backfill.cjs --save backfill-captures
```

Use a fresh directory for `--save`, or omit the flag for a temporary replay. The directory contains request and response JSON files that you can inspect or pass to the CLI.

| Run over blocks 100–107 | RPC log calls | Events returned | Blocks covered |
| --- | ---: | ---: | ---: |
| One block per call | 8 | 2 | 8 |
| Two four-block ranges | 2 | 2 | 8 |
| Two ranges skipping block 104 | 2 | 2 | 7 |

The fixture places events at blocks 101 and 106. Ethers returns identical events for all three runs. The CLI accepts the complete two-call run and identifies block 104 in the broken run. GitHub Actions runs both cases on every push and pull request.

### Reproduce the coverage benchmark

```sh
python3 -m unittest -v test_log_coverage
python3 test_log_coverage.py --benchmark
```

The correctness test compares all 1,024 subsets of the ten possible inclusive intervals over four blocks against a block-by-block oracle. All matched. On Linux with Python 3.12.16, the end-to-end CLI median was 108.53 ms for 10,000 shuffled replies and one uncovered block (one warm-up, eleven fresh-process runs). The timing includes startup, file reads, JSON parsing and reporting. All input is synthetic.

## Use in GitHub Actions

Check in a small request/reply fixture from your wallet or indexer integration. Add these steps to an Ubuntu job. The runner needs Python 3.9+ and Bash.

```yaml
steps:
  - uses: actions/checkout@v6
  - uses: shelbygrayman/rpc-batch-check@main
    with:
      requests: fixtures/requests.json
      responses: fixtures/responses.json
      fail-on-rpc-error: 'true'
```

Use a commit SHA to pin the checker version. Omit the last input if a provider error is an expected outcome. CI logs include IDs, method names and error codes. If you have a batch shape the examples miss, open an issue with a small synthetic fixture and your expected outcome.

### Check backfill changes on pull requests

Supply captured requests and replies from the baseline and candidate indexers. This workflow reads files from the checked-out project. The [ethers replay](#replay-a-skipped-block-with-ethersjs) produces the example files when run with `--save captures`. Check in synthetic fixtures or generate the captures in an earlier job step.

```yaml
name: Check indexer backfill
on: pull_request
permissions:
  contents: read
jobs:
  backfill:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
      - uses: shelbygrayman/rpc-batch-check/backfill@00c1ef099b5c9150e15207627923cdf5fa6aed57
        id: compare
        with:
          first-block: '0x64'
          last-block: '0x6b'
          baseline: '[["captures/baseline-1-requests.json","captures/baseline-1-responses.json"]]'
          candidate: '[["captures/candidate-1-requests.json","captures/candidate-1-responses.json"]]'
```

Each input lists one or more request/response file pairs. Include all exchanges for each run, including retries. Paths are relative to the workflow workspace. The action uses Python 3.9+ and the standard library. Both runs must come from the same chain.

The step succeeds for `same_calls` or `fewer_calls` with full coverage. Extra calls, uncovered blocks or invalid input fail the step. For a valid comparison, subsequent steps can read `verdict`, `call-delta` and `candidate-gaps` from `steps.compare.outputs`. Use `if: always()` on a follow-up step that needs the outputs after a regression.

## Capture format

Use one nonempty request array and its corresponding response file. Use a zero-byte response file to represent an empty HTTP body. A notification omits the ID and expects no reply. A call with an explicit null ID expects a reply. A response with a null result can be valid.

Requests must have unique IDs. This tool supports string IDs, null and integer literals, including integers above the JavaScript safe-integer range. Fractional and exponent-form ID literals are outside its capture profile. The parser rejects duplicate JSON keys. Checks cover message structure and correlation. They cannot establish whether a node returned the right chain data for a particular ID.

## Benchmark

The correctness benchmark enumerates every four-reply sequence drawn from four request IDs with replacement. The independent reference set contains all permutations of those four distinct IDs. Both comparison baselines are implemented in benchmark.py.

| Checker | Valid sequences accepted (24) | Broken sequences rejected (232) |
| --- | ---: | ---: |
| Count replies | 24 | 0 |
| Require the same order | 1 | 232 |
| RPC Batch Check | 24 | 232 |

Timing uses synthetic reversed batches with small Ethereum block-number results. Each size has one warm-up and 21 timed runs in fresh processes. The median includes Python startup, file reads, JSON parsing, validation and report generation. See benchmark-results.json for the measured run and environment.

```sh
python3 -m unittest -v
python3 benchmark.py
```

## Design references

JSON-RPC allows responses in any order. Alchemy documents the same behavior for Ethereum batches. Ethers also looks up replies by ID and reports missing replies. The comparison above measures two simple baseline checks and this CLI on saved data. Provider latency and SDK throughput are outside the benchmark.

- [JSON-RPC 2.0 batch specification](https://www.jsonrpc.org/specification#batch)
- [Alchemy batch request guide](https://www.alchemy.com/docs/reference/batch-requests)
- [Ethers JSON-RPC provider](https://github.com/ethers-io/ethers.js/blob/main/src.ts/providers/provider-jsonrpc.ts)
