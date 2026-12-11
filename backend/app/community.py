"""Comunidade no servidor do próprio operador: avisos, avaliações, números
do autor, quem segue quem e o perfil público de cada conta.

Nada aqui fala com serviço de fora. Os avisos são linhas em `notifications`,
lidas pelo sino da interface; não há e-mail nem push.
"""

from __future__ import annotations

import json
import logging

from app import access, db, publications
from app.errors import GameError

log = logging.getLogger("app.community")

NOTIFICATION_KINDS = ("new_version", "feedback_reply", "remix", "follow", "scene_share")
_COMMENT_MAX = 2000
_REPLY_MAX = 2000
_KEEP_PER_USER = 200


# ------------------------------------------------------------------ avisos
def notify(conn, user: str, kind: str, payload: dict | None = None) -> None:
    """Grava um aviso para `user`. Chamado dentro da transação do fato."""
    user = str(user or "").strip()
    if not user or kind not in NOTIFICATION_KINDS:
        return
    conn.execute(
        "INSERT INTO notifications(user, kind, payload_json, created_at) VALUES(?,?,?,?)",
        (user, kind, json.dumps(payload or {}, ensure_ascii=False), db.utcnow()),
    )
    # A lista é curta de propósito: o que passou de 200 sai, do mais antigo.
    conn.execute(
        "DELETE FROM notifications WHERE user=? AND id NOT IN ("
        "SELECT id FROM notifications WHERE user=? ORDER BY id DESC LIMIT ?)",
        (user, user, _KEEP_PER_USER),
    )


def list_notifications(conn, user: str, *, limit: int = 50) -> dict:
    rows = conn.execute(
        "SELECT id, kind, payload_json, created_at, read_at FROM notifications "
        "WHERE user=? ORDER BY id DESC LIMIT ?",
        (user, max(1, min(int(limit or 50), 200))),
    ).fetchall()
    unread = conn.execute(
        "SELECT COUNT(*) FROM notifications WHERE user=? AND read_at IS NULL", (user,),
    ).fetchone()[0]
    return {
        "unread": int(unread),
        "items": [{
            "id": int(row["id"]),
            "kind": row["kind"],
            "payload": db._loads(row["payload_json"], {}),
            "created_at": row["created_at"],
            "read_at": row["read_at"],
        } for row in rows],
    }


def mark_read(conn, user: str, ids: list[int] | None = None) -> int:
    """Marca como lidos os avisos de `user` (todos, ou só os `ids`)."""
    now = db.utcnow()
    if ids is None:
        cur = conn.execute(
            "UPDATE notifications SET read_at=? WHERE user=? AND read_at IS NULL", (now, user))
        return cur.rowcount
    wanted = [int(item) for item in ids][:200]
    if not wanted:
        return 0
    marks = ",".join("?" for _ in wanted)
    cur = conn.execute(
        f"UPDATE notifications SET read_at=? WHERE user=? AND read_at IS NULL AND id IN ({marks})",
        (now, user, *wanted),
    )
    return cur.rowcount


# -------------------------------------------------------------- avaliações
def _feedback_dict(row, viewer: str, manager: bool) -> dict:
    mine = row["username"] == viewer
    return {
        "id": row["id"],
        "publication_id": row["publication_id"],
        "username": row["username"],
        "rating": int(row["rating"]),
        "comment": row["comment"] or "",
        "version": row["version"],
        # O turno aponta para a aventura de quem comentou: só ele recebe o id.
        "adventure_id": row["adventure_id"] if mine else None,
        "turn_seq": row["turn_seq"],
        "reply": row["reply"] or "",
        "reply_by": row["reply_by"] or "",
        "replied_at": row["replied_at"],
        "created_at": row["created_at"],
        "can_delete": mine or manager,
    }


def _played(conn, publication_id: str, user: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, publication_version FROM adventures WHERE publication_id=? AND owner=? "
        "ORDER BY updated_at DESC",
        (publication_id, user),
    ).fetchall()
    return [{"id": row["id"], "version": row["publication_version"]} for row in rows]


