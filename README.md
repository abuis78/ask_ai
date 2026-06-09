# Ask AI — Splunk SOAR App

Provider-agnostic LLM connector for Splunk SOAR On-Premises. One asset, one action,
seven providers — with a shared **System Prompt** and **Iron Laws** that are applied
identically no matter which provider answers.

| | |
|---|---|
| App version | 1.0.0 |
| Min SOAR version | 6.0.0 |
| Python | 3 (3.13 compatible) |
| Publisher | Andreas Buis |
| App type | information |

---

## 1. Overview

`Ask AI` lets playbooks and analysts query a Large Language Model from inside SOAR and
get the answer back as a normal action result (text + token usage + metadata). It
supports seven providers behind a single action:

| Provider key | Backend | API contract |
|---|---|---|
| `openai`    | OpenAI                | Chat Completions (`/chat/completions`) |
| `anthropic` | Anthropic             | Messages (`/v1/messages`) |
| `google`    | Google Gemini         | `generateContent` |
| `bedrock`   | AWS Bedrock           | Converse API (via `boto3`) |
| `custom`    | Any OpenAI-compatible | Chat Completions |
| `lmstudio`  | LM Studio (local)     | Chat Completions |
| `ollama`    | Ollama (local)        | native `/api/chat` |

**Actions**

| Action | Identifier | Purpose |
|---|---|---|
| `test connectivity` | `test_connectivity` | Reachability/auth check against the default provider |
| `ask ai` | `ask_ai` | Send a prompt, get the model's answer |
| `list models` | `list_models` | List available models of a provider ("which models do you have") |

**System Prompt + Iron Laws (provider-agnostic).** Both are asset-config fields. At
runtime they are merged into one canonical *effective system text* — the system prompt
followed by a numbered `## IRON LAWS` block — and injected into each provider's native
system slot:

| Provider | Where the effective system text goes |
|---|---|
| OpenAI / Custom / LM Studio | first `messages[]` entry with `role: system` |
| Anthropic | top-level `system` parameter |
| Google Gemini | `systemInstruction` |
| AWS Bedrock | `system=[{text}]` parameter |
| Ollama | first `messages[]` entry with `role: system` |

---

## 2. Prerequisites

- Splunk SOAR On-Premises 6.0.0+
- Outbound network access from the SOAR host to the chosen provider endpoint(s).
  Cloud providers (OpenAI/Anthropic/Google/Bedrock) require internet egress; local
  providers (LM Studio/Ollama/Custom) require reachability to that host.
- API credentials for whichever cloud providers you intend to use.
- For `bedrock`: `boto3` (declared as a pip3 dependency, installed automatically by SOAR)
  and either static AWS keys or a host IAM role with `bedrock:InvokeModel` /
  `bedrock:ListFoundationModels`.

---

## 3. Binary / System Installation

No system binaries are required. The only Python dependency beyond the SOAR base image
is **`boto3`** (for the AWS Bedrock provider). It is declared in `pip3_dependencies` and
packaged/installed by SOAR on app install — no manual `dnf`/`yum` step.

If you do **not** use Bedrock, no extra setup is needed; `requests` is pre-installed on
SOAR.

---

## 4. App Installation

1. SOAR → **Apps → Install App**.
2. Upload `releases/ask_ai_v1.0.0.tar`.
3. SOAR → **Apps → Ask AI → Configure New Asset**.
4. Fill the asset configuration:
   - `default_provider` — the provider used by *test connectivity* and as the fallback.
   - `default_model` — fallback model when an action omits `model_name`.
   - `system_prompt` / `iron_laws` — your provider-agnostic guardrails (optional).
   - Per-provider credentials / base URLs (only fill the ones you use).
   - `verify_server_cert` — leave **on**; disable only for trusted self-signed local endpoints.
5. Save.

---

## 5. Test Connectivity

Asset → **Test Connectivity**. The app calls the *list-models* endpoint of
`default_provider` (no token cost) and reports how many models are visible. A failure
returns the provider's raw error (e.g. `HTTP 401: invalid api key`).

---

## 6. Actions

### 6.1 `ask ai`

| Parameter | Type | Required | Description |
|---|---|---|---|
| `prompt` | string | yes | The user prompt to send to the model. |
| `model_provider` | string (enum) | no | One of the 7 provider keys. Falls back to `default_provider`. |
| `model_name` | string | no | Model ID. Falls back to `default_model`. |
| `temperature` | numeric | no | Sampling temperature override (0.0–2.0). |
| `max_tokens` | numeric | no | Max output tokens override. |

Output data paths:

