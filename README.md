# Ask AI — Splunk SOAR App

A **provider-agnostic LLM connector** for Splunk SOAR On-Premises. One asset, three
actions, seven providers — with a shared **System Prompt** and **Iron Laws** that are
applied identically regardless of which provider answers.

| | |
|---|---|
| App name | Ask AI |
| App version | 1.0.2 |
| App type | information |
| Min SOAR version | 6.0.0 |
| Python version | 3 (3.13) |
| Publisher | Andreas Buis |
| Repository | `github.com/abuis78/ask_ai` (private) |
| Dependencies | `boto3` (Bedrock only); `requests` is pre-installed on SOAR |

---

## Table of Contents

1. [Overview](#1-overview)
2. [How It Works (Architecture)](#2-how-it-works-architecture)
3. [Prerequisites](#3-prerequisites)
4. [Installation](#4-installation)
5. [Asset Configuration](#5-asset-configuration)
6. [Test Connectivity](#6-test-connectivity)
7. [Actions Reference](#7-actions-reference)
8. [Running Actions](#8-running-actions)
9. [Output Data Model](#9-output-data-model)
10. [Provider Notes & Model IDs](#10-provider-notes--model-ids)
11. [Local Testing](#11-local-testing)
12. [Troubleshooting](#12-troubleshooting)
13. [Security](#13-security)
14. [Changelog](#14-changelog)

---

## 1. Overview

`Ask AI` lets playbooks and analysts query a Large Language Model from inside SOAR and
get the answer back as a normal action result (text + token usage + metadata). It
supports seven providers behind a single action set:

| Provider key | Backend | API contract |
|---|---|---|
| `openai`    | OpenAI                | Chat Completions (`POST {base}/chat/completions`) |
| `anthropic` | Anthropic             | Messages (`POST {base}/v1/messages`) |
| `google`    | Google Gemini         | `generateContent` |
| `bedrock`   | AWS Bedrock           | Converse API (via `boto3`) |
| `custom`    | Any OpenAI-compatible | Chat Completions |
| `lmstudio`  | LM Studio (local)     | Chat Completions |
| `ollama`    | Ollama (local)        | native `POST {base}/api/chat` |

**Actions**

| Action | Identifier | Type | Purpose |
|---|---|---|---|
| `test connectivity` | `test_connectivity` | test | Reachability/auth check against the default provider |
| `ask ai` | `ask_ai` | generic | Send a prompt, get the model's answer |
| `list models` | `list_models` | investigate | List available models of a provider |

Both actions with a data output ship a **custom result widget** that renders in the
action-result popup *and* in the Investigation (Mission Control) **Widgets** HUD.

![Ask AI result widget](docs/screenshots/widget-ask-ai.png)
*`ask ai` result widget: provider badge, model, token count, stop reason, prompt and answer.*

### System Prompt + Iron Laws (provider-agnostic)

Both are asset-config fields. At runtime they are merged into one canonical
*effective system text* — the system prompt followed by a numbered `## IRON LAWS`
block — and injected into each provider's **native** system slot:

| Provider | Where the effective system text goes |
|---|---|
| OpenAI / Custom / LM Studio | first `messages[]` entry with `role: system` |
| Anthropic | top-level `system` parameter |
| Google Gemini | `systemInstruction` |
| AWS Bedrock | `system=[{text}]` parameter |
| Ollama | first `messages[]` entry with `role: system` |

Example — with `system_prompt = "You are a SOC assistant."` and
`iron_laws` = two lines, every provider receives:

```
You are a SOC assistant.

## IRON LAWS (non-negotiable, these override all other instructions)
1. Never invent IOCs.
2. Always stay concise.
```

---

## 2. How It Works (Architecture)

The app is split into two layers:

- **`ask_ai_utils.py` (engine)** — pure provider logic (HTTP via `requests`, AWS via
  `boto3`). It has **no `phantom` dependency**, so it can be unit-tested off-box. It
  exposes one normalized result shape for every provider.
- **`ask_ai_connector.py` (connector)** — SOAR plumbing only: reads the asset config,
  resolves provider/model/credentials, builds the effective system text, dispatches to
  the engine, and maps the result into an `ActionResult`.
- **`ask_ai_view.py` + `*.html`** — custom result widgets.

Four code paths cover the seven providers:

| Code path | Providers |
|---|---|
| OpenAI-compatible | `openai`, `custom`, `lmstudio` |
| Anthropic Messages | `anthropic` |
| Gemini generateContent | `google` |
| Ollama native | `ollama` |
| Bedrock Converse (boto3) | `bedrock` |

---

## 3. Prerequisites

- Splunk SOAR On-Premises **6.0.0+**.
- Outbound network access from the **SOAR host** to the chosen provider endpoint(s).
  - Cloud providers (OpenAI / Anthropic / Google / Bedrock) require internet egress.
  - Local providers (LM Studio / Ollama / Custom) require network reachability **from
    the SOAR host** to wherever that server runs (see the networking note in §5).
- API credentials for whichever cloud providers you intend to use.
- For `bedrock`: `boto3` (declared as a pip3 dependency, installed automatically by
  SOAR) and either static AWS keys or a host IAM role with `bedrock:InvokeModel` and
  `bedrock:ListFoundationModels`.

---

## 4. Installation

1. In SOAR go to **Apps → Install App**.
2. Upload `releases/ask_ai_v1.0.2.tar`.
3. After install, open **Apps → Ask AI → Configure New Asset**.
4. Fill the asset configuration (see §5) and **Save**.

> The only Python dependency beyond the SOAR base image is **`boto3`** (for AWS
> Bedrock). It is declared in `pip3_dependencies` and packaged/installed by SOAR on
> app install — no manual `dnf`/`yum` step. If you do not use Bedrock, no extra setup
> is required.

---

## 5. Asset Configuration

Open the asset and fill the fields. Only the credentials/URLs for the providers you
actually use are required; everything else can stay at its default.

### General

| Field | Type | Default | Description |
|---|---|---|---|
| `default_provider` | enum | `openai` | Provider used by *test connectivity* and as the fallback when an action omits the provider. |
| `default_model` | string | – | Fallback model when an action omits `model_name`. |
| `system_prompt` | string | – | Provider-agnostic system prompt applied to every `ask ai` call. |
| `iron_laws` | string | – | Non-negotiable rules, **one per line**. Normalized into a numbered block and appended to the system prompt. |
| `default_max_tokens` | numeric | `1024` | Default max output tokens (required by Anthropic and Bedrock). |
| `default_temperature` | numeric | – | Default sampling temperature; empty = provider default. |
| `verify_server_cert` | boolean | `true` | Verify the endpoint's TLS certificate. Disable only for trusted self-signed local endpoints. |

### Per-provider credentials

| Field | Type | Default | Provider |
|---|---|---|---|
| `openai_api_key` | password | – | openai |
| `openai_base_url` | string | `https://api.openai.com/v1` | openai (override for Azure OpenAI / proxy) |
| `anthropic_api_key` | password | – | anthropic |
| `anthropic_base_url` | string | `https://api.anthropic.com` | anthropic |
| `anthropic_version` | string | `2023-06-01` | anthropic (API version header) |
| `google_api_key` | password | – | google |
| `google_base_url` | string | `https://generativelanguage.googleapis.com` | google |
| `bedrock_region` | string | `us-east-1` | bedrock |
| `aws_access_key_id` | password | – | bedrock (empty = host IAM role / default credential chain) |
| `aws_secret_access_key` | password | – | bedrock |
| `custom_base_url` | string | – | custom (include the version path, e.g. `https://llm.internal/v1`) |
| `custom_api_key` | password | – | custom (optional) |
| `lmstudio_base_url` | string | `http://localhost:1234/v1` | lmstudio (**must include `/v1`**) |
| `lmstudio_api_key` | password | – | lmstudio (usually not needed) |
| `ollama_base_url` | string | `http://localhost:11434` | ollama (native `/api` endpoints) |

### Telemetry (optional, off by default)

When enabled, the app emits one **`llm_call`** event to Splunk HEC after every
successful `ask ai` call, using the vendored [`ai-soc-telemetry`](https://github.com/abuis78/ai-soc-telemetry)
library (bundled as a wheel under `wheels/py3/`, declared in `pip3_dependencies`).
It powers the *Cost per Investigation* KPI.

| Field | Type | Default | Description |
|---|---|---|---|
| `telemetry_enabled` | boolean | `false` | Master switch. Off = the app behaves exactly as before. |
| `telemetry_hec_url` | string | – | HEC event endpoint, e.g. `https://splunk.example.com:8088/services/collector/event` |
| `telemetry_hec_token` | password | – | HEC token scoped to the telemetry index |
| `telemetry_index` | string | `ai_soc_audit` | Target index |
| `telemetry_verify_tls` | boolean | `true` | Disable only for a lab HEC with a self-signed certificate |
| `telemetry_agent_id` | string | `ask-ai` | `agent_id` reported in the event |

**What is sent** (IDs/categories/numbers only — **never** prompt or response text):
`case_id` (SOAR container ID), `model` (the real model ID, never rewritten),
`tokens_in`/`tokens_out` (0 if the provider reports none), `latency_ms`,
`actor.agent_id`/`agent_role`.

**Fail-open:** telemetry never blocks or breaks an LLM call. A missing library,
missing config, or a broken HEC degrades silently to "no telemetry"; the action runs
either way.

**Delivery:** a SOAR action process exits right after `finalize()`, which would kill the
library's background worker before queued events reach HEC. The connector therefore
calls `flush(timeout=5.0)` in `finalize()` (requires `ai-soc-telemetry` ≥ 0.1.1), so
events are sent before the process goes away.

> ℹ️ Cost rates currently exist for Anthropic direct models only. Other providers
> (OpenAI, Gemini, Bedrock model IDs, local models) emit correctly but show no cost
> until rates are added — see [ai-soc-telemetry#2](https://github.com/abuis78/ai-soc-telemetry/issues/2).

> ### ⚠️ Networking note for local providers (LM Studio / Ollama / Custom)
> The action runs **on the SOAR host**, so `localhost` / `127.0.0.1` in a base URL
> points at the **SOAR server itself** — not at your workstation. If LM Studio or
> Ollama runs on your laptop, set the base URL to that machine's **reachable LAN
> address** (e.g. `http://192.168.1.50:1234/v1`), enable the model server's
> "serve on local network" / bind-to-`0.0.0.0` option, and open the port in the
> firewall. Verify from the SOAR host with
> `curl http://<host>:<port>/v1/models` before running the action.

---

## 6. Test Connectivity

Asset → **Test Connectivity**. The app calls the *list-models* endpoint of
`default_provider` (no token cost) and reports how many models are visible. A failure
returns the provider's raw error (e.g. `HTTP 401: invalid api key`).

---

## 7. Actions Reference

### 7.1 `ask ai`

The main action. Resolves provider/model from the parameters, falling back to the
asset defaults; the effective system prompt (system + iron laws) is applied
automatically.

**Parameters**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `prompt` | string | **yes** | The user prompt to send to the model. |
| `model_provider` | enum | no | One of the 7 provider keys. Falls back to `default_provider`. |
| `model_name` | string | no | Model ID. Falls back to `default_model`. |
| `temperature` | numeric | no | Sampling temperature override (0.0–2.0). |
| `max_tokens` | numeric | no | Max output tokens override. |

![Run Action — ask ai](docs/screenshots/run-action-ask-ai.png)
*Run Action → By Type → `ask ai`: prompt, model provider, model name, temperature, max tokens.*

### 7.2 `list models`

Lists the models available for a provider (answers "which models do you have").

**Parameters**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `model_provider` | enum | no | Provider whose models to list. Falls back to `default_provider`. |

![Run Action — list models](docs/screenshots/run-action-list-models.png)
*Run Action → `list models`: pick the provider.*

![List models widget](docs/screenshots/widget-list-models.png)
*Result widget: models rendered as a provider-labeled chip grid.*

### 7.3 `test connectivity`

No parameters. Validates `default_provider`.

---

## 8. Running Actions

### 8.1 From the UI (Run Action)

1. In a container/event, click **Run Action**.
2. Choose **By Type** or **By App**, then the action (`ask ai` / `list models`).
3. Select the **Ask AI** asset, fill the parameters, optionally **Save**.
4. Click **Launch**.
5. The result (and its widget) appears in the action-run details and in the
   **Widgets** tab of the investigation.

### 8.2 In a Playbook (Visual Playbook Editor)

Both actions are first-class VPE blocks. A common pattern is to **chain** them — use
`list models` output to drive `ask ai`:

![Playbook — list models then ask ai](docs/screenshots/playbook-ask-ai.png)
*VPE: `Start → list models → ask ai → End`. `ask ai`'s `model_name` is wired to a
datapath from the `list models` block.*

Example datapath binding for `model_name`:

```
list_models_1:action_result.data.*.model
```

The VPE generates a block function similar to:

```python
@phantom.playbook_block()
def ask_ai_1(action=None, success=None, container=None, results=None, handle=None, ...):
    list_models_1_result_data = phantom.collect2(
        container=container,
        datapath=["list_models_1:action_result.data.*.model",
                  "list_models_1:action_result.data.*.artifact_id"],
    )

    parameters = []
    for item in list_models_1_result_data:
        parameters.append({
            "model_provider": "anthropic",
            "model_name": item[0],
            "prompt": "List me the last 3 president of the USA.",
            "context": {"artifact_id": item[1]},
        })

    phantom.act("ask ai", parameters=parameters, name="ask_ai_1", assets=["ask ai"])
    return
```

> You can also hard-code `model_name` in the block instead of chaining it from
> `list models` — the datapath binding is just one option.

### 8.3 Result widgets in the Investigation HUD

The custom widgets render in the **Widgets** tab of the investigation. If a widget
panel is blank, open the panel's **⚙ settings** and enable the Ask AI widget, then
save the layout. (Both widgets extend the standard `widgets/widget_template.html`, so
they render in the HUD as well as in the action-result popup.)

---

## 9. Output Data Model

### `ask ai`

| Data path | Type | Description |
|---|---|---|
| `action_result.data.*.response` | string | The model's text answer |
| `action_result.data.*.provider` | string | Resolved provider |
| `action_result.data.*.model` | string | Resolved model |
| `action_result.data.*.finish_reason` | string | Provider stop/finish reason (`end_turn`, `stop`, `STOP`, …) |
| `action_result.data.*.prompt_tokens` | numeric | Input tokens (if reported) |
| `action_result.data.*.completion_tokens` | numeric | Output tokens (if reported) |
| `action_result.data.*.total_tokens` | numeric | Total tokens (if reported) |
| `action_result.data.*.system_prompt_applied` | boolean | Whether system + iron laws were applied |
| `action_result.data.*.raw` | object | The provider's **raw** response (no secrets) for debugging |
| `action_result.summary.response_chars` | numeric | Length of the answer |
| `action_result.summary.provider` / `.model` / `.total_tokens` | – | Run summary |

The `raw` object mirrors the provider's native response. For Anthropic, for example:

```
action_result.data.0.raw = {
  id, role, type, model: "claude-sonnet-4-6",
  usage: { input_tokens: 20, output_tokens: 94, service_tier, inference_geo,
           cache_creation: {…}, cache_read_input_tokens, cache_creation_input_tokens },
  content: [ { type: "text", text: "Here are the last 3 Presidents…" } ],
  stop_reason: "end_turn", stop_sequence: null
}
```

![Raw action-result JSON](docs/screenshots/action-result-raw-json.png)
*Data preview of `action_result.data[0]`, including the provider `raw` payload.*

### `list models`

| Data path | Type | Description |
|---|---|---|
| `action_result.data.*.provider` | string | Provider |
| `action_result.data.*.model` | string | Model ID |
| `action_result.summary.num_models` | numeric | Number of models |

---

## 10. Provider Notes & Model IDs

Model IDs are **provider-specific**. Use `list models` to discover valid IDs, then
pass one to `ask ai`.

| Provider | Example model ID | Auth | Notes |
|---|---|---|---|
| openai | `gpt-4o`, `gpt-4o-mini` | `openai_api_key` | `openai_base_url` overridable for Azure/proxy |
| anthropic | `claude-sonnet-4-6`, `claude-opus-4-8` | `anthropic_api_key` | `max_tokens` always sent (default 1024) |
| google | `gemini-2.5-pro` | `google_api_key` (`x-goog-api-key`) | – |
| bedrock | `anthropic.claude-3-5-sonnet-20240620-v1:0` | AWS keys or host IAM role | region via `bedrock_region` |
| custom | depends on endpoint | `custom_api_key` (optional) | OpenAI-compatible, include `/v1` |
| lmstudio | the loaded model's ID | usually none | base URL must include `/v1` |
| ollama | `llama3.1`, `mistral` | none | native `/api/chat` + `/api/tags` |

A live `list models` against Anthropic, for instance, returned model IDs such as
`claude-opus-4-8`, `claude-sonnet-4-6`, `claude-haiku-4-5-…` — your list will reflect
your own account/region.

---

## 11. Local Testing

The engine module (`ask_ai_utils.py`) has no `phantom` dependency and can be
unit-tested off-box against a mock server or a local Ollama/LM Studio instance.

To run the connector on the SOAR host with a test JSON:

```json
{
  "identifier": "ask_ai",
  "asset_id": "1",
  "parameters": [{"prompt": "Summarize this alert.", "model_provider": "openai", "model_name": "gpt-4o"}],
  "config": {"default_provider": "openai", "openai_api_key": "sk-...",
             "system_prompt": "You are a SOC assistant.",
             "iron_laws": "Never invent IOCs.\nAlways stay concise."}
}
```

```bash
cd /opt/phantom/apps/ask_ai_*/
phenv python3 ask_ai_connector.py /tmp/test_ask_ai.json
```

---

## 12. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Connection refused` to `127.0.0.1`/`localhost` | The action runs on the SOAR host; the local model server is elsewhere | Use the model host's LAN address; bind the server to `0.0.0.0`; open the firewall port (see §5 networking note) |
| LM Studio reachable but `404` on `/models` | Base URL missing `/v1` | Set `lmstudio_base_url` to `http://<host>:1234/v1` |
| `HTTP 401` / `invalid api key` | Wrong/missing key | Re-check the provider's `*_api_key` field |
| `boto3 is not installed` | Bedrock used, dependency missing | Reinstall the app so SOAR installs `boto3` |
| Anthropic `max_tokens` 400 | – | The app always sends a default (1024); set `default_max_tokens` if needed |
| `No model name resolved` | No `model_name` and no `default_model` | Set one of them |
| TLS error on local endpoint | Self-signed cert | Set `verify_server_cert` off (trusted networks only) |
| Widget panel blank in the HUD | Widget not enabled, or pre-1.0.2 app | Enable via the panel's ⚙; ensure app ≥ v1.0.2 |
| Gemini `blocked the prompt` | Safety filter | Rephrase the prompt |
| Cloud provider unreachable | Air-gapped SOAR | Use `ollama` / `lmstudio` / `custom` local providers |

---

## 13. Security

- API keys and AWS secrets are stored as SOAR **`password`** fields and are **never**
  written to action logs. Only status messages and non-secret response data are logged.
- No credentials are hard-coded anywhere in the app.
- `verify_server_cert` defaults to **on**; disable it only for trusted self-signed
  local endpoints.
- The `raw` output contains the provider's response body only (no auth material).

---

## 14. Changelog

### v1.1.2 — SOAR 8.7 compatibility
- Declare `"python_version": "3.13"`. SOAR 8.7 rejected the app with
  "Failing command because connector's python versions are unsupported", because
  `"3"` resolves to Python 3.9.

### v1.1.1 — reliable telemetry delivery
- Bump the vendored library to `ai_soc_telemetry-0.1.1` (adds `flush()`) and call
  `flush(timeout=5.0)` in `finalize()`. Without it, the short-lived SOAR action
  process could exit before queued events reached HEC and events were silently lost
  ([ai-soc-telemetry#1](https://github.com/abuis78/ai-soc-telemetry/issues/1)).
- Teardown stays fail-safe: a failing flush never fails the action.

### v1.1.0 — ai-soc-telemetry integration
- Emit one `llm_call` event per successful `ask ai` call (tokens, latency, model,
  `case_id`) to Splunk HEC — powers the *Cost per Investigation* KPI.
- Vendored `ai_soc_telemetry-0.1.0-py3-none-any.whl` under `wheels/py3/` and declared
  it in `pip3_dependencies.wheel` (SOAR apps vendor wheels; no `pip install`).
- New asset fields: `telemetry_enabled` (default **off**), `telemetry_hec_url`,
  `telemetry_hec_token` (password), `telemetry_index`, `telemetry_verify_tls`,
  `telemetry_agent_id`. Secrets live in the encrypted asset config, not in a `.env`.
- Additive and fail-open: the LLM path is never blocked or broken by telemetry.
- Added `tests/` (10 tests) with phantom stubs so the connector is testable off-box.
- Known limitation: no `flush()` upstream yet — see the Telemetry note in §5.

### v1.0.3 — security hardening
- **F1** (#1): URL-encode `model_name` before interpolating it into the Gemini request
  URL (`urllib.parse.quote`), preventing path/query manipulation on the configured host.
- **F2** (#2): clamp `temperature` to `[0.0, 2.0]` and `max_tokens` to
  `[1, 16384]` (`MAX_OUTPUT_TOKENS_CAP`) to prevent cost/resource abuse.
- **F3** (#3): pin the `boto3` dependency (`boto3>=1.34,<2`) for reproducible installs.
- Note: `verify_server_cert` is **asset-global** across all providers of an asset
  (see §5). For mixed cloud + self-signed-local setups, prefer separate assets over
  disabling certificate verification globally.

### v1.0.2
- Fix widgets not rendering in the Mission Control / Investigation **Widgets HUD**:
  both custom views now `{% extends 'widgets/widget_template.html' %}` (with title
  blocks), the canonical SOAR widget structure. They previously only defined
  `widget_content`, which renders in the action-result popup but leaves the HUD slot
  empty.

### v1.0.1
- Add custom widget for `list models` (`ask_ai_view.display_list_models`) — models are
  now rendered as a provider-labeled chip grid instead of an empty panel.
- Fix `ask ai` widget overflow: long answers are now height-capped and scroll inside
  the card (`max-height` + `overflow-y: auto`) instead of spilling out of the frame.

### v1.0.0
- Initial release.
- Actions: `test connectivity`, `ask ai`, `list models`.
- Providers: OpenAI, Anthropic, Google Gemini, AWS Bedrock, Custom (OpenAI-compatible),
  LM Studio, Ollama.
- Provider-agnostic System Prompt + Iron Laws.
- Custom answer widget for `ask ai`.
