"""Natureza do personagem: o que o corpo precisa e como ele morre.

Cada personagem (jogador e NPC) tem uma `nature`. Ela diz quais necessidades
valem ("normal"), quais não existem ("none") e quais trocam de fonte
({"replaced_by": "sangue"}), se morre, não morre ou volta, e quais fraquezas
matam mesmo assim.

Quatro fontes se somam com `combine`: a ficha (palavras-chave), os itens,
os efeitos ativos e os poderes. A IA do perfil pode mandar uma `nature`
pronta; `normalize` descarta o que vier torto. Toda morte passa por
`resolve_death`. Tudo aqui é código puro, sem IA.
"""

from __future__ import annotations

import copy
import re
import unicodedata

NEED_KEYS = ("fome", "sede", "energia", "higiene", "social", "diversao", "bexiga")
DEATHS = ("mortal", "revives", "immortal")  # do mais fraco para o mais forte
DEFAULT: dict = {
    "needs": {key: "normal" for key in NEED_KEYS},
    "death": "mortal",
    "revive": None,
    "weaknesses": [],
    "sources": [],
    "label": "",
}

# Campos que dizem o que o personagem é: a palavra conta como hoje (plural incluso).
_IDENTITY_FIELDS = ("class", "race", "species", "especie", "condition")
# Texto livre: só o singular dito como identidade ("Guarda do porto, vampiro.",
# "é um zumbi"); "caçou vampiros" e "perdeu a fé em Deus" não contam.
_FREE_FIELDS = ("entry", "notes", "personality", "background", "body")
_SHEET_FIELDS = _IDENTITY_FIELDS + _FREE_FIELDS
_MAX_ITEMS = 12
_MAX_TEXT = 80
_MAX_USES = 99

_ALL_NONE = {key: "none" for key in NEED_KEYS}
# Padrões sobre texto sem acento e em minúsculas (veja `_fold`).
_KINDS = (
    ("vampiro", r"\bvampir", {
        "label": "Vampiro", "death": "immortal",
        "needs": {"fome": "none", "sede": {"replaced_by": "sangue"}},
        "weaknesses": ["luz do sol", "estaca no coração", "fogo"]}),
    ("deus", r"\bdeus(?:a|as|es)?\b|\bdivindade|\bdeidade|\bgods?\b|\bgoddess|\bdeit(?:y|ies)\b", {
        "label": "Deus", "death": "immortal", "needs": _ALL_NONE}),
    ("morto-vivo", r"\bmort[oa]s?[- ]viv[oa]s?\b|\bzumbi|\besqueleto|\blich(?:es)?\b|\bundead\b"
                   r"|\bzombie|\bskeleton", {
        "label": "Morto-vivo", "death": "mortal",
        "needs": {key: "none" for key in ("fome", "sede", "energia", "higiene", "bexiga")},
        "weaknesses": ["fogo", "luz sagrada"]}),
    ("fantasma", r"\bfantasma|\bespectr[oa]|\bghost|\bspect(?:er|re)", {
        "label": "Fantasma", "death": "immortal", "needs": _ALL_NONE,
        "weaknesses": ["exorcismo"]}),
    ("androide", r"\bandroid|\brobos?\b|\brobot", {
        "label": "Androide", "death": "mortal",
        "needs": {"fome": "none", "sede": "none", "higiene": "none", "bexiga": "none",
                  "energia": {"replaced_by": "bateria"}}}),
    # Só o adjetivo: "busca a imortalidade" não faz ninguém imortal.
    ("imortal", r"\bimortal(?:is)?\b|\bimmortals?\b", {"label": "Imortal", "death": "immortal"}),
)
_KIND_RES = tuple((key, re.compile(pattern, re.I), base) for key, pattern, base in _KINDS)

