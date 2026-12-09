"""Progressão, skills, níveis e relações entre NPCs."""

from __future__ import annotations

from app import progression


def test_xp_unlocks_levels_and_skills():
    sheet = {}
    updated = progression.add_xp(sheet, 105)
    current = progression.progression_of(updated)
    assert current["level"] == 2
    assert current["xp"] == 105
    assert "persuade" in current["unlocked"]
    assert progression.can_use(updated, "persuade")
    assert not progression.can_use(updated, "absolute_command")


def test_high_level_unlocks_stronger_abilities():
    updated = progression.add_xp({}, 1300)
    current = progression.progression_of(updated)
    assert current["level"] == 14
    assert "absolute_command" in current["unlocked"]
    assert "reality_dominion" in current["unlocked"]
    assert "legendary_blow" in current["unlocked"]


def test_npc_relationships_are_persistent_and_directional():
    sheet = {}
    updated = progression.update_relation(
        sheet, "npc2", trust=20, fear=5, affinity=15, event="Ajudou na fuga",
    )
    relation = progression.relation_with(updated, "npc2")
    assert relation["trust"] == 60
    assert relation["fear"] == 15
    assert relation["affinity"] == 45
    assert relation["history"] == ["Ajudou na fuga"]
    other = progression.update_relation(updated, "npc2", trust=-10, event="Traiu")
    assert progression.relation_with(other, "npc2")["trust"] == 50
def test_relationship_context_describes_npc_links():
    import json
    cards = [
        {"id": "a", "title": "Alok", "sheet": "{}"},
        {"id": "b", "title": "Maria", "sheet": "{}"},
    ]
    cards[0]["sheet"] = json.dumps(
        progression.update_relation(cards[0]["sheet"], "b", trust=30, affinity=20, event="Parceria")
    )
    context = progression.relationship_context(cards)
    assert "Alok" in context
    assert "Maria" in context
    assert "Parceria" in context


def _dense(n: int) -> list[dict]:
    import json
    cards = [{"id": f"c{i}", "title": f"NPC {i}", "sheet": {}} for i in range(n)]
    for i, card in enumerate(cards):
        sheet: dict = {}
        for j in range(n):
            if i != j:
                sheet = progression.update_relation(sheet, f"c{j}", affinity=(i * 7 + j * 3) % 60 - 30,
                                                    event=f"evento {i}-{j}")
        card["sheet"] = json.dumps(sheet)
    return cards


def test_relationship_context_can_focus_on_present_people_without_history():
    cards = _dense(6)
    full = progression.relationship_context(cards)
    assert full.count("\n") == 6 * 5 - 1 and "(evento" in full
    only = progression.relationship_context(cards, only_ids={"c0", "c1", "c2"}, history=False)
    lines = only.splitlines()
    assert len(lines) == 6 and "(" not in only
    assert all("NPC 3" not in line and "NPC 5" not in line for line in lines)
    top = progression.relationship_context(cards, only_ids={"c0", "c1", "c2"}, limit=2, history=False)
    assert len(top.splitlines()) == 2
    scores = sorted((abs(progression.relation_with(__import__("json").loads(c["sheet"]), o)["affinity"] - 50), c["id"], o)
                    for c in cards[:3] for o in ("c0", "c1", "c2") if o != c["id"])
    strongest = scores[-1]
    assert f"NPC {strongest[1][1:]} → NPC {strongest[2][1:]}" in top
    assert progression.relationship_context(cards, only_ids=set()) == ""


def test_portrait_clip_relation_stages_only_for_the_roster_and_at_most_six():
    from app import jobs
    sheet: dict = {}
    for i in range(20):
        sheet = progression.update_relation(sheet, f"c{i}", affinity=i)
    sheet = progression.update_relation(sheet, "gone", affinity=10)
    roster = [{"id": f"c{i}", "title": f"NPC {i}"} for i in range(10)]
    bits = jobs._relation_stage_bits(sheet, roster)
    assert 0 < len(bits) <= 6
    assert all(bit.startswith("toward NPC ") for bit in bits)
    assert jobs._relation_stage_bits(sheet, []) == []