| Data path | Type | Description |
|---|---|---|
| `action_result.data.*.response` | string | The model's text answer |
| `action_result.data.*.provider` | string | Resolved provider |
| `action_result.data.*.model` | string | Resolved model |
| `action_result.data.*.finish_reason` | string | Provider stop/finish reason |
| `action_result.data.*.prompt_tokens` | numeric | Input tokens (if reported) |
| `action_result.data.*.completion_tokens` | numeric | Output tokens (if reported) |
| `action_result.data.*.total_tokens` | numeric | Total tokens (if reported) |
| `action_result.data.*.system_prompt_applied` | boolean | Whether system+iron-laws were applied |
| `action_result.summary.response_chars` | numeric | Length of the answer |

### 6.2 `list models`

| Parameter | Type | Required | Description |
|---|---|---|---|
| `model_provider` | string (enum) | no | Provider to list. Falls back to `default_provider`. |

| Data path | Type | Description |
|---|---|---|
| `action_result.data.*.provider` | string | Provider |
| `action_result.data.*.model` | string | Model ID |
| `action_result.summary.num_models` | numeric | Number of models |

### 6.3 `test connectivity`

No parameters. Validates `default_provider`.

**Model-ID note:** model IDs are provider-specific. Examples — OpenAI `gpt-4o`,
Anthropic `claude-sonnet-4-6`, Gemini `gemini-2.5-pro`, Bedrock
`anthropic.claude-3-5-sonnet-20240620-v1:0`, Ollama `llama3.1`. Use `list models` to
discover valid IDs for a provider.

---

## 7. Widget Display

The `ask ai` action ships a custom widget (`ask_ai_view.display_ask_ai`) that renders the
prompt and answer as a chat-style card with provider/model/token chips.

To enable on the Investigation page: **Manage Widgets → Ask AI → toggle On → Save Layout**.

---

## 8. Local Testing

Test JSON (e.g. `/tmp/test_ask_ai.json`):

```json
{
  "identifier": "ask_ai",
  "asset_id": "1",
  "parameters": [{"prompt": "Summarize this alert in one sentence.", "model_provider": "openai", "model_name": "gpt-4o"}],
  "config": {"default_provider": "openai", "openai_api_key": "sk-...", "system_prompt": "You are a SOC assistant.", "iron_laws": "Never invent IOCs.\nAlways stay concise."}
}
```

Run on the SOAR host:

```bash
cd /opt/phantom/apps/ask_ai_*/
phenv python3 ask_ai_connector.py /tmp/test_ask_ai.json
```

The engine module (`ask_ai_utils.py`) has no `phantom` dependency and can be unit-tested
off-box against a mock or a local Ollama/LM Studio server.

---

## 9. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `HTTP 401` / `invalid api key` | Wrong/missing key | Re-check the provider's `*_api_key` field |
| `boto3 is not installed` | Bedrock used, dep missing | Reinstall app so SOAR installs `boto3` |
| `max_tokens` 400 from Anthropic | — | App always sends a default (1024); set `default_max_tokens` if needed |
| `No model name resolved` | No `model_name` and no `default_model` | Set one of them |
| TLS error on local endpoint | Self-signed cert | Set `verify_server_cert` off (trusted networks only) |
| Cloud provider unreachable | Air-gapped SOAR | Use `ollama` / `lmstudio` / `custom` local providers |
| Gemini `blocked the prompt` | Safety filter | Rephrase the prompt |

**Security:** API keys are stored as SOAR `password` fields and are never written to
action logs. Only status messages and non-secret response data are logged.

---

## 10. Changelog

### v1.0.2
- Fix widgets not rendering in the Mission Control / Investigation **Widgets HUD**:
  both custom views now `{% extends 'widgets/widget_template.html' %}` (with title
  blocks), the canonical SOAR widget structure. They previously only defined
  `widget_content`, which renders in the action-result popup but leaves the HUD
  slot empty.

### v1.0.1
- Add custom widget for `list models` (`ask_ai_view.display_list_models`) — models
  are now rendered as a provider-labeled chip grid instead of an empty panel.
- Fix `ask ai` widget overflow: long answers are now height-capped and scroll inside
  the card (`max-height` + `overflow-y: auto`) instead of spilling out of the frame.

### v1.0.0
- Initial release.
- Actions: `test connectivity`, `ask ai`, `list models`.
- Providers: OpenAI, Anthropic, Google Gemini, AWS Bedrock, Custom (OpenAI-compatible),
  LM Studio, Ollama.
- Provider-agnostic System Prompt + Iron Laws.
- Custom answer widget for `ask ai`.
