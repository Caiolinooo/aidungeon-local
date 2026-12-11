"""Velocidade e volume da voz, por jogador.

Cada pessoa escolhe como ouve a narração e as falas: `voice_speed` (0,5 a 2,0;
1,0 é a fala como o servidor de voz entrega) e `voice_volume` (0 a 1,5).
O servidor de voz não recebe velocidade (`/audio/speech` só aceita texto, voz,
formato e direção), então o valor fica guardado aqui e o tocador do navegador
estica ou encurta o áudio sem mudar o tom.
"""

from __future__ import annotations

from app import db

SPEED_MIN, SPEED_MAX = 0.5, 2.0
VOLUME_MIN, VOLUME_MAX = 0.0, 1.5
DEFAULTS = {"voice_speed": 1.0, "voice_volume": 1.0}


def get(conn, username: str) -> dict:
    row = conn.execute(
        "SELECT voice_speed, voice_volume FROM user_voice_prefs WHERE username=?",
        (username or "",),
    ).fetchone()
    if not row:
        return dict(DEFAULTS)
    return {
        "voice_speed": min(SPEED_MAX, max(SPEED_MIN, float(row["voice_speed"]))),
        "voice_volume": min(VOLUME_MAX, max(VOLUME_MIN, float(row["voice_volume"]))),
    }


def save(conn, username: str, *, voice_speed: float | None = None,
         voice_volume: float | None = None) -> dict:
    """Grava só o que veio. Quem chama já validou as faixas."""
    current = get(conn, username)
    if voice_speed is not None:
        current["voice_speed"] = round(float(voice_speed), 2)
    if voice_volume is not None:
        current["voice_volume"] = round(float(voice_volume), 2)
    conn.execute(
        "INSERT INTO user_voice_prefs(username, voice_speed, voice_volume, updated_at) "
        "VALUES(?,?,?,?) ON CONFLICT(username) DO UPDATE SET "
        "voice_speed=excluded.voice_speed, voice_volume=excluded.voice_volume, "
        "updated_at=excluded.updated_at",
        (username, current["voice_speed"], current["voice_volume"], db.utcnow()),
    )
    return current
