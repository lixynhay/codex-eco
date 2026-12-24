# Offline token experiment protocol

Compare standard Codex, Eco v0.6.0 and future Eco versions on identical immutable fixtures. Use a fresh independent invocation for each task and repeat. Record the exact Codex version, model, reasoning effort, fixture SHA-256, cache policy and repeat number. Keep task prompts and scoring criteria identical. Alternate arm order to reduce time/order effects. Never assume a fresh conversation means a cold provider cache.

Capture stdout from one authorized `codex exec --json` invocation in a private local file. Captures may contain source code and prompts: do not commit them. Run `python codex_usage.py capture.jsonl` to obtain aggregate usage. Independently assess the task against a predetermined rubric or executable test. A completed turn alone is not evidence of task success.

For each arm, prepare a JSON array of records with task_id, fixture_sha256, model, reasoning_effort, codex_version, cache_policy, repeat, passed (boolean), and usage (the aggregate usage object). Keep arm/version metadata in the experiment manifest. Run:

    python compare_usage.py baseline.json candidate.json

The comparator requires identical paired keys, rejects duplicates, reports all measured token counts and separately compares pairs where both arms passed. Any baseline-pass/candidate-fail pair fails the quality gate. Missing or failed captures must be reported separately; do not silently discard them. This initial comparator cannot quantify tokens for failed turns without usage events.

Use a development set and a frozen independent holdout; do not tune against holdout results. Report sample size and per-task outcomes. Token counts are not subscription quota units. No live experiment is executed by these scripts.
