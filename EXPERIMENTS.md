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
Codex CLI flags locally. It also checks the CLI configuration and local MCP catalog. It does not test
authentication, live dispatch, GPU operation or model inference. Use a CLI supporting --ignore-user-config and --ephemeral.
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

### Local MCP diagnosis without Codex

    python diagnose_mcp.py --root ../demo

Use a tracked Git project with supported text files. Optionally add --prompt-file
with a local task. The default query is synthetic. The command starts the same
Python MCP entry point and uses the project as its working directory. It sends
initialize, tools/list and one eco_context request in rerank mode over stdio.
It uses native local processes and the configured GPU, with a restricted set of
environment variables. It never starts the Codex CLI. Normal Eco caches and
telemetry settings apply. It cannot reproduce client approval or sandbox policy.

Check status, stage, initialized, context_only, tool_error, server and progress.
A successful probe requires real excerpts, confirmed reranking, a complete scan
and a matching record. Check progress.steps in order. at_ms is relative to debug
module startup. A missing progress file can indicate a startup or write failure.
A tools/call step without trace_saved narrows the failure to the intervening
stages. Check fault, errno and winerror, free_mib at model launch and the timing
breakdown at telemetry. No raw stderr or prompt text is included in the report.

For a separate authorized CLI audit, inspect eco.mcp.failures and
eco.server.progress (or top-level progress after an early failure). Categories
derived from error text are hints. Distinguish tool errors from client errors.
If the local probe succeeds but the CLI never reaches tools/call, investigate
client configuration, policy and the transport before changing model settings.

### Compare GPU detection without loading models

    python diagnose_mcp.py --root ../demo --gpu-only

This mode runs nvidia-smi three times. It does not read a prompt, load models,
start Codex or invoke retrieval. Compare gpu_checks.parent, previous_env and
mcp_env. The latter two are fresh Python children using the same project and
probe with different environment allowlists. Both use the current driver launch
code, so previous_env reproduces only the former environment filter. The command
succeeds when the parent and current child can both read GPU memory. A failure
limited to previous_env does not fail this check. An all-green result cannot
identify the cause of an earlier failure.

Check status, exit_code, elapsed_ms and optional fault fields. A null exit code
means no process result was obtained. Diagnostic categories use NVIDIA return
codes (https://docs.nvidia.com/deploy/nvidia-smi/index.html) and selected driver
message patterns. Driver output and variable values are excluded. added_env_keys
lists only names forwarded by the updated filter. Available memory can differ
between probes. After a successful check run the local MCP diagnosis without
--gpu-only to validate actual embedding and reranking. Inspect gpu_checks.mcp_calls
for driver queries inside the MCP server. A successful driver probe does not
guarantee sufficient free memory for either model.

### Audit tool approvals

The read-only audit server exposes only eco_context for the current project.
It advertises readOnlyHint=true, destructiveHint=false and openWorldHint=false.
The ordinary multi-tool server keeps its existing behavior. Internal local model
processes, telemetry and caches are still used during retrieval.

The runner requests mcp_servers.eco.tools.eco_context.approval_mode="writes"
for the Eco arm only. This mode requires approval unless the tool has a read-only
hint. Shell sandboxing stays read-only and approval_policy stays never. No global
configuration is changed. Managed restrictions still apply.

Both dry and live runs check the configuration before either arm. The runner
uses codex mcp get eco --json with the experiment overrides in an empty temporary
home and checks the audit server via initialize and tools/list. It sends no
task during this check. config_parsed and catalog_verified should be true.
The CLI may omit per-tool settings from the JSON, so requested_mode reports
the submitted override. live_call_verified remains false until an actual audit
returns confirmed reranked results.

Check issues for approval_policy_never, approval_user_declined or
approval_policy_blocked. denied_before_server_call means the client reported
an approval failure after listing the catalog with no observed tools/call.
Do not infer a GPU failure from a missing call. No automatic retries.

References:
- https://developers.openai.com/codex/mcp/
- https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/mcp_tool_call.rs
