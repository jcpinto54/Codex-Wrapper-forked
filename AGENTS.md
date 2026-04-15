# Repository Guidelines

## Language
- All assistant responses in this repository should be in English.

---

## What This Project Is

**Codex-Wrapper** is a FastAPI server that uses the OpenAI Codex CLI as its backend.  
It exposes an OpenAI SDK-compatible HTTP API (`/v1/chat/completions`, `/v1/responses`),  
allowing existing OpenAI clients to connect to the Codex CLI by simply changing the `base_url`.

---

## Architecture at a Glance

```
Client (OpenAI SDK / curl)
        │ POST /v1/chat/completions
        │ POST /v1/responses
        │ GET  /v1/models
        ▼
  app/main.py  ─── FastAPI router
        │
        ├── app/deps.py           ← Bearer auth + IP rate limiting
        ├── app/model_registry.py ← Available model list caching & validation
        ├── app/prompt.py         ← messages[] → single prompt string conversion
        ├── app/images.py         ← Image URL/data URI → tmp file saving
        ├── app/security.py       ← Provider URL validation for CODEX_LOCAL_ONLY
        └── app/codex.py          ← `codex exec` subprocess launch & output filtering
                │
                └── [codex exec <prompt> --config ...] (Codex CLI subprocess)
```

### Request Lifecycle (non-stream)

1. `deps.py`: API key verification → rate limit check
2. `model_registry.choose_model()`: normalize and validate model name, parse reasoning effort alias
3. `security.assert_local_only_or_raise()`: inspect provider URL only when `CODEX_LOCAL_ONLY=1`
4. `prompt.build_prompt_and_images()`: messages → text prompt + image URL list
5. `images.save_image_to_temp()`: save images to tmp files under `CODEX_WORKDIR`
6. `codex.run_codex_last_message()`: run `codex exec ... --json --output-last-message <path>`
7. `codex._sanitize_codex_text()`: strip CLI banners and metadata lines from output
8. Return JSON response; delete tmp files in `finally` block

For streaming, step 6 becomes `codex.run_codex()` (AsyncGenerator),  
passing each line through `_CodexOutputFilter.process()` and emitting SSE chunks.

---

## Module Reference

### `app/main.py`
- `startup_event()`: calls `initialize_model_registry()` at server startup
- `GET /v1/models`: returns results of `get_available_models(include_reasoning_aliases=True)`
- `POST /v1/chat/completions`: Chat API endpoint (stream and non-stream)
- `POST /v1/responses`: Responses API endpoint (minimal compatibility)
- The `x_codex` vendor extension field allows per-request overrides of `sandbox`, `reasoning_effort`, and `network_access`

### `app/config.py` — `Settings` (pydantic-settings)
| Attribute | Env var | Default |
|---|---|---|
| `proxy_api_key` | `PROXY_API_KEY` | none (auth disabled) |
| `codex_workdir` | `CODEX_WORKDIR` | `/workspace` |
| `codex_config_dir` | `CODEX_CONFIG_DIR` | none |
| `codex_profile_dir` | `CODEX_WRAPPER_PROFILE_DIR` | `workspace/codex_profile/` |
| `codex_path` | `CODEX_PATH` | `codex` |
| `codex_node_path` | `CODEX_NODE_PATH` | none |
| `sandbox_mode` | `CODEX_SANDBOX_MODE` | `read-only` |
| `workspace_network_access` | `CODEX_WORKSPACE_NETWORK_ACCESS` | `false` |
| `reasoning_effort` | `CODEX_REASONING_EFFORT` | `medium` |
| `local_only` | `CODEX_LOCAL_ONLY` | `false` |
| `timeout_seconds` | `CODEX_TIMEOUT` | 120 |
| `max_parallel_requests` | `CODEX_MAX_PARALLEL_REQUESTS` | 2 |
| `rate_limit_per_minute` | `RATE_LIMIT_PER_MINUTE` | 60 |
| `hide_reasoning` | `CODEX_HIDE_REASONING` | `false` |
| `allow_danger_full_access` | `CODEX_ALLOW_DANGER_FULL_ACCESS` | `false` |
| `model_prefix` | `CODEX_MODEL_PREFIX` | none |
| `prompt_log_dir` | `CODEX_PROMPT_LOG_DIR` | none (disabled) |