# Palavra nas 3 anteriores (na mesma oração) que faz da menção outra coisa:
# "caçador de vampiros", "sacerdote do deus", "graças a Deus", "não é um vampiro".
_NOT_IDENTITY = frozenset((
    "de do da dos das ao aos pelo pela pelos pelas por em contra sem nao nem nunca jamais como meu "
    "minha gracas ex anti cacador cacadora cacadores cacadoras matador matadora matadores sacerdote "
    "sacerdotisa sacerdotes devoto devota devotos fiel fieis servo serva servos reza rezam ora oram "
    "culto templo cacar cacou caca odeia odeio teme temia mata matar matou perdeu fe acredita "
    "of against without not never no like my oh thank hunter hunters slayer slayers "
    "priest priestess worship worships"
).split())
_CLAUSE = re.compile(r"[.,;:!?()\[\]\n]")
_WORD = re.compile(r"[a-z0-9]+")
# Texto livre: o singular de cada tipo (o plural nunca é o personagem).
_SINGULAR = {
    "vampiro": r"\bvampir[oa]\b|\bvampire\b",
    "deus": r"\bdeusa?\b|\bdivindade\b|\bdeidade\b|\bgod\b|\bgoddess\b|\bdeity\b",
    "morto-vivo": r"\bmort[oa][- ]viv[oa]\b|\bzumbi\b|\besqueleto\b|\blich\b|\bundead\b"
                  r"|\bzombie\b|\bskeleton\b",
    "fantasma": r"\bfantasma\b|\bespectr[oa]\b|\bghost\b|\bspect(?:er|re)\b",
    "androide": r"\bandroide?\b|\brobo\b|\brobot\b",
    "imortal": r"\bimortal\b|\bimmortal\b",
}
_SINGULAR_RES = {key: re.compile(pattern) for key, pattern in _SINGULAR.items()}
_NEGATION = frozenset("nao nem nunca jamais sem not never".split())
_ARTICLES = frozenset("um uma o a an the".split())
# Cópula antes da palavra (com artigo opcional): "é um", "era", "virou", "foi transformado em".
_COPULA = frozenset("e eh era sou es foi virou is was am became".split())
_TURN = frozenset("transformado transformada transformou convertido convertida tornou torna "
                  "turned".split())
_INTO = frozenset(("em", "se", "into"))
# "Deus" sozinho no começo da oração é exclamação ("Deus sabe..."); "Deus do mar" é o personagem.
_OF = frozenset("da do das dos de of".split())

_IMMORTAL_ITEM = re.compile(r"\b(?:anel|amuleto) d[aeo] imortalidade|\b(?:ring|amulet) of immortality", re.I)
_REVIVE_ITEM = re.compile(r"\bpocao d[aeo] ressurreicao|\bpena d[aeo] fenix|phoenix|\belixir d[aeo] vida"
                          r"|potion of resurrection", re.I)
_IMMORTAL_EFFECT = re.compile(r"imortal|immortal", re.I)
# Volta só com concessão ativa: "ressuscita uma vez", "voltará à vida"; nunca
# "recém-ressuscitado" nem "foi ressuscitado".
_REVIVE_EFFECT = re.compile(r"\bressuscita(?:ra)?\b|\bressurreicao ativa\b|\bvoltara a vida\b"
                            r"|\bpode ressuscitar\b|\brevives? once\b|\bwill revive\b", re.I)
# Efeito que nega ou tira: "perdeu a imortalidade", "não pode ser ressuscitado".
_LOSS = re.compile(r"\bnao\b|\bsem\b|\bperd(?:eu|e|a|ida|ido|eram)\b|\blost\b|\bno longer\b"
                   r"|\bcannot\b|\bcan't\b|\bnot\b|\bnunca\b|\bjamais\b", re.I)
# Fonte que costuma dar imortalidade (para dizer "não pode morrer: <fonte>").
_IMMORTAL_HINT = re.compile(r"imortal|immortal|vampir|deus|divindade|deidade|\bgods?\b|goddess|deit"
                            r"|fantasma|espectr|ghost|spect", re.I)

_NEED_NAME = {"fome": "comida", "sede": "água", "energia": "sono", "higiene": "higiene",
              "social": "companhia", "diversao": "diversão", "bexiga": "bexiga"}
_NEED_NONE = {"fome": "não come", "sede": "não bebe", "energia": "não dorme"}


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, para comparar."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _clean(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _int(value) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _texts(raw, limit: int = _MAX_ITEMS) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in raw if isinstance(raw, list) else ():
        text = _clean(value, _MAX_TEXT)
        if text and _fold(text) not in seen:
            seen.add(_fold(text))
            out.append(text)
    return out[:limit]


