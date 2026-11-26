# File: tests/test_telemetry_integration.py
#
# Copyright 2026 Andreas Buis
#
# Tests for the ai-soc-telemetry integration (handoff-ask-ai-integration.md §8).
# The central guarantee: telemetry is additive and fail-open — it must never block
# or break the LLM path.

import ask_ai_connector


class FakeTelemetry:
    """Captures emitted events instead of shipping them to HEC."""

    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


class BoomTelemetry:
    """Simulates a broken telemetry path."""

    def emit(self, event):
        raise RuntimeError("boom")


def _result(**overrides):
    """A normalized engine result as every provider adapter returns it."""
    data = {
        "response": "hi",
        "finish_reason": "end_turn",
        "prompt_tokens": 20,
        "completion_tokens": 94,
        "total_tokens": 114,
        "raw": {},
    }
    data.update(overrides)
    return data


def _connector(config=None, telemetry=None):
    conn = ask_ai_connector.AskAiConnector()
    conn._test_config = dict(config or {})
    conn.initialize()
    if telemetry is not None:
        conn._telemetry = telemetry
    return conn


def test_telemetry_library_importable():
    """Guard: without the wheel installed, the emit tests would false-green."""
    assert ask_ai_connector.HAS_TELEMETRY, "install ai_soc_telemetry wheel to run these tests"


def test_llm_call_emitted_after_model_call(monkeypatch):
    """One LLM call produces exactly one llm_call event with correct token counts."""
    tele = FakeTelemetry()
    conn = _connector({"default_provider": "anthropic"}, telemetry=tele)
    monkeypatch.setattr(conn, "_dispatch_chat", lambda *a, **k: _result())

    conn._handle_ask_ai({"prompt": "p", "model_provider": "anthropic", "model_name": "claude-sonnet-4-6"})

    assert len(tele.events) == 1
    event = tele.events[0]
    assert event["event_type"] == "llm_call"
    assert event["llm"]["model"] == "claude-sonnet-4-6"
    assert event["llm"]["tokens_in"] == 20
    assert event["llm"]["tokens_out"] == 94
    assert event["llm"]["latency_ms"] >= 0
    assert event["case_id"] == "117"
    assert event["actor"] == {"agent_id": "ask-ai", "agent_role": "ask-ai"}


def test_telemetry_failure_never_breaks_ask_ai(monkeypatch):
    """A telemetry failure must NEVER block the LLM path (fail-open)."""
    conn = _connector({"default_provider": "anthropic"}, telemetry=BoomTelemetry())
    monkeypatch.setattr(conn, "_dispatch_chat", lambda *a, **k: _result())

    status = conn._handle_ask_ai({"prompt": "p", "model_name": "claude-sonnet-4-6"})

    assert status is True
    assert conn.action_results[-1].get_data()[0]["response"] == "hi"


def test_no_event_and_no_client_when_disabled(monkeypatch):
    """Telemetry off by default: app behaves exactly as before."""
    conn = _connector({"default_provider": "anthropic"})
    assert conn._telemetry is None
    monkeypatch.setattr(conn, "_dispatch_chat", lambda *a, **k: _result())

    status = conn._handle_ask_ai({"prompt": "p", "model_name": "claude-sonnet-4-6"})

    assert status is True


def test_missing_token_counts_emit_zero(monkeypatch):
    """Providers that report no usage emit 0 rather than None (llm_call wants int)."""
    tele = FakeTelemetry()
    conn = _connector({"default_provider": "ollama"}, telemetry=tele)
    monkeypatch.setattr(
        conn, "_dispatch_chat",
        lambda *a, **k: _result(prompt_tokens=None, completion_tokens=None, total_tokens=None),
    )

    conn._handle_ask_ai({"prompt": "p", "model_provider": "ollama", "model_name": "llama3.1"})

    assert tele.events[0]["llm"]["tokens_in"] == 0
    assert tele.events[0]["llm"]["tokens_out"] == 0