def add_feedback(conn, publication_id: str, *, actor: str, rating: int, comment: str = "",
                 version: int | None = None, adventure_id: str | None = None,
                 turn_seq: int | None = None) -> dict:
    """Só avalia quem jogou: uma aventura sua criada da publicação, ou uma
    partida registrada (o save pode já ter sido apagado)."""
    pub = publications.require_visible(conn, publication_id, actor)
    played = _played(conn, publication_id, actor)
    if not played and not has_played(conn, publication_id, actor):
        raise GameError(403, "not_played", "jogue este mundo antes de avaliar")
    comment = str(comment or "").strip()
    if len(comment) > _COMMENT_MAX:
        raise GameError.bad_request("invalid_comment", f"O comentário pode ter no máximo {_COMMENT_MAX} caracteres.")
    if adventure_id:
        mine = next((item for item in played if item["id"] == adventure_id), None)
        if mine is None:
            raise GameError.bad_request(
                "invalid_adventure", "a aventura precisa ser sua e ter saído desta publicação")
        if version is None:
            version = mine["version"]
        if turn_seq is not None and conn.execute(
                "SELECT 1 FROM actions WHERE adventure_id=? AND seq=?",
                (adventure_id, int(turn_seq))).fetchone() is None:
            raise GameError.bad_request("invalid_turn", "esse turno não existe na aventura")
    elif turn_seq is not None:
        raise GameError.bad_request("invalid_turn", "turn_seq precisa de adventure_id")
    if version is not None and conn.execute(
            "SELECT 1 FROM publication_versions WHERE publication_id=? AND version=?",
            (publication_id, int(version))).fetchone() is None:
        raise GameError.bad_request("invalid_version", "essa versão não existe")
    fid = db.new_id()
    conn.execute(
        "INSERT INTO publication_feedback(id, publication_id, username, rating, comment, "
        "version, adventure_id, turn_seq, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (fid, publication_id, actor, int(rating), comment, version, adventure_id or None,
         turn_seq, db.utcnow()),
    )
    row = conn.execute("SELECT * FROM publication_feedback WHERE id=?", (fid,)).fetchone()
    return _feedback_dict(row, actor, access.can_manage(actor, pub["owner"] or ""))


def list_feedback(conn, publication_id: str, *, viewer: str) -> dict:
    pub = publications.require_visible(conn, publication_id, viewer)
    manager = access.can_manage(viewer, pub["owner"] or "")
    rows = conn.execute(
        "SELECT * FROM publication_feedback WHERE publication_id=? ORDER BY rowid DESC LIMIT 300",
        (publication_id,),
    ).fetchall()
    played = _played(conn, publication_id, viewer)
    return {
        "items": [_feedback_dict(row, viewer, manager) for row in rows],
        "summary": rating_summary(conn, publication_id),
        "can_rate": bool(played) or has_played(conn, publication_id, viewer),
        "can_reply": manager,
        "my_adventures": played,
    }


def rating_summary(conn, publication_id: str) -> dict:
    """Média geral e por versão. Cada jogador conta uma vez: a nota mais
    recente dele (no geral) e a mais recente dele em cada versão."""
    rows = conn.execute(
        "SELECT username, rating, version FROM publication_feedback "
        "WHERE publication_id=? ORDER BY rowid ASC",
        (publication_id,),
    ).fetchall()
    overall: dict[str, int] = {}
    per_version: dict[int, dict[str, int]] = {}
    for row in rows:
        overall[row["username"]] = int(row["rating"])
        if row["version"] is not None:
            per_version.setdefault(int(row["version"]), {})[row["username"]] = int(row["rating"])

    def avg(values) -> float | None:
        values = list(values)
        return round(sum(values) / len(values), 2) if values else None

    return {
        "average": avg(overall.values()),
        "count": len(overall),
        "versions": [
            {"version": version, "average": avg(votes.values()), "count": len(votes)}
            for version, votes in sorted(per_version.items(), reverse=True)
        ],
    }


def _feedback_row(conn, publication_id: str, feedback_id: str, viewer: str):
    pub = publications.require_visible(conn, publication_id, viewer)
    row = conn.execute(
        "SELECT * FROM publication_feedback WHERE id=? AND publication_id=?",
        (feedback_id, publication_id),
    ).fetchone()
    if row is None:
        raise GameError.not_found("Avaliação não encontrada.")
    return pub, row


