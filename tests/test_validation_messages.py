"""O que o pydantic recusa chega ao jogador em português (handler em main.py)."""

from __future__ import annotations

from app.main import _validation_text


def test_missing_and_wrong_type_fields_read_in_portuguese(client):
    res = client.post("/api/auth/login", json={"username": 7})
    assert res.status_code == 422
    error = res.json()["error"]
    assert error["code"] == "validation_error"
    assert "body.username: deve ser texto" in error["message"]
    assert "body.password: campo obrigatório" in error["message"]


def test_limits_choices_and_validator_text():
    assert _validation_text({"type": "string_too_long", "msg": "String should have at most 80 characters",
                             "ctx": {"max_length": 80}}) == "deve ter no máximo 80 caractere(s)"
    assert _validation_text({"type": "literal_error", "msg": "Input should be 'do', 'say' or 'story'",
                             "ctx": {"expected": "'do', 'say' or 'story'"}}) == "deve ser 'do', 'say' ou 'story'"
    assert _validation_text({"type": "greater_than_equal", "msg": "Input should be greater than or equal to 1",
                             "ctx": {"ge": 1}}) == "deve ser no mínimo 1"
    # O texto dos validadores do jogo perde o prefixo inglês do pydantic.
    assert _validation_text({"type": "value_error", "msg": "Value error, não pode ficar em branco"}) \
        == "não pode ficar em branco"


def test_unknown_kind_or_missing_context_keeps_the_original_text():
    assert _validation_text({"type": "uuid_parsing", "msg": "Input should be a valid UUID"}) \
        == "Input should be a valid UUID"
    assert _validation_text({"type": "string_too_long", "msg": "String should have at most 80 characters"}) \
        == "String should have at most 80 characters"