- Automatically loads `.env`. Use `CODEX_ENV_FILE` (OS env var) to specify a different file.
- `CODEX_MODEL` is deprecated and ignored (startup warning only).

### `app/codex.py` — Codex CLI Bridge

**Key classes and functions:**
- `CodexError(Exception)`: wraps CLI failures; carries an optional `status_code` attribute for the HTTP status
- `_CodexConcurrencyLimiter`: controls subprocess parallelism with `asyncio.Semaphore`
- `_CodexOutputFilter`: state machine that removes CLI banners, tool output, and metadata lines during streaming
  - Drops lines matching `_KNOWN_METADATA_PREFIXES`
  - Only passes lines that appear after the `assistant:` label as assistant output
  - Skips tool output blocks (JSON prefixed by a `success`/`failed` header)
- `load_builtin_model_presets()`: statically parses `submodules/codex/.../model_presets.rs` to get model list
- `builtin_reasoning_aliases()`: returns a dict of available reasoning efforts per model
- `run_codex()`: AsyncGenerator for streaming — filters and yields line by line
- `run_codex_last_message()`: non-stream — uses `--json --output-last-message <path>` to retrieve only the final message

**Example Codex CLI invocation:**
```bash
codex exec "<PROMPT>" --color never \
  --config sandbox_mode="read-only" \
  --config model_reasoning_effort="medium" \
  --config hide_agent_reasoning=false \
  --config model="o4-mini" \
  --image /tmp/codex-img-xxx.png
```

**Working directory fallback order:**
1. Path specified by `CODEX_WORKDIR`
2. `$TMPDIR/codex-workdir`
3. `~/.cache/codex-wrapper`

**Codex HOME directory fallback order:**
1. `CODEX_CONFIG_DIR`
2. `$CODEX_HOME`
3. `~/.codex`
4. `$CODEX_WORKDIR/.codex`
5. `$TMPDIR/codex`

### `app/model_registry.py`
- `initialize_model_registry()`: called at startup to populate `_AVAILABLE_MODELS` and `_REASONING_ALIAS_MAP`
- `choose_model(requested)`: validates model name, strips `CODEX_MODEL_PREFIX`, and parses effort aliases
  - e.g. `"gpt-5 high"` → `("gpt-5", "high")`
  - effort aliases are only valid if registered in `_REASONING_ALIAS_MAP`
- Alternate names with `-codex` suffix stripped are also auto-registered (`_augment_models`)
- The `gpt-5` family has `low/medium/high/xhigh` aliases by default

### `app/prompt.py`
- `build_prompt_and_images(messages)`: converts OpenAI-format `messages[]` → text prompt + image URL list
  - The `developer` role is treated as `system`
  - When content is an array of typed parts, only `type="text"/"input_text"` parts are extracted
  - Images are collected from `type="image_url"/"input_image"/"image"` parts
  - Output format: `System: ...\n\nUser: ...\nAssistant: ...`
- `normalize_responses_input(inp)`: normalizes Responses API `input` into a messages list

### `app/schemas.py`
- `ChatCompletionRequest`: `model`, `messages`, `stream`, `temperature`, `max_tokens`, `x_codex`
- `XCodexOptions`: `sandbox`, `reasoning_effort`, `network_access`, `hide_reasoning`
- `ResponsesRequest`: `model`, `input`, `stream`, `reasoning`
- Response types: `ChatCompletionResponse`, `ResponsesObject` — OpenAI-compatible format

### `app/deps.py`
- `verify_api_key()`: validates Bearer token only when `PROXY_API_KEY` is set
- `rate_limiter()`: in-memory rate limiter per IP address (using `asyncio.Lock` + dict)

