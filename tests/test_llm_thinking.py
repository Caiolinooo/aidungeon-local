"""Pensamento do Qwen3.x: só a narrativa pensa, com orçamento próprio."""

from app import llm_client

MESSAGES = [{"role": "user", "content": "oi"}]
SAMPLER = {"max_tokens": 300}


def _payload(disable: bool, role: str) -> dict:
    cfg = {"base_url": "http://llama.local/v1", "disable_thinking": disable}
    return llm_client.build_chat_payload(cfg, MESSAGES, sampler=SAMPLER, stop=[],
                                         model="m", role=role)


def test_thinking_off_keeps_the_old_payload():
    payload = _payload(True, "narrative")
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["max_tokens"] == 300
    assert "reasoning_budget_tokens" not in payload


def test_narration_thinks_with_its_own_budget():
    payload = _payload(False, "narrative")
    assert "chat_template_kwargs" not in payload
    assert payload["reasoning_budget_tokens"] == llm_client.THINKING_BUDGET_TOKENS
    # O raciocínio não come os 300 tokens da narração.
    assert payload["max_tokens"] == 300 + llm_client.THINKING_BUDGET_TOKENS


def test_helpers_never_think():
    payload = _payload(False, "assistant")
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["max_tokens"] == 300


def test_stall_guard_counts_reasoning_as_progress():
    guard = llm_client._CallGuard(None, None, stall=(0.0, 5.0))
    guard.started -= 60
    guard.last_progress -= 60
    assert guard._stalled(guard.started + 60)
    guard.progress()
    import time
    assert not guard._stalled(time.monotonic())


NOUS = "https://inference-api.nousresearch.com/v1"


def _nous_payload(disable: bool, role: str) -> dict:
    cfg = {"base_url": NOUS, "disable_thinking": disable}
    return llm_client.build_chat_payload(cfg, MESSAGES, sampler=SAMPLER, stop=[],
                                         model="deepseek/deepseek-v4.1-flash-1017", role=role)


def test_nous_turns_reasoning_off_unless_the_narration_thinks():
    # Sem isso o DeepSeek da Nous raciocina até o limite e devolve content vazio.
    assert _nous_payload(True, "assistant")["reasoning_effort"] == "none"
    assert _nous_payload(True, "narrative")["reasoning_effort"] == "none"
    assert _nous_payload(False, "assistant")["reasoning_effort"] == "none"
    assert "reasoning_effort" not in _nous_payload(False, "narrative")
    assert _nous_payload(True, "assistant")["tags"] == ["user=aidungeon"]


def test_nous_helper_call_sends_reasoning_off():
    import httpx
    seen = {}

    def handler(request):
        import json
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"title": "x"}'}}]})

    cfg = {"base_url": NOUS, "api_key": "k", "model_alias": "deepseek/deepseek-v4.1-flash-1017"}
    out = llm_client.chat_completion(cfg, MESSAGES, role="assistant",
                                     transport=httpx.MockTransport(handler))
    assert out == '{"title": "x"}'
    assert seen["reasoning_effort"] == "none"
    assert seen["tags"] == ["user=aidungeon"]