def _rule(raw) -> str | dict:
    if isinstance(raw, str):
        word = raw.strip().casefold()
        return word if word in ("normal", "none") else "normal"
    if isinstance(raw, dict):
        source = _clean(raw.get("replaced_by"), 40)
        if source:
            return {"replaced_by": source}
    return "normal"


def _name(source: str) -> str:
    """"item: Anel" -> "Anel"."""
    return source.split(": ", 1)[-1]


def normalize(raw) -> dict:
    """Natureza válida a partir de qualquer coisa; o lixo vira o padrão."""
    out = copy.deepcopy(DEFAULT)
    if not isinstance(raw, dict):
        return out
    needs = raw.get("needs")
    if isinstance(needs, dict):
        for key in NEED_KEYS:
            out["needs"][key] = _rule(needs.get(key))
    revive = raw.get("revive")
    if isinstance(revive, dict):
        source = _clean(revive.get("source"), _MAX_TEXT)
        uses = min(_int(revive.get("uses")), _MAX_USES)
        if source and uses > 0:
            out["revive"] = {"source": source, "uses": uses}
    if raw.get("death") in DEATHS:
        out["death"] = raw["death"]
    # "revives" sem uso não volta; uso sobrando em mortal volta.
    if out["death"] == "revives" and not out["revive"]:
        out["death"] = "mortal"
    elif out["death"] == "mortal" and out["revive"]:
        out["death"] = "revives"
    out["weaknesses"] = _texts(raw.get("weaknesses"))
    out["sources"] = _texts(raw.get("sources"))
    out["label"] = _clean(raw.get("label"), 40)
    return out


def need_rule(nature: dict, need: str) -> str | dict:
    """"normal", "none" ou {"replaced_by": fonte} para uma necessidade."""
    needs = nature.get("needs") if isinstance(nature, dict) else None
    if not isinstance(needs, dict) or need not in NEED_KEYS:
        return "normal"
    return _rule(needs.get(need))


def _need_rank(rule) -> int:
    return 2 if rule == "none" else 1 if isinstance(rule, dict) else 0


def combine(*natures: dict) -> dict:
    """Soma naturezas: none > substituída > normal; immortal > revives > mortal."""
    out = copy.deepcopy(DEFAULT)
    source, uses = "", 0
    weaknesses: list[str] = []
    sources: list[str] = []
    for raw in natures:
        item = normalize(raw)
        for key in NEED_KEYS:
            if _need_rank(item["needs"][key]) > _need_rank(out["needs"][key]):
                out["needs"][key] = item["needs"][key]
        if DEATHS.index(item["death"]) > DEATHS.index(out["death"]):
            out["death"] = item["death"]
        if item["revive"]:
            source = source or item["revive"]["source"]
            uses += item["revive"]["uses"]
        weaknesses += item["weaknesses"]
        sources += item["sources"]
        out["label"] = out["label"] or item["label"]
    out["revive"] = {"source": source, "uses": uses} if uses else None
    out["weaknesses"] = weaknesses
    out["sources"] = sources
    return normalize(out)


def _words_before(clause: str, start: int) -> list[str]:
    """Palavras antes da menção, sem o "em" de "transformado em" (que não é preposição ali)."""
    words = _WORD.findall(clause[:start])
    return [word for index, word in enumerate(words)
            if not (word in _INTO and index and words[index - 1] in _TURN)]


def _is_identity(text: str, pattern: re.Pattern) -> bool:
    """O padrão aparece como o que o personagem é, não como menção."""
    for clause in _CLAUSE.split(text):
        for match in pattern.finditer(clause):
            before = _words_before(clause, match.start())[-3:]
            if not _NOT_IDENTITY.intersection(before):
                return True
    return False


def _after_copula(words: list[str]) -> bool:
    """As palavras terminam em cópula, com artigo opcional: "é um", "era", "foi transformado em"."""
    rest = list(words)
    if rest and rest[-1] in _ARTICLES:
        rest.pop()
    if len(rest) >= 2 and rest[-1] in _INTO and rest[-2] in _TURN:
        return True
    return bool(rest) and rest[-1] in _COPULA