def reply_feedback(conn, publication_id: str, feedback_id: str, *, actor: str, text: str) -> dict:
    pub, row = _feedback_row(conn, publication_id, feedback_id, actor)
    if not access.can_manage(actor, pub["owner"] or ""):
        raise GameError(403, "forbidden", "só o autor responde às avaliações")
    text = str(text or "").strip()
    if len(text) > _REPLY_MAX:
        raise GameError.bad_request("invalid_reply", f"A resposta pode ter no máximo {_REPLY_MAX} caracteres.")
    conn.execute(
        "UPDATE publication_feedback SET reply=?, reply_by=?, replied_at=? WHERE id=?",
        (text, actor if text else "", db.utcnow() if text else None, feedback_id),
    )
    if text and row["username"] != actor:
        notify(conn, row["username"], "feedback_reply", {
            "publication_id": publication_id, "title": pub["title"] or "",
            "feedback_id": feedback_id, "by": actor,
        })
    row = conn.execute("SELECT * FROM publication_feedback WHERE id=?", (feedback_id,)).fetchone()
    return _feedback_dict(row, actor, True)


def delete_feedback(conn, publication_id: str, feedback_id: str, *, actor: str) -> None:
    """Quem comentou apaga o seu; o autor e o admin tiram qualquer um."""
    pub, row = _feedback_row(conn, publication_id, feedback_id, actor)
    if row["username"] != actor and not access.can_manage(actor, pub["owner"] or ""):
        raise GameError(403, "forbidden", "você só apaga a sua avaliação")
    conn.execute("DELETE FROM publication_feedback WHERE id=?", (feedback_id,))
    log.info("community: %s removed feedback %s of %s", actor, feedback_id, publication_id)


# ---------------------------------------------------------------- partidas
# Uma linha de `publication_plays` por partida, gravada quando ela começa
# (migration 061). O catálogo conta dali, então apagar o save, mandá-lo para a
# lixeira ou esvaziá-la não derruba o número. Enquanto a aventura existe, os
# turnos e o final vêm dela; quando sai de vez, ficam os últimos valores.
_PLAYTEST = "playtest"
_TURNS_SQL = "(SELECT COUNT(*) FROM actions x WHERE x.adventure_id=a.id AND x.type!='start')"


def record_play(conn, adventure: dict | None) -> bool:
    """Registra o começo de uma partida. Partida de teste nunca conta; cópia
    e restauração de um save não são uma partida nova (quem chama é só a
    criação a partir do catálogo)."""
    adventure = adventure or {}
    publication_id = adventure.get("publication_id") or ""
    if not publication_id or (adventure.get("source") or "") == _PLAYTEST:
        return False
    cur = conn.execute(
        "INSERT OR IGNORE INTO publication_plays(publication_id, adventure_id, username, "
        "version, started_at) VALUES(?,?,?,?,?)",
        (publication_id, adventure["id"], adventure.get("owner") or "",
         adventure.get("publication_version"), db.utcnow()),
    )
    return cur.rowcount > 0


def freeze_play(conn, adventure_id: str) -> None:
    """Antes de a aventura sair de vez (`db.delete_adventure`): guarda na
    partida os turnos, a versão e se ela chegou a um final."""
    from app.sim import ending

    row = conn.execute(
        f"SELECT a.publication_version AS version, a.sim_state, {_TURNS_SQL} AS turns "
        "FROM adventures a JOIN publication_plays p ON p.adventure_id=a.id WHERE a.id=?",
        (adventure_id,),
    ).fetchone()
    if row is None:
        return
    conn.execute(
        "UPDATE publication_plays SET version=?, turns=?, completed=? WHERE adventure_id=?",
        (row["version"], int(row["turns"] or 0),
         int(ending.ended(db._loads(row["sim_state"], {})) is not None), adventure_id),
    )


def has_played(conn, publication_id: str, user: str) -> bool:
    return bool(user) and conn.execute(
        "SELECT 1 FROM publication_plays WHERE publication_id=? AND username=? LIMIT 1",
        (publication_id, user)).fetchone() is not None


