"""Contrato da música gerada: `music_gen.py` contra o `tools/music_server.py`,
com a chamada do modelo trocada por um gerador de mentira."""

from __future__ import annotations

import base64
import io
import json
import wave

import httpx
import numpy as np
import pytest

from app import auth, db, media_jobs, music_gen, soundtrack
from conftest import TEST_AUTH_SECRET
from test_v3 import use_tmp_storage
from tools import music_server

RATE = 32000


class FakeModel:
    """No lugar do MusicGen: um tom do tamanho pedido."""

    model_id = "teste/musicgen"
    device = "cpu"
    loaded = True

    def __init__(self, *, channels: int = 1, make=None) -> None:
        self.calls: list[tuple[str, float]] = []
        self.channels = channels
        self.make = make

    def generate(self, prompt: str, seconds: float):
        self.calls.append((prompt, seconds))
        if self.make is not None:
            return self.make(prompt, seconds)
        t = np.arange(int(seconds * RATE), dtype=np.float32) / RATE
        tone = 0.4 * np.sin(2 * np.pi * 220.0 * t)
        return np.stack([tone] * self.channels), RATE


def _transport(service: music_server.MusicService, seen: list | None = None,
               tamper=None) -> httpx.MockTransport:
    """O jogo fala com o tratador de pedidos do servidor, sem rede."""

    def handler(request: httpx.Request) -> httpx.Response:
        status, headers, body = service.handle(
            request.method, request.url.path, dict(request.headers), request.content)
        if seen is not None:
            seen.append((request.url.path, json.loads(request.content), status, headers))
        if tamper is not None:
            status, headers, body = tamper(status, headers, body)
        return httpx.Response(status, headers=headers, content=body)

    return httpx.MockTransport(handler)


def _admin() -> dict:
    with db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES(?,?,?,?)", ("chefe", "x", "admin", "now"))
    return {"Authorization": f"Bearer {auth.make_token('chefe', TEST_AUTH_SECRET, ttl_h=1)}"}


def _campaign(client, tmp_path) -> str:
    use_tmp_storage(tmp_path)
    scenario = client.post("/api/scenarios", json={"title": "Costa", "opening_text": "A maré sobe."}).json()
    made = client.post("/api/adventures", json={"scenario_id": scenario["id"]}).json()
    adventure_id = made.get("id") or made["adventure"]["id"]
    saved = client.put("/api/settings/music", json={"endpoint": "http://127.0.0.1:8013/music"}, headers=_admin())
    assert saved.status_code == 200, saved.text
    return f"/api/adventures/{adventure_id}/soundtrack"


def _ask(client, path: str, name: str, seconds: int = 20) -> None:
    queued = client.post(path + "/generate", json={"prompt": "alaúde  lento", "name": name, "seconds": seconds})
    assert queued.status_code == 202, queued.text


def _wav_info(content: bytes) -> tuple[int, int, float]:
    with wave.open(io.BytesIO(content), "rb") as audio:
        return audio.getnchannels(), audio.getframerate(), audio.getnframes() / audio.getframerate()


# ------------------------------------------------ o jogo contra o servidor
def test_the_game_gets_a_playable_track_from_the_music_server(client, tmp_path):
    path = _campaign(client, tmp_path)
    model = FakeModel()
    seen: list = []
    service = music_server.MusicService(model, max_seconds=30)
    _ask(client, path, "Tomada curta", seconds=20)
    _ask(client, path, "Tomada longa", seconds=120)
    assert media_jobs.process_pending(_transport(service, seen)) == 2

    # O servidor recebeu exatamente o corpo do contrato, no caminho configurado.
    assert [(row[0], row[1], row[2]) for row in seen] == [
        ("/music", {"prompt": "alaúde lento", "duration": 20}, 200),
        ("/music", {"prompt": "alaúde lento", "duration": 120}, 200),
    ]
    # O modelo gera o que foi pedido até o teto dele (30 s por tomada).
    assert model.calls == [("alaúde lento", 20.0), ("alaúde lento", 30.0)]
    assert seen[1][3]["X-Music-Seconds"] == "30.00" and seen[1][3]["X-Music-Requested-Seconds"] == "120"

    library = client.get(path).json()
    takes = {row["name"]: row for row in library["tracks"]}
    assert set(takes) == {"Tomada curta", "Tomada longa"}
    assert all(row["source"] == "generated" and row["mime"] == "audio/wav" for row in takes.values())
    assert takes["Tomada curta"]["duration"] == 20.0 and takes["Tomada longa"]["duration"] == 30.0
    assert all(job["status"] == "done" for job in library["jobs"])
    heard = client.get(takes["Tomada curta"]["url"])
    assert heard.status_code == 200 and _wav_info(heard.content) == (1, RATE, 20.0)


