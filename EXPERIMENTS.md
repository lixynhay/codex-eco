# Offline token experiment protocol

Compare standard Codex, Eco v0.6.0 and future Eco versions on identical immutable fixtures. Use a fresh independent invocation for each task and repeat. Record the exact Codex version, model, reasoning effort, fixture SHA-256, cache policy and repeat number. Keep task prompts and scoring criteria identical. Alternate arm order to reduce time/order effects. Never assume a fresh conversation means a cold provider cache.

Capture stdout from one authorized `codex exec --json` invocation in a private local file. Captures may contain source code and prompts: do not commit them. Run `python codex_usage.py capture.jsonl` to obtain aggregate usage. Independently assess the task against a predetermined rubric or executable test. A completed turn alone is not evidence of task success.

For each arm, prepare a JSON array of records with task_id, fixture_sha256, model, reasoning_effort, codex_version, cache_policy, repeat, passed (boolean), and usage (the aggregate usage object). Keep arm/version metadata in the experiment manifest. Run:

    python compare_usage.py baseline.json candidate.json

The comparator requires identical paired keys, rejects duplicates, reports all measured token counts and separately compares pairs where both arms passed. Any baseline-pass/candidate-fail pair fails the quality gate. Missing or failed captures must be reported separately; do not silently discard them. This initial comparator cannot quantify tokens for failed turns without usage events.

Use a development set and a frozen independent holdout; do not tune against holdout results. Report sample size and per-task outcomes. Token counts are not subscription quota units. No live experiment is executed by these scripts.

## Local retrieval diagnostics

Run either session script with repeated requests in one process. Compare the first
request separately from the median of subsequent requests. Use the same checkout,
prompt, mode, character budget and model versions. Leave --show-context off for
aggregate reports.

- index_hits counts files with reusable blocks. score_hits counts files that also
  reused term scores and lexical line matches. Files are still read and checked on
  every scan. The cache uses a 64 MiB estimated budget and bypasses new entries
  when inserting them would evict blocks already visited during that scan.
- explicit_coverage_pct is 100 times explicit_covered_refs divided by
  explicit_requested_refs, or null when no references were detected. A basename
  can match several files. One returned match covers that reference. Compare
  explicit_output_files with explicit_matched for distinct file counts.
- explicit_missing_refs includes explicit_unmatched_refs. Check explicit_refs_limited
  for queries exceeding the parser window (32,000 characters or 64 unique references).
  Check limited and errors for incomplete scans.
- In rerank mode, the planner reserves excerpts for distinct references before
  extra basename matches and other ranked blocks. Tight budgets can shorten or
  omit excerpts. Coverage measures presence only. Evaluate relevance separately.

## Paired Codex CLI audit

Use an isolated Git checkout without private untracked files, local project
configuration, extra integrations or hooks. Choose an approved non-sensitive
fixture. The runner prepends the same read-only audit instruction to the task
in both arms. The Eco arm registers only eco_context from this checkout.
Both commands ignore user config and request read-only shell access, no web
search and ephemeral sessions. CLI authentication is still required. Managed
policy and provider logging can still apply. Read-only shell access does not
restrict external tools or prevent the local model cache from being updated.

    python codex_ab_test.py --root ../demo --prompt-file ../audit.txt

Default mode checks the checkout, model file presence, llama-server path and
Codex CLI flags locally. It does not test authentication, GPU, MCP startup or
model inference. Use a CLI supporting --ignore-user-config and --ephemeral.
Set ECO_MODEL_PATH, ECO_RERANK_PATH and ECO_LLAMA_SERVER to absolute paths if
needed. Keep prompts outside the repositories.

    python codex_ab_test.py --root ../demo --prompt-file ../audit.txt --run --answers-dir ../private-review

Use --run only with authorization to submit the task and project context to Codex
and consume quota for the selected runs. For reproducibility pass --model with an available
model identifier and --effort low, medium or high. Default effort is medium.
Use --eco-first for the opposite order. There are no automatic experiment retries.
A failure can still consume tokens. Default timeout is 900 seconds per arm.
If interrupted, check for leftover CLI or model processes.

The runner checks HEAD and tracked changes before and after each arm. Untracked
and ignored files are outside that check. The optional new answer directory must
be outside both projects. Keep baseline.md and eco.md private. Without that option
the final texts are discarded. Raw JSONL is processed in memory. Only the aggregate
report is printed to stdout. The answer folder also receives per-arm JSON summaries. Verify the Eco arm actually produced reranked snippets.
Tool counts cover completed command, MCP, generic tool, web and collaboration
events. The runner rejects unexpected MCP, web or collaboration calls and file
change events. Unrecognized event types may not be counted.

For each metric, saved = baseline minus Eco. A negative value means increased
usage. Cached input and reasoning are subsets of input and output respectively.
Elapsed time includes startup. Token differences do not measure quota percentages.
A completed comparison leaves quality_verified false. Review both answers against
the same checklist for grounded file references, coverage, risks, actionable steps
and unsupported claims. Compare costs only alongside the assessments.

### Diagnose or repeat just Eco

    python codex_ab_test.py --root ../demo --prompt-file ../audit.txt --eco-only --answers-dir ../private-retry

Add --run to submit one Eco audit. The original baseline and answer folder stay
untouched. Use a new directory. No paired savings are computed for a standalone
retry. Older runs used different audit instructions. Treat their numbers as
historical context only. For a controlled comparison, run both arms with the
same current instructions and the same model, checkout and effort.

Audit mode exposes only eco_context, scoped to the current project. A temporary
per-run trace records actual retrieval modes, fallback categories, errors and
snippet counts. It contains no prompts, arguments, excerpts or filenames.
The runner checks completed Eco calls against server records. An absent CLI text
header is acceptable with matching server evidence. Failed calls, contradictory
headers, empty results and fallback do not count as successful reranking.
Known resource discovery calls are counted separately from unrelated MCP tools.
Inspect mcp and server in the Eco metrics, including for invalid experiments.
Per-arm JSON files contain aggregate counters and issues after parsing and
tracked-file validation. Keep answer markdown private.
