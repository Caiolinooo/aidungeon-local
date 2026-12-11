#!/usr/bin/env python3
"""Avisa quem está jogando que o servidor vai reiniciar ("Voltamos em ~N min").

    tools/maintenance_notice.py --base http://127.0.0.1:2122 \\
        --env-file /home/caio/aidungeon/.env --minutes 5 [--message "..."]
    tools/maintenance_notice.py --base ... --env-file ... --clear

Fala só com o próprio servidor (POST/DELETE /api/admin/maintenance), com um
token mintado de AUTH_USER/AUTH_SECRET do --env-file, a conta admin do
ambiente. O deploy.sh chama isto quando DEPLOY_MAINTENANCE_MINUTES está
definido; falha aqui nunca reprova o deploy.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_turn import mint_token, read_dotenv  # noqa: E402


def build_request(base: str, token: str, *, minutes: int | None, message: str = "",
                  clear: bool = False) -> urllib.request.Request:
    url = f"{base.rstrip('/')}/api/admin/maintenance"
    headers = {"Authorization": f"Bearer {token}"}
    if clear:
        return urllib.request.Request(url, method="DELETE", headers=headers)
    body = {"minutes": int(minutes or 0)}
    if message.strip():
        body["message"] = message.strip()
    return urllib.request.Request(
        url, method="POST", data=json.dumps(body).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--minutes", type=int, default=5)
    parser.add_argument("--message", default="")
    parser.add_argument("--clear", action="store_true")
    args = parser.parse_args()
    dotenv = read_dotenv(args.env_file)
    user, secret = dotenv.get("AUTH_USER", ""), dotenv.get("AUTH_SECRET", "")
    if not user or not secret:
        print(f"AUTH_USER/AUTH_SECRET ausentes em {args.env_file}", file=sys.stderr)
        return 2
    request = build_request(args.base, mint_token(user, secret, ttl_s=120),
                            minutes=args.minutes, message=args.message, clear=args.clear)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            print(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError) as exc:
        print(f"aviso de manutenção não enviado: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