def test_json_answer_and_stereo_model_also_meet_the_contract(client, tmp_path):
    path = _campaign(client, tmp_path)
    service = music_server.MusicService(FakeModel(channels=2), max_seconds=30)
    # Resposta em JSON base64, a outra forma que o contrato aceita.
    status, headers, body = service.handle(
        "POST", "/music", {"Accept": "application/json"}, json.dumps({"prompt": "tambores", "duration": 5}).encode())
    assert status == 200 and headers["Content-Type"] == "application/json"
    payload = json.loads(body)
    assert _wav_info(base64.b64decode(payload["audio"])) == (2, RATE, 5.0) and payload["seconds"] == 5.0

    def as_json(status, headers, body):
        answer = {"audio": base64.b64encode(body).decode("ascii")}
        return status, {"Content-Type": "application/json"}, json.dumps(answer).encode()

    _ask(client, path, "Em JSON", seconds=6)
    assert media_jobs.process_pending(_transport(service, tamper=as_json)) == 1
    track = client.get(path).json()["tracks"][0]
    assert track["name"] == "Em JSON" and track["duration"] == 6.0
    assert _wav_info(client.get(track["url"]).content)[0] == 2


def test_oversized_or_non_audio_answers_are_refused_and_nothing_is_saved(client, tmp_path, monkeypatch):
    path = _campaign(client, tmp_path)
    service = music_server.MusicService(FakeModel(), max_seconds=30)
    monkeypatch.setattr(soundtrack, "MAX_BYTES", 400_000)   # 20 s de áudio passam disto

    def not_audio(status, headers, body):
        return status, headers, b"<html>pagina de erro do proxy</html>" * 20

    def wrong_type(status, headers, body):
        return status, {"Content-Type": "text/html"}, body

    def bad_base64(status, headers, body):
        return status, {"Content-Type": "application/json"}, json.dumps({"audio": "isto não é base64"}).encode()

    def huge_json(status, headers, body):
        answer = {"audio": base64.b64encode(body).decode("ascii")}
        return status, {"Content-Type": "application/json"}, json.dumps(answer).encode()

    def lying_length(status, headers, body):
        return status, {**headers, "Content-Length": str(len(body))}, body

    cases = [
        ("Grande demais", 20, None, "maior que 40 MB"),
        ("Grande com tamanho declarado", 20, lying_length, "maior que 40 MB"),
        ("Grande em JSON", 20, huge_json, "maior que 40 MB"),
        ("Não é áudio", 5, not_audio, "não é áudio"),
        ("Tipo errado", 5, wrong_type, "text/html"),
        ("Base64 ruim", 5, bad_base64, "não devolveu áudio"),
    ]
    for name, seconds, tamper, _expected in cases:
        _ask(client, path, name, seconds=seconds)
        assert media_jobs.process_pending(_transport(service, tamper=tamper)) == 1
    library = client.get(path).json()
    assert library["tracks"] == []
    jobs = {job["name"]: job for job in library["jobs"]}
    for name, _seconds, _tamper, expected in cases:
        assert jobs[name]["status"] == "error" and expected in jobs[name]["error"], (name, jobs[name])
    # Nenhum arquivo ficou no disco.
    assert not [item for item in (tmp_path / "imgs").rglob("*") if item.is_file()]
    # O mesmo servidor, com um pedido que cabe, grava a faixa.
    _ask(client, path, "Cabe", seconds=5)
    assert media_jobs.process_pending(_transport(service)) == 1
    assert [row["name"] for row in client.get(path).json()["tracks"]] == ["Cabe"]


