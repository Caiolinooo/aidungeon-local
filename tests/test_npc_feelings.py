import json

from app import db, npc_assets, npc_feelings as nf


def _r(name):
    return {"você": "player", "player": "player", "nara": "card-nara"}.get(name.strip().lower())


def test_unknown_kind_is_dropped_and_intensity_clamped():
    assert nf.normalize({"kind": "inexistente"}, 0, _r) is None
    got = nf.normalize({"kind": "medo", "intensity": 400, "toward": "Nara", "cause": "x" * 300}, 10, _r)
    assert (got["intensity"], got["toward"], len(got["cause"]), got["since"], got["updated"]) == (100, "card-nara", 120, 10, 10)


def test_label_with_accent_maps_to_kind():
    assert nf.normalize({"kind": "Gratidão"}, 0, _r)["kind"] == "gratidao"
    assert nf.normalize({"kind": "ciúme"}, 0, _r)["kind"] == "ciume"


def test_same_kind_and_target_merge_and_strengthen():
    a = nf.normalize({"kind": "medo", "intensity": 40, "toward": "player"}, 0, _r)
    b = nf.normalize({"kind": "medo", "intensity": 50, "toward": "player"}, 0, _r)
    merged = nf.merge([a], [b], 0)
    assert len(merged) == 1 and merged[0]["intensity"] == 60


def test_cap_keeps_four_strongest():
    items = [nf.normalize({"kind": k, "intensity": i}, 0, _r)
             for k, i in [("medo", 10), ("raiva", 90), ("alegria", 50), ("culpa", 70), ("tedio", 30)]]
    kinds = [f["kind"] for f in nf.merge([], items, 0)]
    assert kinds == ["raiva", "culpa", "alegria", "tedio"]


def test_decay_by_kind():
    surpresa = nf.normalize({"kind": "surpresa", "intensity": 60}, 0, _r)
    luto = nf.normalize({"kind": "luto", "intensity": 80}, 0, _r)
    assert nf.current([surpresa], 1440) == []
    assert nf.current([luto], 10 * 1440)[0]["intensity"] == 50


def test_dominant_toward_player_and_describe():
    items = [nf.normalize({"kind": "ressentimento", "intensity": 75, "toward": "player"}, 0, _r),
             nf.normalize({"kind": "medo", "intensity": 90, "toward": "Nara"}, 0, _r)]
    top = nf.dominant(items, 0, toward="player")
    assert top["kind"] == "ressentimento"
    assert nf.describe(top, {"player": "você"}) == "ressentimento forte por você"
    assert nf.dominant(items, 0)["kind"] == "medo"


def test_refresh_all_rewrites_only_changed_cards(tmp_db):
    from conftest import make_adventure
    adv = make_adventure()
    with db.session() as conn:
        fresh = nf.normalize({"kind": "luto", "intensity": 80}, 0, _r)
        ada = db.insert_card(conn, adv["id"], type="character", title="Ada", triggers=[], entry="",
                             sheet=json.dumps({"feelings": [fresh]}))
        db.insert_card(conn, adv["id"], type="character", title="Bia", triggers=[], entry="",
                       sheet=json.dumps({}))
        assert nf.refresh_all(conn, adv["id"], 2 * 1440) == 1
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], ada["id"])["sheet"])
        assert [(f["kind"], f["intensity"], f["updated"]) for f in sheet["feelings"]] == [("luto", 74, 2880)]
        # Sem tempo novo, nada muda e nada é regravado.
        assert nf.refresh_all(conn, adv["id"], 2 * 1440) == 0


# --- além do plano: bordas que a mente e as fichas antigas trazem -------------------

def test_normalize_defaults_and_bad_values():
    got = nf.normalize({"kind": "  RAIVA ", "toward": "", "cause": "  muito   barulho "}, 5, _r)
    assert got == {"kind": "raiva", "label": "Raiva", "intensity": 50, "toward": None,
                   "cause": "muito barulho", "since": 5, "updated": 5}
    assert nf.normalize({"kind": "medo", "intensity": -3}, 0, _r)["intensity"] == 1
    assert nf.normalize({"kind": "medo", "intensity": "alta"}, 0, _r)["intensity"] == 50
    assert nf.normalize({"kind": "medo", "intensity": "70"}, 0, _r)["intensity"] == 70
    assert nf.normalize({"kind": "medo", "toward": "Fulano Sumido"}, 0, _r)["toward"] is None
    assert nf.normalize("medo", 0, _r) is None
    assert nf.normalize({"kind": None}, 0, _r) is None