### `app/security.py`
- `assert_local_only_or_raise()`: when `CODEX_LOCAL_ONLY=1`, reads `~/.codex/config.toml`
  and raises `ValueError` if the provider's `base_url` is not localhost
- `_is_local_url()`: considers `localhost`, `127.0.0.1`, `::1`, and `unix://` as local

### `app/images.py`
- `save_image_to_temp(url)`: accepts `data:` URIs, `file:` URIs, and HTTP URLs;
  saves to a tmp file under `CODEX_WORKDIR` and returns the path. Failures raise `ValueError`.

---

## Security Model

| Feature | Default | How to enable |
|---|---|---|
| API authentication | none (open) | set `PROXY_API_KEY` |
| Rate limiting | 60 req/min/IP | change `RATE_LIMIT_PER_MINUTE` |
| Codex sandbox | `read-only` | `CODEX_SANDBOX_MODE` or `x_codex.sandbox` |
| danger-full-access | rejected | requires `CODEX_ALLOW_DANGER_FULL_ACCESS=1` AND explicit request-side flag |
| Local provider enforcement | disabled | `CODEX_LOCAL_ONLY=1` |
| Network access (workspace-write) | disabled | `CODEX_WORKSPACE_NETWORK_ACCESS=1` or `x_codex.network_access=true` |

**Safety gate implementation locations:**
- `main.py` l.75-77: `danger-full-access` gate
- `main.py` l.79-84: `CODEX_LOCAL_ONLY` gate
- `security.py`: provider URL inspection logic

---

## Model Discovery Flow

```
Server startup
  └─ initialize_model_registry()
        ├─ apply_codex_profile_overrides()  ← copy profile files into Codex HOME
        └─ list_codex_models()
              ├─ load_builtin_model_presets()  ← parse submodules/codex/.../model_presets.rs
              └─ _models_from_config()         ← fallback: read model field from ~/.codex/config.toml

GET /v1/models → get_available_models(include_reasoning_aliases=True)
  ← [prefix+]model_name, [prefix+]model_name low, [prefix+]model_name high, ...
```

---

## Profile Override System

Files placed in `workspace/codex_profile/` are copied into Codex HOME at startup:

| Filename (new) | Legacy name | Destination |
|---|---|---|
| `codex_agents.md` | `agent.md` | `$CODEX_HOME/AGENTS.md` |
| `codex_config.toml` | `config.toml` | `$CODEX_HOME/config.toml` |

- Use `CODEX_WRAPPER_PROFILE_DIR` to specify a different directory
- Legacy filenames still work but produce a startup warning

---

## Project Structure & Module Organization

- `app/` — FastAPI service core
- `docs/` — bilingual docs + `ENV.md` (English only), `AGENTS.md` (API usage guide)
- `submodules/codex` — upstream Codex CLI (git submodule); initialize with `git submodule update --init --recursive`
- `workspace/` — scratch area for manual experiments
- `workspace/codex_profile/` — location for profile override files
- `tests/` — pytest test suite
- `scripts/` — helper scripts (e.g. WSL2 portproxy update)

---

## Build, Test, and Development Commands

```bash
# Environment setup
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Run locally with auto-reload
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Run tests
pytest

# Initialize submodule
git submodule update --init --recursive
```

---

## Testing Guidelines

- Place tests in `tests/test_<feature>.py`
- Always mock Codex CLI calls; avoid depending on external processes
- Areas to cover:
  - Both stream and non-stream flows
  - `_CodexOutputFilter` line filtering (metadata removal, tool output skipping)
  - Model name resolution (prefix stripping, effort alias parsing, 404 for unknown models)
  - Sandbox gate (rejection and allowance of `danger-full-access`)
  - Profile bootstrap (file copy verification)
- Test environment variables are set via `tests/.env.test`

