"""Finite merchants. Prices, stock and balances belong to the adventure."""
from copy import deepcopy

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.sim import gear, world
from app.sim.quests import QuestError
from app.sim.state import fold


class Stock(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    qty: int = Field(ge=0, le=999)
    price: int = Field(ge=1, le=99999)


class Merchant(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    faction: str = Field(default="", max_length=60)
    gold: int = Field(ge=0, le=1000000)
    stock: list[Stock] = Field(min_length=1, max_length=100)

    @field_validator("stock")
    @classmethod
    def unique_items(cls, rows):
        if len({fold(row.name) for row in rows}) != len(rows):
            raise ValueError("item duplicado no estoque")
        return rows


def normalize(row):
    try:
        return Merchant.model_validate(row).model_dump()
    except ValidationError as exc:
        raise QuestError("invalid_shop", "Confira nome, caixa, estoque e preços da loja.") from exc


def merchants(sim):
    saved = sim.setdefault("shop_state", {})
    for spec in world.section(sim, "shops") or []:
        name = fold(spec["name"])
        if name not in saved:
            saved[name] = deepcopy(normalize(spec))
    return saved


def minimum(sim, shop, row):
    factions = sim.get("factions") or {}
    faction = factions.get(shop["faction"]) or next(
        (f for f in factions.values() if fold(f["name"]) == fold(shop["faction"])), {})
    rep = faction.get("rep", 0)
    discount = min(35, max(0, 10 + rep // 4))
    return max(1, (row["price"] * (100 - discount) + 99) // 100)


def trade(sim, actor, pack, intent, out):
    shops = merchants(sim)
    target = fold(intent.get("target") or "")
    shop = shops.get(target)
    if not target and len(shops) == 1:
        shop = next(iter(shops.values()))
    if not shop:
        out.refusal = "Escolha um comerciante deste mundo."
        return
    name = fold(intent.get("item") or "")
    row = next((r for r in shop["stock"] if fold(r["name"]) == name), None)
    if not row:
        out.refusal = "Esse comerciante não negocia esse item."
        return
    inventory = actor["inventory"]
    held = next((r for r in inventory if fold(r["name"]) == name), None)
    resources = actor["resources"]
    buying = intent["kind"] == "buy"
    price = row["price"] if buying else max(1, row["price"] // 2)
    if buying:
        price = min(price, intent.get("gold") or price)
        if price < minimum(sim, shop, row):
            out.refusal = f"Contraproposta de {shop['name']}: {minimum(sim, shop, row)} de ouro."
        elif row["qty"] < 1 or resources["gold"] < price or (held and held["qty"] >= 999):
            out.refusal = "Estoque, saldo ou espaço insuficiente para a compra."
    elif not held or shop["gold"] < price or row["qty"] >= 999:
        out.refusal = "Item indisponível, estoque cheio ou caixa insuficiente para a venda."
    if out.refusal:
        return
    delta = 1 if buying else -1
    resources["gold"] -= delta * price
    shop["gold"] += delta * price
    row["qty"] -= delta
    if held:
        held["qty"] += delta
        if not held["qty"]:
            inventory.remove(held)
    else:
        inventory.append({"name": row["name"], "qty": 1})
    gear.refresh(sim, actor, pack)
    verb = "Compra" if buying else "Venda"
    out.steps.append({"label": intent["kind"], "text": f"{verb}: {row['name']} por {price} de ouro ({shop['name']})."})
