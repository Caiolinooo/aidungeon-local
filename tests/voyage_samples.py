"""Mundo V38 de exemplo, escrito à mão para os testes: nada vem do Voyage.

A estrutura segue o contrato público conferido (Creator API 1.5.0-preview, V38
revisão 4): cada registro é `entities[id] = {id, components: {<Tipo>: dados}}`,
com `Order` para a posição, `Template` nas definições de mundo, áreas listadas
pelo local em `areas: {id: true}`, a voz com `label` e `voiceTag`, o tipo de NPC
com as três listas de dano e os dois marcadores de versão. Os campos que o
contrato não descreve seguem o que `voyage_creator` lê; as variações toleradas
têm teste próprio em tests/test_voyage_contract.py.
"""
from __future__ import annotations

# Componentes que são definição de mundo: o servidor põe `Template` neles.
DEFINITIONS = ("ItemDefinition", "NPCType", "Resource", "Skill", "Ability", "StoryStart", "GameMode", "Trait",
               "TraitCategory", "PremadeCharacter", "Quest", "Arc", "QuestTrigger", "TriggerDefinition",
               "NarrativeEvent", "WorldVoice")


def ent(kind, **fields):
    return {"components": {kind: fields}}


def rich_world():
    entities = {
        "rlMar": ent("Realm", name="Mar de Cima", description="Tudo acima da linha d'água.", initialKnown=True),
        "regNorte": ent("Region", name="Costa Norte", description="Pedra e vento.", x=0, y=0, initialKnown=True,
                        realm="rlMar", minLevel=1, maxLevel=3),
        "regSul": ent("Region", name="Charco Sul", description="Lama e junco.", x=1, y=0),
        "locFarol": ent("Location", name="Farol Velho", description="Uma torre caiada.", region="regNorte",
                        x=2, y=3, areas={"arLant": True}),
        "locCais": ent("Location", name="Cais", description="Tábuas molhadas.", region="regNorte", x=5, y=3),
        "locGruta": ent("Location", name="Gruta", description="Só na maré baixa.", region="regNorte",
                        x=9, y=9, hidden=True),
        "locCharco": ent("Location", name="Charco", description="Água parada.", region="regSul", x=1, y=1),
        "arLant": ent("Area", name="Lanterna", description="Topo.", paths=[]),
        "facGuarda": ent("Faction", name="Guarda do Farol", description="Vigias da costa.",
                         hiddenInfo="Vendem a luz aos contrabandistas.", members=["npcBruma"]),
        "ntVigia": ent("NPCType", name="Vigia", description="Gente do farol.",
                       vulnerabilities=["frio"], resistances=["fogo"], immunities=["veneno"],
                       healthScale=1.5, abilities=["abFacho"], items=["itLamp"]),
        "npcBruma": ent("NPC", name="Irmã Bruma", description="Cuida da lanterna.", personality="Seca e leal.",
                        hiddenInfo="Sabe do contrabando.", currentLocation="locFarol", faction="facGuarda",
                        type="ntVigia", worldVoiceId="voBruma"),
        "npcTito": ent("NPC", name="Tito", description="Barqueiro.", currentLocation="locCais", faction="facGuarda"),
        "lore1": ent("WorldLore", name="A grande maré", text="A cada sete anos o mar sobe até a torre."),
        "abFacho": ent("Ability", name="Facho", description="Um clarão que cega.", cooldown=3, damageType="fogo"),
        "tcOficio": ent("TraitCategory", name="Ofício", description="O que você fazia antes.", startingPicks=1),
        "resFolego": ent("Resource", name="Fôlego", max=10, initial=6),
        "trMar": ent("Trait", name="Marinheiro", description="Cresceu no convés.", category="tcOficio",
                     traitNarrativeEffects="Nunca enjoa.",
                     attributes=[{"attribute": "vigor", "modifier": 1}], abilities=["abFacho"],
                     startingItems=[{"item": "itLamp", "quantity": 1}],
                     resources=[{"resource": "resFolego", "modifier": 2}]),
        "itLamp": ent("ItemDefinition", name="Lamparina", description="Luz de óleo.", value=5, tier="comum"),
        "itCorda": ent("ItemDefinition", name="Corda", description="Dez braças."),
        "pmBrisa": ent("PremadeCharacter", name="Brisa", description="Barqueira.",
                       backstory="Perdeu o barco na última maré.", traits=["trMar"],
                       attributes={"vigor": 2}, items=[{"item": "itLamp", "quantity": 2}]),
        "gmCalmo": ent("GameMode", name="Calmo", description="Para ler.", instructions="Narre devagar.",
                       difficulty="easy", npcIntentInstructions="NPCs ajudam.",
                       askTheNarratorPrompt="Responda curto.", isDefault=True),
        "gmDuro": ent("GameMode", name="Duro", description="Para sofrer.", instructions="Sem piedade.",
                      difficulty="hard"),
        "arcLuz": ent("Arc", name="A luz roubada", theme="Lealdade", premise="A lanterna some.",
                      conclusion="A luz volta ou a costa escurece.", secrets=["A Guarda vendeu a lente."], minQuests=1),
        "qLuz": ent("Quest", name="Acender a luz", description="Suba e acenda.", objectives=["obSubir"], arc="arcLuz"),
        "obSubir": ent("Objective", name="Subir a escada"),
        "evTempestade": ent("NarrativeEvent", name="Tempestade", beats="O vento vira e o mar engrossa.", targetTurns=4),
        "voBruma": ent("WorldVoice", label="Bruma", voiceTag="voz-grave", speed=0.9,
                       instructions="Fala baixo.", exposeInCharacterCreation=True),
        "stCais": ent("StoryStart", name="Chegada", storyStart="Você desce no cais.", location="locCais",
                      startingItems=[{"item": "itCorda", "quantity": 1}], startingQuests=["qLuz"], gameMode="gmDuro"),
        "trLamp": ent("TriggerDefinition", name="Pegar a lamparina",
                      conditions=[{"type": "action", "query": "pega a lamparina"}],
                      effects=[{"type": "item-add", "item": "itLamp", "quantity": 1}]),
        "trFarol": ent("TriggerDefinition", name="Chegar ao farol",
                       conditions=[{"type": "party-location", "location": "locFarol"}],
                       effects=[{"type": "story", "instruction": "A torre range."}]),
        "trVence": ent("TriggerDefinition", name="Fim",
                       conditions=[{"type": "quest-status", "quest": "qLuz", "status": "completed"}],
                       effects=[{"type": "win-game", "instruction": "A costa volta a ter luz."}]),
        "trItem": ent("TriggerDefinition", name="Com a lamparina",
                      conditions=[{"type": "player-item", "item": "itLamp", "operator": "has"}],
                      effects=[{"type": "quest-accept", "value": "qLuz"}]),
        "trParcial": ent("TriggerDefinition", name="Sino",
                         conditions=[{"type": "action", "query": "toca o sino"}],
                         effects=[{"type": "story", "instruction": "O sino ecoa."},
                                  {"type": "music-track-set", "track": "sino"}]),
        "trScript": ent("TriggerDefinition", name="Com script", script="return true",
                        conditions=[{"type": "action", "query": "x"}], effects=[{"type": "story", "instruction": "y"}]),
        "trSemPar": ent("TriggerDefinition", name="Hora do dia",
                        conditions=[{"type": "time-of-day", "value": "night"}],
                        effects=[{"type": "story", "instruction": "Escurece."}]),
        "musica": ent("MusicCue", name="Tema do farol"),
    }
    for order, (key, entity) in enumerate(entities.items()):
        entity["id"] = key
        if any(kind in DEFINITIONS for kind in entity["components"]):
            entity["components"]["Template"] = {}
        entity["components"]["Order"] = {"order": order}
    state = {
        "heroesVersion": 38,
        "compatibilityRevision": 4,
        "entities": entities,
        "storySettings": {"worldBackground": "Névoa constante.", "questGenerationGuidance": "Missões curtas, no mar.",
                          "tone": "calmo"},
        "narratorStyle": "Frases curtas, cheiro de sal.",
        "successLevelSettings": {"firstSuccessfulTierId": "t3", "tiers": [
            {"id": "t1", "name": "Desastre", "minScore": 0, "prompt": "Tudo dá errado."},
            {"id": "t2", "name": "Tropeço", "minScore": 8, "prompt": "Falha com custo."},
            {"id": "t3", "name": "Raspando", "minScore": 12, "prompt": "Consegue por pouco."},
            {"id": "t4", "name": "Limpo", "minScore": 16, "prompt": "Consegue bem."}]},
        "relationshipStages": [{"id": "rs1", "name": "Estranho", "min": -100}, {"id": "rs2", "name": "Conhecido", "min": 0},
                               {"id": "rs3", "name": "Aliado", "min": 50}],
        "skillSettings": {"startXp": 0, "xpPerLevel": 40, "maxLevel": 8},
        "progressionSettings": {"firstLevelXp": 120, "maxLevel": 12, "titles": [{"level": 3, "title": "Grumete"}]},
        "endGame": {"win": "Feche com o farol aceso.", "lose": {"instructions": "Feche com a costa às escuras."}},
        "attributeSettings": {"attributes": [{"id": "vigor", "name": "Vigor", "shortName": "VIG"},
                                             {"id": "astucia", "name": "Astúcia"}]},
        "locationSettings": {"regionSize": 20, "encounterChance": 0.2, "travelSpeed": 4},
        "encounterElements": [{"name": "Neblina", "description": "Fecha em minutos."}, "Gaivotas"],
        "itemSettings": {"currency": "conchas", "tiers": ["comum", "raro"],
                         "startingItems": [{"item": "itLamp", "quantity": 1}]},
        "nameFilterSettings": {"Bruma": {"replacements": ["Névoa", "Cerração"]}, "Elara": {"replacements": ["Dora"]}},
        "aiInstructions": {"generateStory": "Sempre cite o mar.", "generateDialogue": {"custom": "Falas secas."},
                           "generateTrivia": "não lido"},
        "imagePromptConfiguration": {"npc": "retrato a óleo", "location": "aquarela"},
        "randomNames": {"female": ["Alba", "Dora"], "male": ["Nuno"]},
        "characterArchetypes": [{"name": "Faroleiro"}],
        "authorSeeds": ["o mar cobra"],
        "tipSettings": {"tips": ["Leve luz."]},
        "musicSettings": {"volume": 3},
    }
    return {"world": {"shortId": "costa-do-farol", "title": "Costa do Farol", "description": "Um mundo de teste.",
                      "tags": ["teste"], "visibility": "private", "initialGameState": state}}
