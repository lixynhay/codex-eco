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
