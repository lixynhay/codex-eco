# Codex Eco

[![Version](https://img.shields.io/badge/version-0.6.0-blue)](https://github.com/lixynhay/codex-eco/tree/v0.6.0)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![MCP](https://img.shields.io/badge/protocol-MCP-555)
![Local inference](https://img.shields.io/badge/inference-local-22863a)

**Compact, local repository context for OpenAI Codex.**

Codex Eco is a Python MCP server and Codex plugin that retrieves relevant source excerpts within a configurable character budget. It is designed to reduce unnecessary repository context, not to replace Codex or guarantee subscription savings.

## Features

- Default lexical search without models, GPU or paid APIs.
- Optional local semantic search, hybrid retrieval and neural reranking.
- Git-aware source selection, relative paths and line-numbered excerpts.
- Persistent SQLite vector cache and optional local usage statistics.
- Explicit model activation, SHA-256 verification and idle shutdown.
- Python standard library implementation; no pip dependencies for the core.

## Search modes

| Mode | Method | Requirements |
| --- | --- | --- |
| `lexical` (default) | Keyword and path matching | Python |
| `semantic` | Cosine similarity over local embeddings | Git, llama.cpp, embedding GGUF, CUDA |
| `hybrid` | Semantic + sparse file ranking using RRF | Same as semantic |
| `rerank` | Semantic candidates + BF16 relevance scoring, two parallel slots | Both GGUF models and CUDA |

Neural modes operate on small Git repositories. Reranking adds Python function/class names to model input and selects up to four excerpts. On failure Eco falls back to semantic or lexical retrieval; inspect the response header.

## Requirements and tested environments

| Component | Requirement / validation |
| --- | --- |
| Python | 3.10+ intended; automated tests verified with 3.12 |
| OS | Windows local integration; Windows and Ubuntu offline CI verified on [PR #2](https://github.com/lixynhay/codex-eco/pull/2) |
| Git | Required for neural retrieval and tracked-file scope |
| GPU | NVIDIA CUDA device 0 for neural modes; not needed for lexical |
| Inference | CUDA-enabled `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp) |
| Client | OpenAI Codex, local marketplace and MCP via stdio |

### Local test workstation

| Component | Tested configuration |
| --- | --- |
| OS | Windows 11 Pro 26H2 x64, build 26300.10251 |
| Python | 3.12.10, 64-bit |
| GPU | NVIDIA GeForce RTX 4060 Ti, 8 GB (8188 MiB reported) |
| System RAM | 15.83 GiB usable |
| NVIDIA driver | 621.47 |
| CUDA | 13.5 reported by NVIDIA driver; standalone CUDA Toolkit not installed |
| llama.cpp | 1.2.0-dev, build 13678, commit `8fc662071` |
| CPU | Intel Core i5-12400F |

Linux GPU inference, macOS and other accelerators are not validated by these results.

## Quick start (Windows)

Clone the repository and select the release:

```powershell
git clone https://github.com/lixynhay/codex-eco.git
cd codex-eco
git checkout v0.6.0
python -m unittest discover -v
python configure.py
```

**Warning:** `configure.py` overwrites the repository-local `.mcp.json`. Use it for a fresh checkout only; preserve existing configuration on upgrades.

The generated configuration uses the current Python executable and the absolute path to `server.py`. Register this repository as a local marketplace in Codex using the included [.agents/plugins/marketplace.json](.agents/plugins/marketplace.json), install Codex Eco and restart the client. The plugin manifest is in [.codex-plugin/plugin.json](.codex-plugin/plugin.json). Alternatively, configure the generated `eco` stdio server in an MCP-compatible client.

Example Codex prompt:

```text
$eco Call eco_context for the current repository with search_mode="lexical",
query="authentication token validation", max_chars=4000.
Inspect the relevant source lines before answering.
```

## Optional local AI models

Download the exact GGUF files separately; models and executables are not bundled.

| Model | File |
| --- | --- |
| [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) | `Qwen3-Embedding-0.6B-Q8_0.gguf` |
| [Qwen3-Reranker-0.6B BF16](https://huggingface.co/Mungert/Qwen3-Reranker-0.6B-GGUF) | `Qwen3-Reranker-0.6B-bf16.gguf` |

Set absolute paths in the MCP server environment, or for direct PowerShell tests:

```powershell
$env:ECO_MODEL_PATH = "C:\models\Qwen3-Embedding-0.6B-Q8_0.gguf"
$env:ECO_RERANK_PATH = "C:\models\Qwen3-Reranker-0.6B-bf16.gguf"
$env:ECO_LLAMA_SERVER = "C:\llama.cpp\llama-server.exe"
python -B engine.py --verify
python -B engine.py --test
python -B benchmark.py
```

For installed plugins, set these variables in the `mcpServers.eco.env` object of the local MCP configuration. Preserve other fields. Embedding defaults to a file adjacent to engine.py or the local CodexEco models directory; reranker defaults to the directory containing the embedding model.

Both models are checksum-verified before launch. The embedding produces 1024-dimensional vectors. GPU free-memory prechecks are 1536 MiB for embedding and 2560 MiB for reranker after embedding is loaded; these are not total VRAM requirements. Both processes use independent 300-second idle timers. Use `eco_model_control` with `action="stop"` to stop both owned servers.

## Release validation and performance

The v0.6.0 preview was exercised locally on Windows before installation over v0.5.0 (commit `4aa7a8b`). Both GGUF models ran simultaneously with two reranker slots. All 49 checked requests completed without errors or fallback. Both owned servers stopped after testing.

Warm retrieval results from that development regression run:

| Mode | Median | p95 | Evidence | Top-1 | Top-3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Semantic | 75.93 ms | 98.28 ms | 6/12 | 6/12 | 9/12 |
| Rerank | 378.86 ms | 405.04 ms | 8/12 | 6/12 | Not reported here |

Latency was measured over 24 requests per mode; quality counts refer to one pass of 12 questions. These are development-set results, not an independent benchmark. Warm latency excludes Codex processing and app-server transport. Hardware and workloads affect results.

The preview also reported a cold run of 8.28 s, approximately 3532 MiB additional sampled GPU memory and approximately 3 GiB combined process RAM. GPU memory is a device-wide sampled delta, not an exact allocation or minimum requirement.

Post-install validation reported 40 passing unit tests, discovery of all six MCP tools, two successful rerank calls and 153/153 cached vectors on the repeated call. Model shutdown was also verified. See [release notes](RELEASE-0.6.0.md) for methodology and limitations.

## MCP tools

| Tool | Purpose |
| --- | --- |
| `eco_context` | Retrieve bounded excerpts; root, query, optional search_mode and max_chars |
| `eco_model_status` | Inspect model and GPU state without starting inference |
| `eco_model_control` | Start embedding smoke test or stop both owned servers |
| `eco_stats` | Current process counters |
| `eco_history` | Recent local retrieval records |
| `eco_benchmark` | Compare two successful history IDs |

## Telemetry and privacy

Eco does not call external inference APIs. Local model requests use loopback HTTP. Returned excerpts are sent to the connected agent, whose own data policies apply.

SQLite telemetry retains up to 10,000 calls with timing, counts and mode metadata, not query text, source paths or source excerpts. Set `ECO_TELEMETRY=0` to disable telemetry; this does not disable vector caching. `ECO_DATA_DIR` changes the local storage directory. Vector caches contain derived project data and should be treated as confidential.

```powershell
python report.py --limit 5
python report.py --compare 1 2
```

The comparison uses response characters, not actual Codex tokens or subscription usage. No verified percentage of token or quota savings is claimed.

## Limitations and security

- Partial retrieval only; verify original source before editing or answering.
- Character budget: 1,000–30,000. Neural index: up to 512 ten-line blocks.
- Scan limits: 20,000 entries, 1,500 text files and approximately 16 MB of reads; individual files above 250,000 bytes are skipped.
- Git scope uses tracked working-tree files; ordinary folder search can include untracked files. Name filters do not guarantee secret removal.
- Loopback model servers have no authentication. Use trusted machines and authorized project directories only.
- Abnormal MCP termination may leave child processes running.
- No universal retrieval-quality, GPU compatibility or token-savings guarantee.

## Development

```powershell
python -m unittest discover -v
```

The 40-test suite covers retrieval, model lifecycle, vector caching, reranking, hybrid search and telemetry using mocked inference where appropriate. Hardware checks are separate. See [open pull requests](https://github.com/lixynhay/codex-eco/pulls) for ongoing validation work.

## Project status

v0.6.0 is the current release baseline. Further validation, retrieval scalability and actual token measurement are development goals, not shipped features.

Issues and reproducible benchmark reports are welcome. Do not include private code, secrets or local databases in reports.

This is an independent project, not an official OpenAI or Qwen product. Model weights and third-party tools are subject to their respective licenses. No repository license is asserted here.
