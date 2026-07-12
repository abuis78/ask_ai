# File: ask_ai_utils.py
#
# Copyright 2026 Andreas Buis
#
# Provider-agnostic LLM engine for the "Ask AI" Splunk SOAR app.
#
# This module deliberately has NO dependency on the `phantom` package so that it
# can be unit-tested outside of SOAR. The connector (ask_ai_connector.py) does the
# SOAR plumbing and delegates every provider call to the functions below.
#
# Supported providers and their native API contract:
#   openai / custom / lmstudio -> OpenAI Chat Completions  (POST {base}/chat/completions)
#   anthropic                  -> Anthropic Messages        (POST {base}/v1/messages)
#   google                     -> Gemini generateContent    (POST {base}/v1beta/models/{m}:generateContent)
#   ollama                     -> Ollama native chat         (POST {base}/api/chat)
#   bedrock                    -> AWS Bedrock Converse        (boto3 bedrock-runtime.converse)
#
# Every chat function returns a normalized dict:
#   {
#     "response":          <str>   the model's text answer,
#     "finish_reason":     <str>,
#     "prompt_tokens":     <int|None>,
#     "completion_tokens": <int|None>,
#     "total_tokens":      <int|None>,
#     "raw":               <dict>  provider raw response (no secrets),
#   }

import re
from urllib.parse import quote

import requests

DEFAULT_TIMEOUT = 120
DEFAULT_MAX_TOKENS = 1024
MAX_OUTPUT_TOKENS_CAP = 16384
DEFAULT_ANTHROPIC_VERSION = "2023-06-01"

PROVIDERS = ["openai", "anthropic", "google", "bedrock", "custom", "lmstudio", "ollama"]

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "google": "https://generativelanguage.googleapis.com",
    "lmstudio": "http://localhost:1234/v1",
    "ollama": "http://localhost:11434",
}

IRON_LAWS_HEADER = "## IRON LAWS (non-negotiable, these override all other instructions)"

_PROVIDER_ALIASES = {
    "open-ai": "openai",
    "openai-compatible": "openai",
    "gemini": "google",
    "google-gemini": "google",
    "googleai": "google",
    "vertex": "google",
    "aws": "bedrock",
    "aws-bedrock": "bedrock",
    "amazon": "bedrock",
    "amazon-bedrock": "bedrock",
    "lm-studio": "lmstudio",
    "lm_studio": "lmstudio",
}


class AskAIError(Exception):
    """Raised for any provider/transport error with a human-readable message."""


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def normalize_provider(provider):
    """Lower-case + alias a provider string to one of PROVIDERS. Returns '' if empty."""
    if not provider:
        return ""
    p = str(provider).strip().lower()
    return _PROVIDER_ALIASES.get(p, p)


def _strip_bullet(line):
    """Remove a leading list marker ('1.', '2)', '-', '*', '•') from a line."""
    return re.sub(r"^\s*(?:\d+[.)]|[-*•])\s+", "", line).strip()


def build_effective_system(system_prompt, iron_laws):
    """Merge the provider-agnostic system prompt and iron laws into one system text.

    Iron laws are normalized into a numbered, clearly delimited block so that the
    same canonical instruction text is injected into every provider's native
    system slot. Returns '' when both inputs are empty.
    """
    parts = []
    sp = (system_prompt or "").strip()
    il = (iron_laws or "").strip()
    if sp:
        parts.append(sp)
    if il:
        laws = [_strip_bullet(ln) for ln in il.splitlines() if ln.strip()]
        laws = [law for law in laws if law]
        if laws:
            block = [IRON_LAWS_HEADER]
            for idx, law in enumerate(laws, 1):
                block.append("{}. {}".format(idx, law))
            parts.append("\n".join(block))
    return "\n\n".join(parts).strip()