def _is_free_identity(text: str, pattern: re.Pattern) -> bool:
    """Texto livre: o singular no começo da oração, em aposto, ou depois de cópula ou artigo.

    Nunca depois de negação, preposição ou verbo como "caçar", "odeia", "perdeu".
    """
    for clause in _CLAUSE.split(text):
        for match in pattern.finditer(clause):
            words = _WORD.findall(clause[:match.start()])
            if _NEGATION.intersection(words):
                continue
            if _NOT_IDENTITY.intersection(_words_before(clause, match.start())[-3:]):
                continue
            if not words or (len(words) == 1 and words[0] in _ARTICLES):
                if not words and match.group(0) == "deus":
                    after = _WORD.findall(clause[match.end():])[:1]
                    if not after or after[0] not in _OF:
                        continue
                return True
            if _after_copula(words):
                return True
    return False


def _sheet_texts(sheet) -> list[tuple[str, bool]]:
    """(texto sem acento, é texto livre) dos campos da ficha (aceita o card inteiro)."""
    if not isinstance(sheet, dict):
        return []
    out = []
    for holder in (sheet, sheet.get("sheet")):
        if not isinstance(holder, dict):
            continue
        for key in _SHEET_FIELDS:
            value = holder.get(key)
            if isinstance(value, list):
                value = ", ".join(v for v in value if isinstance(v, str))
            if isinstance(value, str) and value.strip():
                out.append((_fold(value), key in _FREE_FIELDS))
    return out


def _sheet_says(texts: list[tuple[str, bool]], key: str, pattern: re.Pattern) -> bool:
    singular = _SINGULAR_RES[key]
    return any(_is_free_identity(text, singular) if free else _is_identity(text, pattern)
               for text, free in texts)


def _kind(key: str, base: dict, source: str) -> dict:
    return {**copy.deepcopy(base), "sources": [source]}


def _item_rows(items) -> list[tuple[str, int]]:
    """(nome, unidades) de nomes soltos ou de linhas do inventário."""
    rows = []
    for item in items or ():
        if isinstance(item, dict):
            name = _clean(item.get("name"), _MAX_TEXT)
            qty = max(1, _int(item.get("qty") or 1))
        else:
            name, qty = _clean(item, _MAX_TEXT), 1
        if name:
            rows.append((name, qty))
    return rows


def from_keywords(sheet: dict, items: list[str] = (), effects: list[str] = (),
                  powers: list[str] = ()) -> dict:
    """Natureza sem IA: palavras-chave da ficha e dos poderes, itens e efeitos."""
    parts: list[dict] = []
    texts = _sheet_texts(sheet)
    for key, pattern, base in _KIND_RES:
        if _sheet_says(texts, key, pattern):
            parts.append(_kind(key, base, f"ficha: {key}"))
    for power in powers or ():
        name = _clean(power, _MAX_TEXT)
        for key, pattern, base in _KIND_RES if name else ():
            if _is_identity(_fold(name), pattern):
                parts.append(_kind(key, base, f"poder: {name}"))
    for name, qty in _item_rows(items):
        folded = _fold(name)
        if _IMMORTAL_ITEM.search(folded):
            parts.append({"death": "immortal", "sources": [f"item: {name}"]})
        elif _REVIVE_ITEM.search(folded):
            parts.append({"revive": {"source": name, "uses": qty}, "sources": [f"item: {name}"]})
    # Efeito vale só se ativo: a poção da imortalidade bebida, não a guardada.
    for effect in effects or ():
        if isinstance(effect, dict):
            effect = effect.get("summary") or effect.get("text")
        text = _clean(effect, _MAX_TEXT)
        folded = _fold(text)
        if not text or _LOSS.search(folded):
            continue  # "perdeu a imortalidade", "não pode ser ressuscitado"
        if _IMMORTAL_EFFECT.search(folded):
            parts.append({"death": "immortal", "sources": [f"efeito: {text}"]})
        if _REVIVE_EFFECT.search(folded):
            parts.append({"revive": {"source": text, "uses": 1}, "sources": [f"efeito: {text}"]})
    return combine(*parts)