**Current test files:**
| File | What it tests |
|---|---|
| `test_codex_output_filter.py` | `_CodexOutputFilter`, `_sanitize_codex_text` |
| `test_codex_model_listing.py` | `list_codex_models`, `_parse_model_listing` |
| `test_codex_parallel.py` | `_CodexConcurrencyLimiter` |
| `test_codex_profile_bootstrap.py` | `apply_codex_profile_overrides` |
| `test_codex_workdir.py` | `_ensure_workdir_exists` fallback behavior |
| `test_codex_hide_reasoning_config.py` | `hide_agent_reasoning` config mapping |
| `test_model_registry_reasoning_aliases.py` | `_REASONING_ALIAS_MAP`, `choose_model` aliases |

---

## Coding Style & Naming Conventions

- Follow PEP 8 with 4-space indentation; functions in `snake_case`, Pydantic models in `PascalCase`
- Keep async boundaries explicit — async FastAPI endpoints delegate to helpers in `app.codex`
- Add type hints and short docstrings to security-sensitive functions
- Format with `black` before committing; do not mix style changes with feature changes

---

## Commit & Pull Request Guidelines

- Start commit messages with prefixes like `feat:`, `fix:`, `docs:`, `test:`, `refactor:`
- Update English and Japanese docs together unless editing an explicitly single-language file
- PRs should describe: the change scenario / `pytest` + manual uvicorn test results / configuration impact
- Changes touching security settings (`CODEX_ALLOW_DANGER_FULL_ACCESS`, `CODEX_LOCAL_ONLY`) must explicitly state risks in the PR

---

## Security & Configuration Tips

- Do not include `.env` in version control; document new variables in `docs/ENV.md`
- Changes touching `sandbox` or `local_only` should explicitly state default behavior in the PR
- When extending Codex CLI integration, verify compatibility with `~/.codex/config.toml` and include migration notes

---

## Common Gotchas

- **`CODEX_MODEL` is ignored** — all models are determined by auto-discovery at startup; setting it produces only a warning with no effect.
- **Do not put `CODEX_HOME` in `.env`** — it is an OS environment variable read directly by the Codex CLI; setting it via `.env` will not work.
- **Place `AGENTS.md` in `CODEX_WORKDIR`** — Codex searches the directory hierarchy there; put wrapper-specific instructions there to apply them to all requests.
- **Remove unconfigured MCP servers from `config.toml`** — unconfigured MCP servers cause timeouts and banner pollution in output.
- **Streaming passes banners through** — non-stream uses `--output-last-message` to get only the final message, while streaming strips banners in real time via `_CodexOutputFilter`. If the filter is incomplete, adjust settings in your Codex CLI profile.
- **`reasoning_effort="minimal"` + `web_search` causes an OpenAI-side error** — the `web_search` tool cannot be used with `minimal` effort; use `low` or higher.
- **`HOST_UID` / `HOST_GID` are for Docker builds only** — `Settings` accepts them but they are not used anywhere inside `app/`.

---

## Cursor Cloud specific instructions

- **Activate the venv** before running any Python command: `source /workspace/.venv/bin/activate`
- **Run tests**: `pytest -v` (all tests mock the Codex CLI; no external credentials needed)
- **Lint check**: `black --check app/ tests/` (the existing codebase may not be fully black-formatted; don't reformat unless asked)
- **Start the dev server**: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload`
- **Model discovery** depends on the git submodule (`submodules/codex`). If `/v1/models` returns fewer models than expected, run `git submodule update --init --recursive`.
- **End-to-end chat requests** require Codex CLI authentication (OAuth or API key via `codex login`). Without credentials, `/v1/chat/completions` returns a 401 upstream error — this is expected and not a bug.
- **Test env vars** are loaded from `tests/.env.test` (sets `CODEX_WORKDIR=/tmp/codex-pytest`). Tests do not need a `.env` file in the project root.
- The dev server picks up code changes automatically via `--reload`; no restart needed for Python file edits.