def test_model_string_is_not_bent(monkeypatch):
    """The real model ID is reported verbatim, even if it has no cost rate yet."""
    tele = FakeTelemetry()
    conn = _connector({"default_provider": "openai"}, telemetry=tele)
    monkeypatch.setattr(conn, "_dispatch_chat", lambda *a, **k: _result())

    conn._handle_ask_ai({"prompt": "p", "model_provider": "openai", "model_name": "gpt-4o"})

    assert tele.events[0]["llm"]["model"] == "gpt-4o"


def test_custom_agent_id_from_asset(monkeypatch):
    tele = FakeTelemetry()
    conn = _connector({"default_provider": "anthropic", "telemetry_agent_id": "ask-ai-lab"}, telemetry=tele)
    monkeypatch.setattr(conn, "_dispatch_chat", lambda *a, **k: _result())

    conn._handle_ask_ai({"prompt": "p", "model_name": "claude-sonnet-4-6"})

    assert tele.events[0]["actor"]["agent_id"] == "ask-ai-lab"


def test_no_event_when_llm_call_fails(monkeypatch):
    """A failed LLM call must not emit a success event."""
    import ask_ai_utils as engine

    tele = FakeTelemetry()
    conn = _connector({"default_provider": "anthropic"}, telemetry=tele)

    def boom(*a, **k):
        raise engine.AskAIError("HTTP 401")

    monkeypatch.setattr(conn, "_dispatch_chat", boom)

    status = conn._handle_ask_ai({"prompt": "p", "model_name": "claude-sonnet-4-6"})

    assert status is False
    assert tele.events == []


def test_finalize_flushes_queued_events():
    """A SOAR action process exits after finalize(); queued events must be flushed."""
    class FlushSpy:
        def __init__(self):
            self.flushed = []

        def emit(self, event):
            pass

        def flush(self, timeout=5.0):
            self.flushed.append(timeout)
            return True

    spy = FlushSpy()
    conn = _connector({"default_provider": "anthropic"}, telemetry=spy)

    assert conn.finalize() is True
    assert spy.flushed == [5.0]


def test_finalize_without_telemetry_is_noop():
    conn = _connector({"default_provider": "anthropic"})
    assert conn._telemetry is None
    assert conn.finalize() is True


def test_finalize_never_fails_when_flush_raises():
    """Teardown must never fail an action, even if flushing blows up."""
    class BoomFlush:
        def emit(self, event):
            pass

        def flush(self, timeout=5.0):
            raise RuntimeError("boom")

    conn = _connector({"default_provider": "anthropic"}, telemetry=BoomFlush())

    assert conn.finalize() is True


def test_build_telemetry_requires_url_and_token():
    """Enabled but unconfigured must degrade to 'no telemetry', not crash."""
    conn = _connector({"telemetry_enabled": True})
    assert conn._telemetry is None


def test_build_telemetry_constructs_client(monkeypatch):
    """Client is built from the asset config (not from_env), with SOAR-correct values."""
    captured = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(ask_ai_connector, "TelemetryClient", FakeClient)
    monkeypatch.setattr(ask_ai_connector, "HAS_TELEMETRY", True)

    conn = ask_ai_connector.AskAiConnector()
    conn._test_config = {
        "telemetry_enabled": True,
        "telemetry_hec_url": "https://splunk.example.com:8088/services/collector/event",
        "telemetry_hec_token": "hec-token",
        "telemetry_verify_tls": False,
    }
    conn.initialize()

    assert isinstance(conn._telemetry, FakeClient)
    assert captured["hec_url"] == "https://splunk.example.com:8088/services/collector/event"
    assert captured["hec_token"] == "hec-token"
    assert captured["index"] == "ai_soc_audit"
    assert captured["source"] == "ask-ai"
    assert captured["verify_tls"] is False