def _play_rows(conn, publication_id: str) -> list[dict]:
    """Cada partida com os números de agora (aventura viva) ou os guardados."""
    from app.sim import ending

    out = []
    for row in conn.execute(
            "SELECT p.username, p.version AS kept_version, p.turns AS kept_turns, "
            "p.completed AS kept_completed, a.id AS live, a.publication_version AS version, "
            f"a.sim_state, {_TURNS_SQL} AS turns "
            "FROM publication_plays p LEFT JOIN adventures a ON a.id=p.adventure_id "
            "WHERE p.publication_id=? ORDER BY p.id", (publication_id,)):
        if row["live"]:
            out.append({"owner": row["username"], "version": row["version"],
                        "turns": int(row["turns"] or 0),
                        "ended": ending.ended(db._loads(row["sim_state"], {})) is not None})
        else:
            out.append({"owner": row["username"], "version": row["kept_version"],
                        "turns": int(row["kept_turns"] or 0),
                        "ended": bool(row["kept_completed"])})
    return out


# ----------------------------------------------------------------- números
def analytics(conn, publication_id: str, *, actor: str) -> dict:
    """Números do autor: partidas, turnos, finais e nota por versão."""
    pub = publications.require_visible(conn, publication_id, actor)
    if not access.can_manage(actor, pub["owner"] or ""):
        raise GameError(403, "forbidden", "só o autor vê os números da publicação")
    rows = _play_rows(conn, publication_id)
    ratings = {item["version"]: item for item in rating_summary(conn, publication_id)["versions"]}
    by_version: dict[int, dict] = {}
    players: set[str] = set()
    total_turns = 0
    total_ended = 0
    for row in rows:
        version = int(row["version"] or 0)
        bucket = by_version.setdefault(version, {"plays": 0, "turns": 0, "completed": 0})
        ended = row["ended"]
        bucket["plays"] += 1
        bucket["turns"] += int(row["turns"] or 0)
        bucket["completed"] += int(ended)
        total_turns += int(row["turns"] or 0)
        total_ended += int(ended)
        if row["owner"]:
            players.add(row["owner"])
    versions = []
    for version in sorted(set(by_version) | set(ratings), reverse=True):
        bucket = by_version.get(version, {"plays": 0, "turns": 0, "completed": 0})
        rated = ratings.get(version, {})
        versions.append({
            "version": version, **bucket,
            "completion": _ratio(bucket["completed"], bucket["plays"]),
            "rating_avg": rated.get("average"), "rating_count": rated.get("count", 0),
        })
    summary = rating_summary(conn, publication_id)
    plays = len(rows)
    return {
        "publication_id": publication_id,
        "plays": plays,
        "players": len(players),
        "turns": total_turns,
        "turns_per_play": round(total_turns / plays, 1) if plays else 0.0,
        "completed": total_ended,
        "completion": _ratio(total_ended, plays),
        "likes": int(conn.execute(
            "SELECT COUNT(*) FROM publication_likes WHERE publication_id=?",
            (publication_id,)).fetchone()[0]),
        "bookmarks": int(conn.execute(
            "SELECT COUNT(*) FROM publication_bookmarks WHERE publication_id=?",
            (publication_id,)).fetchone()[0]),
        "remixes": int(conn.execute(
            "SELECT COUNT(*) FROM scenarios WHERE parent_publication_id=?",
            (publication_id,)).fetchone()[0]),
        "rating_avg": summary["average"],
        "rating_count": summary["count"],
        "versions": versions,
    }


def _ratio(part: int, whole: int) -> float:
    return round(part / whole, 3) if whole else 0.0


# --------------------------------------------------------- seguir e perfil
def _account(conn, name: str) -> str:
    """Nome exato da conta, ou 404. O admin legado existe mesmo sem linha."""
    from app import users

    name = str(name or "").strip()
    row = conn.execute(
        "SELECT username FROM users WHERE username=? COLLATE NOCASE", (name,)).fetchone()
    if row:
        return row["username"]
    if name == users.ADMIN_USERNAME:
        return name
    raise GameError.not_found("Usuário não encontrado.")


def follow(conn, *, follower: str, author: str, on: bool) -> dict:
    author = _account(conn, author)
    if author == follower:
        raise GameError.bad_request("invalid_follow", "você não segue a si mesmo")
    if on:
        cur = conn.execute(
            "INSERT OR IGNORE INTO follows(follower, author, created_at) VALUES(?,?,?)",
            (follower, author, db.utcnow()),
        )
        if cur.rowcount:
            notify(conn, author, "follow", {"by": follower})
    else:
        conn.execute("DELETE FROM follows WHERE follower=? AND author=?", (follower, author))
    return {"author": author, "following": bool(on), "followers": _followers(conn, author)}