def coerce_float(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def coerce_int(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def clamp_float(value, lo, hi, default=None):
    """Coerce to float and clamp into [lo, hi]; return default if not a number."""
    v = coerce_float(value)
    if v is None:
        return default
    return max(lo, min(hi, v))


def clamp_int(value, lo, hi, default=None):
    """Coerce to int and clamp into [lo, hi]; return default if not a number."""
    v = coerce_int(value)
    if v is None:
        return default
    return max(lo, min(hi, v))


def _truncate(text, limit=800):
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[:limit] + "...(truncated)"


def _request(method, url, headers=None, json_body=None, timeout=DEFAULT_TIMEOUT, verify=True):
    try:
        resp = requests.request(
            method, url, headers=headers, json=json_body, timeout=timeout, verify=verify
        )
    except requests.exceptions.RequestException as exc:
        raise AskAIError("HTTP request to {} failed: {}".format(url, exc))
    if resp.status_code < 200 or resp.status_code >= 300:
        raise AskAIError("HTTP {} from {}: {}".format(resp.status_code, url, _truncate(resp.text)))
    if not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        raise AskAIError("Non-JSON response from {}: {}".format(url, _truncate(resp.text)))


def _empty_usage():
    return {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}


# --------------------------------------------------------------------------- #
# Chat: OpenAI-compatible (OpenAI, Custom, LM Studio)
# --------------------------------------------------------------------------- #
def call_openai_compatible(
    base_url, api_key, model, prompt, system="", temperature=None,
    max_tokens=None, timeout=DEFAULT_TIMEOUT, verify=True,
):
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer {}".format(api_key)

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {"model": model, "messages": messages}
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    data = _request("POST", url, headers, payload, timeout, verify)

    try:
        choice = data["choices"][0]
        text = choice["message"]["content"]
        finish = choice.get("finish_reason", "")
    except (KeyError, IndexError, TypeError):
        raise AskAIError("Unexpected OpenAI-compatible response: {}".format(_truncate(str(data))))

    usage = data.get("usage") or {}
    return {
        "response": text,
        "finish_reason": finish,
        "prompt_tokens": coerce_int(usage.get("prompt_tokens")),
        "completion_tokens": coerce_int(usage.get("completion_tokens")),
        "total_tokens": coerce_int(usage.get("total_tokens")),
        "raw": data,
    }


# --------------------------------------------------------------------------- #
# Chat: Anthropic Messages
# --------------------------------------------------------------------------- #
def call_anthropic(
    base_url, api_key, model, prompt, system="", temperature=None, max_tokens=None,
    anthropic_version=DEFAULT_ANTHROPIC_VERSION, timeout=DEFAULT_TIMEOUT, verify=True,
):
    if not api_key:
        raise AskAIError("Anthropic API key is not configured.")
    url = base_url.rstrip("/") + "/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": anthropic_version or DEFAULT_ANTHROPIC_VERSION,
        "Content-Type": "application/json",
    }
    # max_tokens is a REQUIRED field for the Anthropic Messages API.
    payload = {
        "model": model,
        "max_tokens": max_tokens if max_tokens is not None else DEFAULT_MAX_TOKENS,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        payload["system"] = system
    if temperature is not None:
        payload["temperature"] = temperature

    data = _request("POST", url, headers, payload, timeout, verify)

    try:
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    except (AttributeError, TypeError):
        raise AskAIError("Unexpected Anthropic response: {}".format(_truncate(str(data))))

    usage = data.get("usage") or {}
    in_tok = coerce_int(usage.get("input_tokens"))
    out_tok = coerce_int(usage.get("output_tokens"))
    total = None
    if in_tok is not None or out_tok is not None:
        total = (in_tok or 0) + (out_tok or 0)
    return {
        "response": text,
        "finish_reason": data.get("stop_reason", ""),
        "prompt_tokens": in_tok,
        "completion_tokens": out_tok,
        "total_tokens": total,
        "raw": data,
    }


# --------------------------------------------------------------------------- #
# Chat: Google Gemini
# --------------------------------------------------------------------------- #
def call_gemini(
    base_url, api_key, model, prompt, system="", temperature=None,
    max_tokens=None, timeout=DEFAULT_TIMEOUT, verify=True,
):
    if not api_key:
        raise AskAIError("Google API key is not configured.")
    url = base_url.rstrip("/") + "/v1beta/models/{}:generateContent".format(quote(model, safe=""))
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}

    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    gen_config = {}
    if temperature is not None:
        gen_config["temperature"] = temperature
    if max_tokens is not None:
        gen_config["maxOutputTokens"] = max_tokens
    if gen_config:
        payload["generationConfig"] = gen_config

    data = _request("POST", url, headers, payload, timeout, verify)

    candidates = data.get("candidates") or []
    if not candidates:
        block = (data.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise AskAIError("Gemini blocked the prompt: {}".format(block))
        raise AskAIError("Gemini returned no candidates: {}".format(_truncate(str(data))))

    cand = candidates[0]
    parts = ((cand.get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts)
    usage = data.get("usageMetadata") or {}
    return {
        "response": text,
        "finish_reason": cand.get("finishReason", ""),
        "prompt_tokens": coerce_int(usage.get("promptTokenCount")),
        "completion_tokens": coerce_int(usage.get("candidatesTokenCount")),
        "total_tokens": coerce_int(usage.get("totalTokenCount")),
        "raw": data,
    }


# --------------------------------------------------------------------------- #
# Chat: Ollama (native)
# --------------------------------------------------------------------------- #
def call_ollama(
    base_url, model, prompt, system="", temperature=None,
    max_tokens=None, timeout=DEFAULT_TIMEOUT, verify=True,
):
    url = base_url.rstrip("/") + "/api/chat"
    headers = {"Content-Type": "application/json"}

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {"model": model, "messages": messages, "stream": False}
    options = {}
    if temperature is not None:
        options["temperature"] = temperature
    if max_tokens is not None:
        options["num_predict"] = max_tokens
    if options:
        payload["options"] = options

    data = _request("POST", url, headers, payload, timeout, verify)

    message = data.get("message") or {}
    text = message.get("content", "")
    if not text and "error" in data:
        raise AskAIError("Ollama error: {}".format(data["error"]))
    in_tok = coerce_int(data.get("prompt_eval_count"))
    out_tok = coerce_int(data.get("eval_count"))
    total = None
    if in_tok is not None or out_tok is not None:
        total = (in_tok or 0) + (out_tok or 0)
    return {
        "response": text,
        "finish_reason": data.get("done_reason", "stop" if data.get("done") else ""),
        "prompt_tokens": in_tok,
        "completion_tokens": out_tok,
        "total_tokens": total,
        "raw": data,
    }


# --------------------------------------------------------------------------- #
# Chat: AWS Bedrock (Converse API via boto3)
# --------------------------------------------------------------------------- #
def _bedrock_client(service, region, access_key, secret_key):
    try:
        import boto3
    except ImportError:
        raise AskAIError(
            "boto3 is not installed on the SOAR host. Required for the AWS Bedrock provider."
        )
    kwargs = {"region_name": region or "us-east-1"}
    if access_key and secret_key:
        kwargs["aws_access_key_id"] = access_key
        kwargs["aws_secret_access_key"] = secret_key
    try:
        return boto3.client(service, **kwargs)
    except Exception as exc:  # noqa: BLE001 - surface any boto3 config error verbatim
        raise AskAIError("Failed to create boto3 {} client: {}".format(service, exc))


def call_bedrock(
    region, access_key, secret_key, model, prompt, system="",
    temperature=None, max_tokens=None,
):
    client = _bedrock_client("bedrock-runtime", region, access_key, secret_key)

    inference = {}
    inference["maxTokens"] = max_tokens if max_tokens is not None else DEFAULT_MAX_TOKENS
    if temperature is not None:
        inference["temperature"] = float(temperature)

    request = {
        "modelId": model,
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "inferenceConfig": inference,
    }
    if system:
        request["system"] = [{"text": system}]

    try:
        data = client.converse(**request)
    except Exception as exc:  # noqa: BLE001 - boto3 raises ClientError etc.
        raise AskAIError("Bedrock converse failed: {}".format(exc))

    try:
        blocks = data["output"]["message"]["content"]
        text = "".join(b.get("text", "") for b in blocks)
    except (KeyError, TypeError):
        raise AskAIError("Unexpected Bedrock response: {}".format(_truncate(str(data))))

    usage = data.get("usage") or {}
    return {
        "response": text,
        "finish_reason": data.get("stopReason", ""),
        "prompt_tokens": coerce_int(usage.get("inputTokens")),
        "completion_tokens": coerce_int(usage.get("outputTokens")),
        "total_tokens": coerce_int(usage.get("totalTokens")),
        "raw": {k: v for k, v in data.items() if k != "ResponseMetadata"},
    }


# --------------------------------------------------------------------------- #
# List models
# --------------------------------------------------------------------------- #
def list_models_openai_compatible(base_url, api_key, timeout=DEFAULT_TIMEOUT, verify=True):
    url = base_url.rstrip("/") + "/models"
    headers = {}
    if api_key:
        headers["Authorization"] = "Bearer {}".format(api_key)
    data = _request("GET", url, headers, None, timeout, verify)
    return [m.get("id") for m in (data.get("data") or []) if m.get("id")]


def list_models_anthropic(
    base_url, api_key, anthropic_version=DEFAULT_ANTHROPIC_VERSION, timeout=DEFAULT_TIMEOUT, verify=True
):
    if not api_key:
        raise AskAIError("Anthropic API key is not configured.")
    url = base_url.rstrip("/") + "/v1/models"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": anthropic_version or DEFAULT_ANTHROPIC_VERSION,
    }
    data = _request("GET", url, headers, None, timeout, verify)
    return [m.get("id") for m in (data.get("data") or []) if m.get("id")]


def list_models_gemini(base_url, api_key, timeout=DEFAULT_TIMEOUT, verify=True):
    if not api_key:
        raise AskAIError("Google API key is not configured.")
    url = base_url.rstrip("/") + "/v1beta/models"
    headers = {"x-goog-api-key": api_key}
    data = _request("GET", url, headers, None, timeout, verify)
    out = []
    for m in data.get("models") or []:
        name = m.get("name") or ""
        out.append(name.split("/")[-1] if name else name)
    return [n for n in out if n]


def list_models_ollama(base_url, timeout=DEFAULT_TIMEOUT, verify=True):
    url = base_url.rstrip("/") + "/api/tags"
    data = _request("GET", url, None, None, timeout, verify)
    return [m.get("name") for m in (data.get("models") or []) if m.get("name")]


def list_models_bedrock(region, access_key, secret_key):
    client = _bedrock_client("bedrock", region, access_key, secret_key)
    try:
        data = client.list_foundation_models()
    except Exception as exc:  # noqa: BLE001
        raise AskAIError("Bedrock list_foundation_models failed: {}".format(exc))
    return [m.get("modelId") for m in data.get("modelSummaries", []) if m.get("modelId")]