def test_server_errors_reach_the_author_with_the_reason(client, tmp_path):
    path = _campaign(client, tmp_path)

    def missing(prompt, seconds):
        raise music_server.ServerError(503, "packages_missing",
                                       "Faltam pacotes para gerar música (torch). Instale: pip install torch transformers")

    def broken(prompt, seconds):
        raise RuntimeError("CUDA out of memory")

    def nonsense(prompt, seconds):
        return np.full((1, RATE), np.nan, dtype=np.float32), RATE

    for name, make, expected in (
            ("Sem pacotes", missing, "503: Faltam pacotes para gerar música (torch)"),
            ("Sem memória", broken, "500: A geração falhou: RuntimeError: CUDA out of memory"),
            ("Ruído inválido", nonsense, "500: O modelo devolveu amostras inválidas")):
        _ask(client, path, name, seconds=5)
        service = music_server.MusicService(FakeModel(make=make))
        assert media_jobs.process_pending(_transport(service)) == 1
        job = next(job for job in client.get(path).json()["jobs"] if job["name"] == name)
        assert job["status"] == "error" and expected in job["error"], job
    assert client.get(path).json()["tracks"] == []


# ------------------------------------------------------- o servidor sozinho
def _post(service, body, path: str = "/music", headers: dict | None = None):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    status, out_headers, out = service.handle("POST", path, headers or {}, raw)
    return status, out_headers, out


def test_server_validates_the_request_and_clamps_the_duration():
    model = FakeModel()
    service = music_server.MusicService(model, max_seconds=10)
    status, headers, body = _post(service, {"prompt": "  flauta   doce ", "duration": 4})
    assert status == 200 and headers["Content-Type"] == "audio/wav"
    assert _wav_info(body) == (1, RATE, 4.0) and model.calls[-1] == ("flauta doce", 4.0)
    # Sem duração: uma tomada do tamanho máximo. Pedido longo: o teto.
    assert _wav_info(_post(service, {"prompt": "flauta"})[2])[2] == 10.0
    assert _wav_info(_post(service, {"prompt": "flauta", "duration": 300})[2])[2] == 10.0
    assert _wav_info(_post(service, {"prompt": "flauta", "duration": 0.2})[2])[2] == 1.0
    # As pontas saem suavizadas: a faixa toca em repetição sem estalo.
    with wave.open(io.BytesIO(body), "rb") as audio:
        frames = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
    assert frames[0] == 0 and frames[-1] == 0 and np.abs(frames).max() > 10000

    for bad, code in ((b"nao e json", "invalid_json"), (b"[1, 2]", "invalid_json"),
                      ({"duration": 5}, "invalid_prompt"), ({"prompt": "  "}, "invalid_prompt"),
                      ({"prompt": 7}, "invalid_prompt"), ({"prompt": "x", "duration": "dez"}, "invalid_duration"),
                      ({"prompt": "x", "duration": -3}, "invalid_duration"),
                      ({"prompt": "x", "duration": True}, "invalid_duration")):
        status, headers, body = _post(service, bad)
        assert status == 400 and json.loads(body)["error"]["code"] == code, bad
    assert _post(service, b"x" * (music_server.MAX_REQUEST_BYTES + 1))[0] == 413
    assert _post(service, {"prompt": "x"}, path="/outra")[0] == 404
    assert service.handle("GET", "/music")[0] == 405
    assert service.handle("POST", "/health")[0] == 405
    health = json.loads(service.handle("GET", "/health")[2])
    assert health == {"status": "ok", "model": "teste/musicgen", "device": "cpu", "loaded": True,
                      "max_seconds": 10.0}
    calls = len(model.calls)
    _post(service, {"prompt": "x", "duration": "dez"})
    assert len(model.calls) == calls   # pedido inválido não chega ao modelo


