# File: ask_ai_connector.py
#
# Copyright 2026 Andreas Buis
#
# Splunk SOAR connector for the "Ask AI" app — a provider-agnostic LLM gateway.
# All actual provider calls live in ask_ai_utils.py (the engine); this module only
# does SOAR plumbing: config/credential resolution, building the effective system
# prompt (system prompt + iron laws) and mapping results into ActionResults.

import time

import phantom.app as phantom
from phantom.action_result import ActionResult
from phantom.base_connector import BaseConnector

import ask_ai_utils as engine

try:
    from ai_soc_telemetry import TelemetryClient, events
    HAS_TELEMETRY = True
except ImportError:
    HAS_TELEMETRY = False


class AskAiConnector(BaseConnector):

    def __init__(self):
        super().__init__()
        self._config = None
        self._telemetry = None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    def initialize(self):
        self._config = self.get_config()
        self._telemetry = self._build_telemetry()
        return phantom.APP_SUCCESS

    def finalize(self):
        # A SOAR action process exits right after finalize(), which would kill the
        # telemetry client's daemon worker before it can drain queued events, so
        # flush before the process goes away.
        if self._telemetry is not None:
            try:
                self._telemetry.flush(timeout=5.0)
            except Exception as exc:  # noqa: BLE001 - teardown must never fail an action
                self.save_progress("Telemetry flush failed ({}) - action unaffected.".format(exc))
        return phantom.APP_SUCCESS

    # ------------------------------------------------------------------ #
    # Config / resolution helpers
    # ------------------------------------------------------------------ #
    def _cfg(self, key, default=None):
        value = self._config.get(key)
        if value is None or value == "":
            return default
        return value

    def _cfg_bool(self, key, default):
        value = self._config.get(key, default)
        if isinstance(value, str):
            return value.strip().lower() not in ("false", "0", "no", "")
        return bool(value)

    def _verify_cert(self):
        # SOAR boolean config -> default True (secure by default).
        return self._cfg_bool("verify_server_cert", True)

    def _build_telemetry(self):
        """Build the ai-soc-telemetry client, or None.

        Never raises: the audit path must never block or break an LLM call, so any
        missing dependency/config or construction error degrades to 'no telemetry'.
        """
        if not self._cfg_bool("telemetry_enabled", False):
            return None
        if not HAS_TELEMETRY:
            self.save_progress("Telemetry enabled but ai_soc_telemetry is not available - continuing without telemetry.")
            return None
        hec_url = self._cfg("telemetry_hec_url")
        hec_token = self._cfg("telemetry_hec_token")
        if not hec_url or not hec_token:
            self.save_progress("Telemetry enabled but HEC URL/token missing - continuing without telemetry.")
            return None
        try:
            return TelemetryClient(
                hec_url=hec_url,
                hec_token=hec_token,
                index=self._cfg("telemetry_index", "ai_soc_audit"),
                source="ask-ai",
                verify_tls=self._cfg_bool("telemetry_verify_tls", True),
            )
        except Exception as exc:  # noqa: BLE001 - telemetry must never break the app
            self.save_progress("Telemetry init failed ({}) - continuing without telemetry.".format(exc))
            return None

    def _emit_llm_call(self, model, result, latency_ms):
        """Emit one llm_call event. Never raises (fail-open, see mother spec)."""
        if self._telemetry is None:
            return
        try:
            self._telemetry.emit(events.llm_call(
                agent={
                    "agent_id": self._cfg("telemetry_agent_id", "ask-ai"),
                    "agent_role": "ask-ai",
                },
                case_id=str(self.get_container_id()),
                model=model,
                tokens_in=result.get("prompt_tokens") or 0,
                tokens_out=result.get("completion_tokens") or 0,
                latency_ms=latency_ms,
            ))
        except Exception as exc:  # noqa: BLE001 - never block the LLM path
            self.save_progress("Telemetry emit failed ({}) - action unaffected.".format(exc))

    def _effective_system(self):
        return engine.build_effective_system(
            self._cfg("system_prompt", ""), self._cfg("iron_laws", "")
        )

    def _base_url(self, provider):
        keymap = {
            "openai": "openai_base_url",
            "anthropic": "anthropic_base_url",
            "google": "google_base_url",
            "custom": "custom_base_url",
            "lmstudio": "lmstudio_base_url",
            "ollama": "ollama_base_url",
        }
        cfg_key = keymap.get(provider)
        return self._cfg(cfg_key, engine.DEFAULT_BASE_URLS.get(provider, ""))

    def _resolve_call_params(self, param):
        """Resolve provider/model/temperature/max_tokens from action params with config fallback."""
        provider = engine.normalize_provider(
            param.get("model_provider") or self._cfg("default_provider", "openai")
        )
        model = param.get("model_name") or self._cfg("default_model", "")
        temperature = engine.clamp_float(
            param.get("temperature") if param.get("temperature") is not None
            else self._cfg("default_temperature"),
            0.0, 2.0,
        )
        max_tokens = engine.clamp_int(
            param.get("max_tokens") if param.get("max_tokens") is not None
            else self._cfg("default_max_tokens", engine.DEFAULT_MAX_TOKENS),
            1, engine.MAX_OUTPUT_TOKENS_CAP,
        )
        return provider, model, temperature, max_tokens

    # ------------------------------------------------------------------ #
    # Provider dispatch (chat)
    # ------------------------------------------------------------------ #
    def _dispatch_chat(self, provider, model, prompt, system, temperature, max_tokens):
        verify = self._verify_cert()
        if provider in ("openai", "custom", "lmstudio"):
            api_key_map = {
                "openai": "openai_api_key",
                "custom": "custom_api_key",
                "lmstudio": "lmstudio_api_key",
            }
            return engine.call_openai_compatible(
                self._base_url(provider), self._cfg(api_key_map[provider]),
                model, prompt, system, temperature, max_tokens, verify=verify,
            )
        if provider == "anthropic":
            return engine.call_anthropic(
                self._base_url("anthropic"), self._cfg("anthropic_api_key"),
                model, prompt, system, temperature, max_tokens,
                anthropic_version=self._cfg("anthropic_version", engine.DEFAULT_ANTHROPIC_VERSION),
                verify=verify,
            )
        if provider == "google":
            return engine.call_gemini(
                self._base_url("google"), self._cfg("google_api_key"),
                model, prompt, system, temperature, max_tokens, verify=verify,
            )
        if provider == "ollama":
            return engine.call_ollama(
                self._base_url("ollama"), model, prompt, system,
                temperature, max_tokens, verify=verify,
            )
        if provider == "bedrock":
            return engine.call_bedrock(
                self._cfg("bedrock_region", "us-east-1"),
                self._cfg("aws_access_key_id"), self._cfg("aws_secret_access_key"),
                model, prompt, system, temperature, max_tokens,
            )
        raise engine.AskAIError("Unknown or unsupported provider: '{}'".format(provider))

    def _dispatch_list_models(self, provider):
        verify = self._verify_cert()
        if provider in ("openai", "custom", "lmstudio"):
            api_key_map = {
                "openai": "openai_api_key",
                "custom": "custom_api_key",
                "lmstudio": "lmstudio_api_key",
            }
            return engine.list_models_openai_compatible(
                self._base_url(provider), self._cfg(api_key_map[provider]), verify=verify
            )
        if provider == "anthropic":
            return engine.list_models_anthropic(
                self._base_url("anthropic"), self._cfg("anthropic_api_key"),
                anthropic_version=self._cfg("anthropic_version", engine.DEFAULT_ANTHROPIC_VERSION),
                verify=verify,
            )
        if provider == "google":
            return engine.list_models_gemini(
                self._base_url("google"), self._cfg("google_api_key"), verify=verify
            )
        if provider == "ollama":
            return engine.list_models_ollama(self._base_url("ollama"), verify=verify)
        if provider == "bedrock":
            return engine.list_models_bedrock(
                self._cfg("bedrock_region", "us-east-1"),
                self._cfg("aws_access_key_id"), self._cfg("aws_secret_access_key"),
            )
        raise engine.AskAIError("Unknown or unsupported provider: '{}'".format(provider))

    # ------------------------------------------------------------------ #
    # Action: test connectivity
    # ------------------------------------------------------------------ #
    def _handle_test_connectivity(self, param):
        action_result = self.add_action_result(ActionResult(dict(param)))
        provider = engine.normalize_provider(self._cfg("default_provider", "openai"))
        self.save_progress("Testing connectivity against default provider: {}".format(provider))
        try:
            models = self._dispatch_list_models(provider)
        except engine.AskAIError as exc:
            self.save_progress("Connectivity test failed.")
            return action_result.set_status(phantom.APP_ERROR, str(exc))
        except Exception as exc:  # noqa: BLE001
            self.save_progress("Connectivity test failed.")
            return action_result.set_status(phantom.APP_ERROR, "Unexpected error: {}".format(exc))

        self.save_progress("Reachable. {} model(s) visible for provider '{}'.".format(len(models), provider))
        return action_result.set_status(phantom.APP_SUCCESS, "Test Connectivity Passed")

    # ------------------------------------------------------------------ #
    # Action: ask ai
    # ------------------------------------------------------------------ #
    def _handle_ask_ai(self, param):
        action_result = self.add_action_result(ActionResult(dict(param)))

        prompt = param.get("prompt")
        if not prompt:
            return action_result.set_status(phantom.APP_ERROR, "Parameter 'prompt' is required.")

        provider, model, temperature, max_tokens = self._resolve_call_params(param)
        if not provider:
            return action_result.set_status(phantom.APP_ERROR, "No model provider resolved (param or default).")
        if provider not in engine.PROVIDERS:
            return action_result.set_status(
                phantom.APP_ERROR,
                "Unsupported provider '{}'. Supported: {}".format(provider, ", ".join(engine.PROVIDERS)),
            )
        if not model:
            return action_result.set_status(
                phantom.APP_ERROR,
                "No model name resolved. Provide 'model_name' or set 'default_model' in the asset.",
            )

        system = self._effective_system()
        self.save_progress("Asking {} (model: {})".format(provider, model))

        started = time.monotonic()
        try:
            result = self._dispatch_chat(provider, model, prompt, system, temperature, max_tokens)
        except engine.AskAIError as exc:
            return action_result.set_status(phantom.APP_ERROR, str(exc))
        except Exception as exc:  # noqa: BLE001
            return action_result.set_status(phantom.APP_ERROR, "Unexpected error: {}".format(exc))
        latency_ms = int((time.monotonic() - started) * 1000)

        self._emit_llm_call(model, result, latency_ms)

        data = dict(result)
        data["provider"] = provider
        data["model"] = model
        data["system_prompt_applied"] = bool(system)
        action_result.add_data(data)

        action_result.update_summary({
            "provider": provider,
            "model": model,
            "total_tokens": result.get("total_tokens"),
            "response_chars": len(result.get("response") or ""),
        })
        return action_result.set_status(
            phantom.APP_SUCCESS,
            "Answer received from {} ({} chars).".format(provider, len(result.get("response") or "")),
        )

    # ------------------------------------------------------------------ #
    # Action: list models
    # ------------------------------------------------------------------ #
    def _handle_list_models(self, param):
        action_result = self.add_action_result(ActionResult(dict(param)))
        provider = engine.normalize_provider(
            param.get("model_provider") or self._cfg("default_provider", "openai")
        )
        if provider not in engine.PROVIDERS:
            return action_result.set_status(
                phantom.APP_ERROR,
                "Unsupported provider '{}'. Supported: {}".format(provider, ", ".join(engine.PROVIDERS)),
            )
        self.save_progress("Listing models for provider: {}".format(provider))

        try:
            models = self._dispatch_list_models(provider)
        except engine.AskAIError as exc:
            return action_result.set_status(phantom.APP_ERROR, str(exc))
        except Exception as exc:  # noqa: BLE001
            return action_result.set_status(phantom.APP_ERROR, "Unexpected error: {}".format(exc))

        for model_id in models:
            action_result.add_data({"provider": provider, "model": model_id})

        action_result.update_summary({"provider": provider, "num_models": len(models)})
        return action_result.set_status(
            phantom.APP_SUCCESS, "Found {} model(s) for provider '{}'.".format(len(models), provider)
        )

    # ------------------------------------------------------------------ #
    # Dispatch
    # ------------------------------------------------------------------ #
    def handle_action(self, param):
        handlers = {
            "test_connectivity": self._handle_test_connectivity,
            "ask_ai": self._handle_ask_ai,
            "list_models": self._handle_list_models,
        }
        action_id = self.get_action_identifier()
        handler = handlers.get(action_id)
        if handler is None:
            return self.set_status(phantom.APP_ERROR, "Unknown action: {}".format(action_id))
        return handler(param)


if __name__ == "__main__":
    import sys
    import json

    if len(sys.argv) < 2:
        print("Usage: phenv python3 ask_ai_connector.py <test_json_file>")
        sys.exit(1)

    with open(sys.argv[1]) as f:
        in_json = json.loads(f.read())

    connector = AskAiConnector()
    connector.print_progress_message = True
    ret_val = connector._handle_action(json.dumps(in_json), None)
    print(json.dumps(json.loads(ret_val), indent=4))
    sys.exit(0)
