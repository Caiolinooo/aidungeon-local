"""Toda tela que muda o mundo grava a revisão na hora, não só o editor de JSON."""
from __future__ import annotations

import io

from PIL import Image

from app import db, lora_scout, scenario_store
from conftest import TEST_AUTH_USER
from test_mods_worlds import _publish
from test_v3 import use_tmp_storage
from voyage_samples import rich_world


def _revs(scenario_id: str) -> list[dict]:
    """Direto no banco: a rota de listar revisões grava uma por conta própria."""
    with db.session() as conn:
        rows = conn.execute(
            "SELECT seq, author, snapshot FROM scenario_revisions WHERE scenario_id=? ORDER BY seq",
            (scenario_id,)).fetchall()
    return [{"seq": row["seq"], "author": row["author"], "snapshot": db._loads(row["snapshot"], {})} for row in rows]


def _scenario(client, **extra) -> str:
    made = client.post("/api/scenarios", json={
        "title": "Costa", "opening_text": "A maré sobe.",
        "story_cards": [{"title": "Ada Vane", "type": "character", "entry": "Capitã."}], **extra})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def test_world_assistant_apply_and_undo_are_revisions(client):
    sid = _scenario(client)
    assert client.put(f"/api/scenarios/{sid}/world", json={"config": {"rules": "d20", "narrator": "Chove."}}).is_success
    start = len(_revs(sid))
    base = f"/api/scenarios/{sid}/world/assist"
    applied = client.post(f"{base}/apply", json={"patch": [{"op": "replace", "path": "/narrator", "value": "Neva."}]})
    assert applied.status_code == 200, applied.text
    rows = _revs(sid)
    assert len(rows) == start + 1 and rows[-1]["author"] == TEST_AUTH_USER
    assert rows[-1]["snapshot"]["world_config"]["narrator"] == "Neva."
    undone = client.post(f"{base}/log/{applied.json()['entry']['id']}/undo")
    assert undone.status_code == 200, undone.text
    rows = _revs(sid)
    assert len(rows) == start + 2 and rows[-1]["snapshot"]["world_config"]["narrator"] == "Chove."
    assert rows[-1]["author"] == TEST_AUTH_USER


def test_linking_reordering_and_removing_world_mods_are_revisions(client):
    version_id = _publish(client)["version"]["id"]
    sid = _scenario(client)
    assert len(_revs(sid)) == 1
    assert client.post(f"/api/scenarios/{sid}/mods", json={"mod_version_id": version_id}).status_code == 200
    rows = _revs(sid)
    assert len(rows) == 2 and rows[-1]["author"] == TEST_AUTH_USER
    assert [row["version_id"] for row in rows[-1]["snapshot"]["world_config"]["mods"]] == [version_id]
    # Ligar de novo não muda nada: nenhuma revisão repetida.
    assert client.post(f"/api/scenarios/{sid}/mods", json={"mod_version_id": version_id}).status_code == 200
    assert len(_revs(sid)) == 2
    assert client.delete(f"/api/scenarios/{sid}/mods/{version_id}").status_code == 200
    rows = _revs(sid)
    assert len(rows) == 3 and "mods" not in rows[-1]["snapshot"]["world_config"]


def test_lora_chosen_for_the_world_is_a_revision(client):
    sid = _scenario(client)
    assert client.put(f"/api/scenarios/{sid}/world", json={"config": {"rules": "d20"}}).is_success
    start = len(_revs(sid))
    lora_scout._apply("scenario", sid, {"name": "aquarela.safetensors", "strength": 0.7, "auto": True})
    rows = _revs(sid)
    assert len(rows) == start + 1
    assert rows[-1]["snapshot"]["world_config"]["image_loras"][0]["name"] == "aquarela.safetensors"


def test_card_art_set_in_the_visual_editor_is_a_revision(client, tmp_path):
    use_tmp_storage(tmp_path)
    sid = _scenario(client)
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (9, 9, 200)).save(out, format="JPEG")
    sent = client.post(f"/api/scenarios/{sid}/media/cards",
                       data={"mode": "upload", "title": "Ada Vane", "card_type": "character"},
                       files={"file": ("arte.jpg", out.getvalue(), "image/jpeg")})
    assert sent.status_code == 200, sent.text
    rows = _revs(sid)
    assert len(rows) == 2 and rows[-1]["author"] == TEST_AUTH_USER
    assert rows[-1]["snapshot"]["story_cards"][0]["image_id"] == sent.json()["image"]["id"]
    assert "image_id" not in rows[0]["snapshot"]["story_cards"][0]
    # Voltar à revisão anterior tira a arte da ficha; a imagem não é apagada.
    first = client.get(f"/api/scenarios/{sid}/revisions").json()["revisions"][-1]
    assert client.post(f"/api/scenarios/{sid}/revisions/{first['id']}/restore").status_code == 200
    assert "image_id" not in client.get(f"/api/scenarios/{sid}").json()["story_cards"][0]
    assert client.get(f"/api/media/images/{sent.json()['image']['id']}").status_code == 200