def test_server_refuses_what_the_model_returns_when_it_is_not_audio():
    def answer(value, rate=RATE):
        return music_server.MusicService(FakeModel(make=lambda prompt, seconds: (value, rate)))

    cases = [
        (answer(np.zeros((1, 0), dtype=np.float32)), "invalid_audio"),
        (answer(np.zeros((3, RATE), dtype=np.float32)), "invalid_audio"),
        (answer("isto não é áudio"), "invalid_audio"),
        (answer(np.zeros((1, RATE), dtype=np.float32), rate=12), "invalid_audio"),
        (answer(np.full((1, RATE), np.inf, dtype=np.float32)), "invalid_audio"),
    ]
    for service, code in cases:
        status, _headers, body = _post(service, {"prompt": "x", "duration": 2})
        assert status == 500 and json.loads(body)["error"]["code"] == code
    # Uma tomada que passaria de 40 MB não sai do servidor.
    big = music_server.MusicService(FakeModel())
    old = music_server.MAX_AUDIO_BYTES
    music_server.MAX_AUDIO_BYTES = 100_000
    try:
        status, _headers, body = _post(big, {"prompt": "x", "duration": 5})
    finally:
        music_server.MAX_AUDIO_BYTES = old
    assert status == 500 and json.loads(body)["error"]["code"] == "audio_too_large"
    # Amostras fora de [-1, 1] são cortadas, não estouram.
    loud = music_server.MusicService(FakeModel(make=lambda p, s: (np.full((1, RATE), 3.0, dtype=np.float32), RATE)))
    wav = _post(loud, {"prompt": "x", "duration": 1})[2]
    with wave.open(io.BytesIO(wav), "rb") as audio:
        frames = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
    assert frames.max() == 32767 and frames.min() >= 0


def test_missing_packages_and_bad_flags_are_explained(monkeypatch, capsys):
    import builtins
    real_import = builtins.__import__

    def no_torch(name, *args, **kwargs):
        if name in ("torch", "transformers"):
            raise ImportError(f"No module named '{name}'", name=name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_torch)
    backend = music_server.MusicGenBackend("facebook/musicgen-small", "cpu")
    service = music_server.MusicService(backend)
    status, _headers, body = _post(service, {"prompt": "flauta", "duration": 5})
    error = json.loads(body)["error"]
    assert status == 503 and error["code"] == "packages_missing"
    assert "pip install torch transformers" in error["message"] and "torch" in error["message"]
    assert json.loads(service.handle("GET", "/health")[2])["loaded"] is False
    monkeypatch.undo()

    # Importar o servidor e ver a ajuda não exige os pacotes do modelo.
    with pytest.raises(SystemExit) as stop:
        music_server.main(["--help"])
    assert stop.value.code == 0
    usage = capsys.readouterr().out
    assert "--model" in usage and "--device" in usage and "--max-seconds" in usage
    assert music_server.main(["--max-seconds", "90"]) == 2
    assert "não gera mais que isso" in capsys.readouterr().err
    assert music_server.main(["--port", "0"]) == 2
    args = music_server.build_parser().parse_args(["--model", "pasta/local", "--device", "cuda:0", "--offline"])
    assert (args.model, args.device, args.offline, args.port) == ("pasta/local", "cuda:0", True, 8013)


def test_real_http_round_trip_on_a_loopback_socket():
    """O tratador de rede entrega o mesmo que o serviço (cabeçalhos e corpo)."""
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    service = music_server.MusicService(FakeModel(), max_seconds=5)
    server = ThreadingHTTPServer(("127.0.0.1", 0), music_server.make_handler(service))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        request = urllib.request.Request(base + "/music", method="POST",
                                         data=json.dumps({"prompt": "flauta", "duration": 2}).encode(),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert response.status == 200 and response.headers["Content-Type"] == "audio/wav"
            assert _wav_info(response.read()) == (1, RATE, 2.0)
        with urllib.request.urlopen(base + "/health", timeout=10) as response:
            assert json.loads(response.read())["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