def _followers(conn, author: str) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM follows WHERE author=?", (author,)).fetchone()[0])


def profile(conn, name: str, *, viewer: str) -> dict:
    """Perfil público: só o que o catálogo já mostra a `viewer`."""
    username = _account(conn, name)
    items = publications.list_publications(conn, viewer=viewer, author=username, limit=200)
    if viewer != username:
        items = [item for item in items
                 if item["status"] == "published" and item["visibility"] == "public"]
    created = conn.execute(
        "SELECT created_at FROM users WHERE username=?", (username,)).fetchone()
    return {
        "username": username,
        "is_me": viewer == username,
        "member_since": created["created_at"] if created else None,
        "followers": _followers(conn, username),
        "following_count": int(conn.execute(
            "SELECT COUNT(*) FROM follows WHERE follower=?", (username,)).fetchone()[0]),
        "following": conn.execute(
            "SELECT 1 FROM follows WHERE follower=? AND author=?",
            (viewer, username)).fetchone() is not None,
        "pinned": [item for item in items if item["pinned"]],
        "publications": items,
        "likes_received": sum(item["like_count"] for item in items),
        "plays_received": sum(item["play_count"] for item in items),
    }


def following_list(conn, follower: str) -> list[str]:
    return [row["author"] for row in conn.execute(
        "SELECT author FROM follows WHERE follower=? ORDER BY author COLLATE NOCASE", (follower,))]


# ------------------------------------------------- preferências do usuário
_THEMES = ("obsidian", "parchment", "oled")
_READER = {
    "fontFamily": ("serif", "sans", "mono"),
    "lineHeight": ("normal", "relaxed", "loose"),
    "columnWidth": ("compact", "standard", "wide", "full"),
}
_PREFS_MAX_BYTES = 4000


def clean_prefs(raw: dict | None) -> dict:
    """Só tema e preferências de leitura conhecidas; o resto é descartado.

    Chaves novas de leitura (outra frente pode criar) passam se forem valor
    simples e curto: o servidor guarda, quem valida o sentido é a tela."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    if raw.get("theme") in _THEMES:
        out["theme"] = raw["theme"]
    reader = raw.get("reader") if isinstance(raw.get("reader"), dict) else {}
    kept: dict = {}
    for key, value in list(reader.items())[:24]:
        if not isinstance(key, str) or not 0 < len(key) <= 40:
            continue
        if key in _READER:
            if value in _READER[key]:
                kept[key] = value
        elif key == "fontSize":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 10 <= value <= 32:
                kept[key] = value
        elif isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 80):
            kept[key] = value
    if kept:
        out["reader"] = kept
    if len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > _PREFS_MAX_BYTES:
        raise GameError.bad_request("invalid_prefs", "As preferências passaram do limite de tamanho.")
    return out


def get_prefs(conn, user: str) -> dict:
    row = conn.execute(
        "SELECT prefs_json, updated_at FROM user_prefs WHERE username=?", (user,)).fetchone()
    if not row:
        return {"prefs": {}, "updated_at": None}
    return {"prefs": clean_prefs(db._loads(row["prefs_json"], {})), "updated_at": row["updated_at"]}


def put_prefs(conn, user: str, raw: dict | None) -> dict:
    """Junta com o que já estava: um aparelho que só manda o tema não apaga
    as preferências de leitura gravadas por outro."""
    current = get_prefs(conn, user)["prefs"]
    incoming = clean_prefs(raw)
    merged = {**current, **{key: value for key, value in incoming.items() if key != "reader"}}
    if "reader" in incoming:
        merged["reader"] = {**current.get("reader", {}), **incoming["reader"]}
    merged = clean_prefs(merged)
    now = db.utcnow()
    conn.execute(
        "INSERT INTO user_prefs(username, prefs_json, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(username) DO UPDATE SET prefs_json=excluded.prefs_json, "
        "updated_at=excluded.updated_at",
        (user, json.dumps(merged, ensure_ascii=False), now),
    )
    return {"prefs": merged, "updated_at": now}