def _immortal_source(nature: dict) -> str:
    """A fonte da imortalidade, com o prefixo ("item: Anel")."""
    sources = nature["sources"]
    for source in sources:
        if _IMMORTAL_HINT.search(_fold(source)):
            return source
    return sources[0] if sources else ""


def _whole(needle: str, hay: str) -> bool:
    return bool(needle) and re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", hay) is not None


def _weakness_hits(weakness: str, cause: str) -> bool:
    """A fraqueza aparece por palavra inteira na causa ("queda: estaca no coração Caçador");
    ou a causa curta é parte da fraqueza ("estaca"). "Fogoso" não é fogo."""
    return _whole(weakness, cause) or _whole(cause, weakness)


def resolve_death(nature: dict, cause: str) -> dict:
    """Uma causa letal decide: fraqueza mata > imortal sobrevive > volta > morre."""
    item = normalize(nature)
    want = _fold(" ".join(cause.split())) if isinstance(cause, str) else ""
    if want:
        for weakness in item["weaknesses"]:
            if _weakness_hits(_fold(weakness), want):
                return {"result": "dies", "reason": f"fraqueza: {weakness}", "used": None}
    if item["death"] == "immortal":
        reason = _name(_immortal_source(item)) or item["label"] or "imortal"
        return {"result": "survives", "reason": reason, "used": None}
    if item["revive"]:
        source = item["revive"]["source"]
        return {"result": "revives", "reason": source, "used": source}
    return {"result": "dies", "reason": "mortal", "used": None}


def after_revive(nature: dict) -> dict:
    """Gasta um uso de volta; sem usos, a fonte sai e a morte volta a valer."""
    item = normalize(nature)
    revive = item["revive"]
    if not revive:
        return item
    revive["uses"] -= 1
    if revive["uses"] <= 0:
        gone = _fold(revive["source"])
        item["revive"] = None
        item["sources"] = [s for s in item["sources"] if _fold(_name(s)) != gone]
        if item["death"] == "revives":
            item["death"] = "mortal"
    return item


def describe(nature: dict) -> str:
    """Frase curta do que foge do comum; "" quando é tudo comum."""
    item = normalize(nature)
    needs = item["needs"]
    if (all(rule == "normal" for rule in needs.values()) and item["death"] == "mortal"
            and not item["revive"] and not item["weaknesses"]):
        return ""
    body: list[str] = []
    if all(rule == "none" for rule in needs.values()):
        body.append("sem necessidades")
    else:
        fed = {need: rule["replaced_by"] for need, rule in needs.items() if isinstance(rule, dict)}
        if not {"fome", "sede"} & set(fed):
            body += [_NEED_NONE[need] for need in _NEED_NONE if needs[need] == "none"]
        elif needs["energia"] == "none":
            body.append(_NEED_NONE["energia"])
        for need, source in fed.items():
            if need in ("fome", "sede"):
                text = f"só {source}"
            elif need == "energia":
                text = f"usa {source}"
            else:
                text = f"{source} no lugar de {_NEED_NAME[need]}"
            if text not in body:
                body.append(text)
    parts = [", ".join(body)] if body else []
    label = item["label"]
    if item["death"] == "immortal":
        source = _immortal_source(item)
        kind = source.split(": ", 1)[0] if ": " in source else ""
        named = kind in ("item", "efeito", "poder") and _name(source).casefold() != label.casefold()
        parts.append(f"imortal ({_name(source)})" if named else "imortal")
    if item["revive"]:
        uses = item["revive"]["uses"]
        parts.append(f"volta com {item['revive']['source']}" + (f" ({uses} vezes)" if uses > 1 else ""))
    weaknesses = item["weaknesses"]
    if weaknesses:
        parts.append(("fraquezas: " if len(weaknesses) > 1 else "fraqueza: ") + ", ".join(weaknesses))
    parts = [part for part in parts if part.casefold() != label.casefold()]
    if label:
        return f"{label}: {'; '.join(parts)}" if parts else label
    text = "; ".join(parts)
    return text[:1].upper() + text[1:]
