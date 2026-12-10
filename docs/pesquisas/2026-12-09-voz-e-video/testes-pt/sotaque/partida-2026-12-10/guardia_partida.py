"""Guardiã da Ponte durante a partida, no staging (porta 2123).

Cadastra as duas referências pelo jogo, põe a voz no card da Fada dos
Espelhos (aventura sintética de staging), pede o plano de fala como o
FeedItem faz e toca cada trecho por /tts/stream. Depois faz o A/B com o
mesmo texto nas duas referências. Uma requisição por vez; para se a produção
tiver voz ou turno em andamento. No fim devolve o card e apaga os clones.

Uso (de ~/aidungeon-staging/backend, venv do jogo):
  PYTHONPATH=. python guardia_partida.py DIR_COM_WAVS DIR_SAIDA
"""
import hashlib, json, os, re, sys, time
os.environ.setdefault("AIDUNGEON_ENV_PATH", "/home/caio/aidungeon/.env")
import httpx
from app import auth

SRC, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
ADV = "41c17c7bf1ed43a08754d2a31bd75e61"
FADA = "cc01a9c17ab649a091d7d9afd8351616"
cfg = auth.auth_config()
c = httpx.Client(base_url="http://127.0.0.1:2123/api", timeout=300,
                 headers={"Authorization": "Bearer " + auth.make_token(cfg["user"], cfg["secret"], 1)})

REFS = {
    "en": dict(file="ponte-referencia-en.wav", name="Guardiã · ref EN (Velvet)",
               sha="ea4149dd716ce4b93dc24909767b959dd48f8985bfd5831993cc4ddf80a9ea47",
               text="The river is quiet tonight. Keep your lantern low and wait here beside the old stone bridge."),
    "br": dict(file="guardia-referencia-br.wav", name="Guardiã · ref PT-BR",
               sha="2b7880608396dd80f4180fa2206ea38a1a392de6aec575533e91c16bf727f498",
               text="João, feche a porta. A poção azul está sobre a mesa. Não acenda a lanterna. "
                    "Se a névoa voltar, corra até a ponte de São Miguel."),
}
AB_TEXT = [
    "Boa noite, tia. Hoje é dia de festa: tem cuscuz, tapioca e muita gente cantando.",
    "Ô, menino, cê não viu a ponte? Tá logo ali, depois do coqueiro, pertinho da feira.",
]
TURN = ("A névoa sobe do riacho e o espelho quebrado brilha.\n"
        "— Boa noite, tia. Hoje é dia de festa: tem cuscuz, tapioca e muita gente cantando "
        "— diz a Fada dos Espelhos, sorrindo.")
LOG = "/var/log/nginx/access.log"
log = {"refs": {}, "plan": None, "turn_segments": [], "ab": [], "busy_checks": []}


def busy() -> bool:
    """Voz ou turno de alguém nos últimos 3 min (nginx da produção)."""
    since = time.time() - 180
    hits = []
    with open(LOG, "rb") as fh:
        fh.seek(max(0, os.path.getsize(LOG) - 400_000))
        for raw in fh.read().decode("utf-8", "replace").splitlines():
            m = re.search(r"\[(\d+/\w+/\d+:\d+:\d+:\d+ [-+]\d+)\]", raw)
            if not m or not re.search(r"/api/(tts|stt|adventures/[^ ]+/(turn|actions|continue|retry))", raw):
                continue
            if time.mktime(time.strptime(m.group(1)[:-6], "%d/%b/%Y:%H:%M:%S")) >= since:
                hits.append(raw[:160])
    log["busy_checks"].append({"at": time.strftime("%H:%M:%S"), "hits": len(hits)})
    return bool(hits)


def wait_quiet():
    for _ in range(20):
        if not busy():
            return
        print("produção usando voz/turno; espero 30 s"); time.sleep(30)
    sys.exit("produção ocupada; parei")


def stream(text, voice, name):
    wait_quiet()
    t0 = time.time(); first = None; data = bytearray()
    with c.stream("POST", "/tts/stream", json={"text": text, "voice": voice, "adventure_id": ADV}) as r:
        r.raise_for_status()
        emotion = r.headers.get("x-voice-emotion")
        for chunk in r.iter_bytes():
            data.extend(chunk)
            if first is None and len(data) > 44 + 4800:  # cabeçalho WAV + 100 ms de PCM
                first = time.time() - t0
    total = time.time() - t0
    path = os.path.join(OUT, name + ".raw.wav")
    open(path, "wb").write(data)
    return {"file": name + ".wav", "voice": voice, "text": text, "emotion": emotion,
            "first_100ms_pcm_s": round(first or total, 3), "total_s": round(total, 3), "bytes": len(data)}


ids = {}
try:
    for key, ref in REFS.items():
        blob = open(os.path.join(SRC, ref["file"]), "rb").read()
        assert hashlib.sha256(blob).hexdigest() == ref["sha"], ref["file"]
        wait_quiet()
        t0 = time.time()
        r = c.post("/voices/clone", files={"file": (ref["file"], blob, "audio/wav")},
                   data={"name": ref["name"], "ref_text": ref["text"]})
        r.raise_for_status()
        body = r.json(); ids[key] = body["id"]
        log["refs"][key] = {**{k: ref[k] for k in ("file", "name", "sha", "text")},
                            "voice_id": body["id"], "seconds": body["seconds"],
                            "clone_s": round(time.time() - t0, 2)}
        print("clone", key, body["id"], body["seconds"])

    listed = c.get("/voices").json()
    log["listed_for_player"] = [v["id"] for v in listed["cloned"] if v["id"] in ids.values()]

    # Durante a partida: voz no card do NPC → plano → trechos.
    r = c.patch(f"/adventures/{ADV}/cards/{FADA}", json={"voice": ids["br"]}); r.raise_for_status()
    plan = c.post("/tts/plan", json={"text": TURN, "adventure_id": ADV}).json()["segments"]
    log["plan"] = plan
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    # Só o trecho da Fada: o narrador do staging é clone de pessoa real.
    for i, seg in enumerate(plan, 1):
        if seg["voice"]:
            log["turn_segments"].append(stream(seg["text"], seg["voice"], f"partida-fada-{i:02d}"))
            print(log["turn_segments"][-1])

    # A/B: mesmo texto brasileiro nas duas referências.
    for n, text in enumerate(AB_TEXT, 1):
        for key in ("en", "br"):
            item = stream(text, ids[key], f"ab-{n}-{key}")
            item["reference"] = key
            log["ab"].append(item); print(item)
finally:
    try:
        c.patch(f"/adventures/{ADV}/cards/{FADA}", json={"voice": ""})
    except Exception as exc:
        print("falhou ao devolver o card:", exc)
    for vid in ids.values():
        print("apagar", vid, c.delete(f"/voices/{vid}").status_code)
    json.dump(log, open(os.path.join(OUT, "log.json"), "w"), ensure_ascii=False, indent=1)