def test_every_way_of_creating_a_scenario_starts_its_history(client, monkeypatch):
    from app import assistant
    made = {}
    # Importar um arquivo de mundo.
    made["import"] = client.post("/api/scenarios/world/import-file", json={"document": rich_world()}).json()["id"]
    # Gerar pela premissa.
    block = {"name": "Porto", "description": "Uma escolha difícil no porto."}
    monkeypatch.setattr(assistant, "_chat_object", lambda *a, **kw: {
        "locations": [block, dict(block, name="Mina")], "npcs": [dict(block, name="Ana")],
        "heroes": [dict(block, name="Brisa")], "equipment": dict(block, name="Anel"),
        "faction": dict(block, name="Guarda"), "openings": [dict(block, name="Encontro"), dict(block, name="Chegada")]})
    generated = client.post("/api/scenarios/world/generate", json={"title": "Costa gerada", "description": "Uma ilha."})
    assert generated.status_code == 201, generated.text
    made["generate"] = generated.json()["id"]
    # Montar a partir de uma página pública.
    setup = client.post("/api/scenarios/world/import-setup", json={
        "title": "Ilha", "description": "Uma vila", "source": "https://example.com/mundo",
        "starts": [dict(block, name="Cais")], "heroes": [dict(block, name="Barqueira")],
        "modes": [dict(block, name="Medium")]})
    assert setup.status_code == 201, setup.text
    made["setup"] = setup.json()["id"]
    # Rascunho do assistente de aventura.
    draft = client.post("/api/adventures/from-draft", json={"draft": {
        "title": "Porto", "opening_text": "A maré baixou.",
        "story_cards": [{"title": "Cais", "type": "location", "entry": "Pedra molhada."}]}})
    assert draft.status_code == 201, draft.text
    with db.session() as conn:
        made["draft"] = db.get_adventure(conn, draft.json().get("id") or draft.json()["adventure"]["id"])["scenario_id"]
    for name, sid in made.items():
        rows = _revs(sid)
        assert len(rows) == 1 and rows[0]["author"] == TEST_AUTH_USER, name
        assert rows[0]["snapshot"]["title"], name
    assert _revs(made["generate"])[0]["snapshot"]["world_config"]
    # Restaurar uma revisão também entra no histórico na hora.
    sid = made["import"]
    assert client.patch(f"/api/scenarios/{sid}", json={"description": "Outra."}).status_code == 200
    first = client.get(f"/api/scenarios/{sid}/revisions").json()["revisions"][-1]["id"]
    assert client.post(f"/api/scenarios/{sid}/revisions/{first}/restore").status_code == 200
    assert [row["seq"] for row in _revs(sid)] == [1, 2, 3]


def test_a_world_written_before_this_keeps_its_old_state_in_the_history(client):
    """Estado que nunca virou revisão (gravado por uma versão antiga) não se perde:
    ele entra no histórico antes da mudança seguinte."""
    version_id = _publish(client)["version"]["id"]
    sid = _scenario(client)
    with db.session() as conn:
        db.set_scenario_world(conn, sid, {"rules": "d20", "narrator": "Estado antigo."})
    assert len(_revs(sid)) == 1
    assert client.post(f"/api/scenarios/{sid}/mods", json={"mod_version_id": version_id}).status_code == 200
    rows = _revs(sid)
    assert [row["seq"] for row in rows] == [1, 2, 3]
    assert rows[1]["snapshot"]["world_config"] == {"rules": "d20", "narrator": "Estado antigo."} and rows[1]["author"] == ""
    assert rows[2]["snapshot"]["world_config"]["mods"] and rows[2]["author"] == TEST_AUTH_USER
    with db.session() as conn:
        assert scenario_store.record(conn, sid, "") is None  # nada pendente