def test_current_drops_malformed_and_sorts():
    items = ["lixo", {"kind": "inexistente", "intensity": 50},
             {"kind": "medo", "intensity": "x"}, {"kind": "medo", "intensity": True},
             {"kind": "alegria", "intensity": 30, "updated": 0},
             {"kind": "raiva", "intensity": 70, "updated": 0}]
    got = nf.current(items, 0)
    assert [f["kind"] for f in got] == ["raiva", "alegria"]
    assert nf.current(None, 0) == [] and nf.current("lixo", 0) == []
    assert items[4]["intensity"] == 30  # não muta a entrada


def test_current_with_clock_behind_does_not_decay_twice():
    raiva = nf.normalize({"kind": "raiva", "intensity": 80}, 1000, _r)
    back = nf.current([raiva], 500)
    assert back[0]["intensity"] == 80
    assert nf.current(back, 1000)[0]["intensity"] == 80


def test_merge_keeps_old_since_and_takes_new_cause():
    a = nf.normalize({"kind": "medo", "intensity": 90, "toward": "player", "cause": "ameaça"}, 0, _r)
    b = nf.normalize({"kind": "medo", "intensity": 20, "toward": "player", "cause": "faca"}, 100, _r)
    c = nf.normalize({"kind": "medo", "intensity": 20, "toward": "Nara"}, 100, _r)
    got = nf.merge([a], [b, c, None, "lixo"], 100)
    mine = [f for f in got if f["toward"] == "player"][0]
    # 90 decai 1 em 100 min (medo: 15/dia), depois max(89, 20) + 10.
    assert (mine["intensity"], mine["cause"], mine["since"], mine["updated"]) == (99, "faca", 0, 100)
    again = nf.merge([a], [dict(b, intensity=95)], 0)
    assert again[0]["intensity"] == 100
    assert len(got) == 2


def test_level_and_base_emotion():
    assert [nf.level(i) for i in (70, 69, 35, 34, 1)] == ["forte", "moderado", "moderado", "leve", "leve"]
    assert nf.base_emotion("paixao") == "tenderness"
    assert nf.base_emotion("ressentimento") == "anger"
    assert nf.base_emotion("Tédio") == "neutral"
    assert nf.base_emotion("inexistente") == "neutral"


def test_table_covers_the_contract():
    assert len(nf.FEELINGS) == 26
    assert nf.FEELINGS["luto"] == ("Luto", "sadness", 3)
    assert nf.FEELINGS["surpresa"] == ("Surpresa", "surprise", 60)
    assert {base for _label, base, _decay in nf.FEELINGS.values()} == {
        "joy", "tenderness", "sadness", "fear", "anger", "disgust", "surprise", "neutral"}


def test_describe_and_view_names():
    medo = nf.normalize({"kind": "medo", "intensity": 40, "toward": "Nara"}, 0, _r)
    tedio = nf.normalize({"kind": "tédio", "intensity": 20}, 0, _r)
    assert nf.describe(medo, {"card-nara": "Nara"}) == "medo moderado por Nara"
    assert nf.describe(medo, {}) == "medo moderado"
    assert nf.describe(tedio, {}) == "tédio leve"
    player = nf.normalize({"kind": "gratidao", "intensity": 80, "toward": "player"}, 0, _r)
    assert nf.describe(player, {}) == "gratidão forte por você"
    assert nf.view(player, {}) == {"kind": "gratidao", "label": "Gratidão", "level": "forte",
                                   "toward": "player", "toward_name": "você"}
    assert nf.view(tedio, {})["toward_name"] == ""


def test_dominant_filters_by_target():
    items = [nf.normalize({"kind": "medo", "intensity": 90, "toward": "Nara"}, 0, _r),
             nf.normalize({"kind": "tedio", "intensity": 20}, 0, _r)]
    assert nf.dominant(items, 0, toward="player") is None
    assert nf.dominant(items, 0, toward=None)["kind"] == "tedio"
    assert nf.dominant([], 0) is None


def test_read_and_write_are_safe_copies():
    item = nf.normalize({"kind": "medo", "intensity": 40}, 0, _r)
    sheet = {"mood": "x", "feelings": [item, "lixo"]}
    assert nf.read(sheet) == [item]
    assert nf.read({"feelings": "lixo"}) == [] and nf.read(None) == []
    assert nf.read(json.dumps(sheet)) == [item]
    out = nf.write(sheet, [item])
    assert out is not sheet and out["feelings"] == [item] and sheet["feelings"][1] == "lixo"
    assert "feelings" not in nf.write(sheet, [])
