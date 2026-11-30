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
