#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
music_server.py -- Servidor local de música gerada para o jogo.

Como rodar (o jogo NÃO instala nada disto; faça num ambiente Python à parte):

    python -m venv ~/models/music/venv
    ~/models/music/venv/bin/pip install torch transformers
    ~/models/music/venv/bin/python tools/music_server.py \
        --model facebook/musicgen-small --device cpu --host 127.0.0.1 --port 8013

Depois, no jogo (admin): Configurações → música gerada → endereço
`http://127.0.0.1:8013/music` (PUT /api/settings/music {"endpoint": "..."}).

Na primeira geração o modelo é carregado (e baixado do Hugging Face se ainda
não estiver no cache; `--offline` proíbe o download). Em CPU funciona, devagar:
conte alguns minutos por tomada de 30 s com o musicgen-small. `--device auto`
usa a GPU quando o PyTorch enxerga uma; `--device cuda` exige a GPU.

Contrato (o mesmo de backend/app/music_gen.py):

    POST /music   JSON {"prompt": "...", "duration": <segundos>}
      200 audio/wav (PCM 16 bits)                       -- resposta padrão
      200 application/json {"audio": "<base64 do WAV>"} -- com Accept: application/json
      400 pedido inválido · 413 corpo grande demais
      500 a geração falhou · 503 faltam pacotes ou o modelo não carregou
    GET  /health  JSON {"status", "model", "device", "loaded", "max_seconds"}

Erros saem como JSON {"error": {"code", "message"}}.

O MusicGen gera no máximo 30 s por tomada (limite do próprio modelo). Um
pedido mais longo recebe uma tomada de `--max-seconds`; o tocador do jogo
repete a faixa, e por isso a tomada sai com as pontas suavizadas. O cabeçalho
`X-Music-Seconds` diz quanto áudio veio.

Uma geração por vez: pedidos simultâneos esperam na fila do servidor.

Máquina com a GPU e a memória disputadas (o caso da VM do jogo): use
`--isolate`. O servidor fica só com a biblioteca padrão e cada tomada roda num
processo à parte, que carrega o modelo, gera e sai: nada de VRAM nem de RAM
fica preso entre uma música e outra. Custa o tempo de carregar o modelo a cada
tomada. `--half` carrega o modelo em meia precisão na GPU (metade da VRAM).
Quando a GPU está sem memória o pedido falha com 503 `out_of_memory`.
`--retries N` espera 20 s e tenta de novo, até N vezes (outra geração costuma
soltar a GPU nesse tempo); `--cpu-fallback` gera na CPU em vez de falhar.
Na VM do jogo:

    python tools/music_server.py --model facebook/musicgen-small --device cuda \
        --half --isolate --retries 3 --offline --host 127.0.0.1 --port 8013

Medido na L4 da VM com o musicgen-small: em meia precisão na GPU, 1,8 GB de
VRAM durante a tomada (devolvidos ao terminar) e 37 s para 10 s de música; na
CPU, 2 min 30 s para os mesmos 10 s, com quase todos os núcleos ocupados (por
isso a VM não usa `--cpu-fallback`: atrasaria o narrador).

Este arquivo importa só a biblioteca padrão; torch, transformers e numpy são
carregados na primeira geração, com erro claro se faltarem.
Exit codes: 0 = encerrado · 2 = erro de uso.
"""

from __future__ import annotations

import argparse
import base64
import gc
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

DEFAULT_MODEL = "facebook/musicgen-small"
DEFAULT_PORT = 8013
# Limite do MusicGen: embeddings posicionais de 30 s (1503 tokens a 50 Hz).
MODEL_LIMIT_SECONDS = 30
MIN_SECONDS = 1
MAX_PROMPT_CHARS = 600
MAX_REQUEST_BYTES = 64 * 1024
# O jogo recusa faixa acima de 40 MB (soundtrack.MAX_BYTES): nada maior sai daqui.
MAX_AUDIO_BYTES = 40 * 1024 * 1024
# Uma tomada isolada que passa disto é encerrada (o jogo desiste do pedido em 600 s).
WORKER_TIMEOUT_SECONDS = 570
RETRY_WAIT_SECONDS = 20.0
FADE_SECONDS = 0.03
PATHS = ("/music", "/generate", "/")


class ServerError(Exception):
    """Erro com status HTTP e código curto; vira o JSON de erro."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ------------------------------------------------------------------ modelo
class MusicGenBackend:
    """MusicGen pelo `transformers`, carregado na primeira geração."""

    def __init__(self, model_id: str = DEFAULT_MODEL, device: str = "auto", *,
                 guidance: float = 3.0, offline: bool = False, half: bool = False) -> None:
        self.model_id = model_id
        self.device = device
        self.guidance = guidance
        self.offline = offline
        self.half = half
        self.resolved_device = ""
        self._model = None
        self._processor = None
        self._torch = None
        self._load_lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _pick_device(self, torch) -> str:
        wanted = (self.device or "auto").lower()
        if wanted == "auto":
            return "cuda" if torch.cuda.is_available() else "cpu"
        if wanted.startswith("cuda") and not torch.cuda.is_available():
            raise ServerError(503, "device_unavailable",
                              "--device cuda foi pedido, mas o PyTorch não enxerga nenhuma GPU. "
                              "Use --device cpu ou instale o PyTorch com CUDA.")
        return wanted

    def load(self) -> None:
        with self._load_lock:
            if self._model is not None:
                return
            try:
                import torch
                from transformers import AutoProcessor, MusicgenForConditionalGeneration
            except ImportError as exc:
                raise ServerError(
                    503, "packages_missing",
                    f"Faltam pacotes para gerar música ({exc.name or exc}). "
                    "Instale no ambiente deste servidor: pip install torch transformers") from exc
            device = self._pick_device(torch)
            started = time.monotonic()
            try:
                processor = AutoProcessor.from_pretrained(self.model_id, local_files_only=self.offline)
                model = MusicgenForConditionalGeneration.from_pretrained(
                    self.model_id, local_files_only=self.offline)
                if self.half and device.startswith("cuda"):
                    model = model.half()
                model.to(device)
                model.eval()
            except ServerError:
                raise
            except Exception as exc:  # modelo ausente, sem rede, sem memória
                hint = (" O modelo não está no cache e --offline proíbe baixar." if self.offline else "")
                raise ServerError(503, "model_unavailable",
                                  f"Não carreguei o modelo {self.model_id} em {device}: "
                                  f"{type(exc).__name__}: {str(exc)[:200]}.{hint}") from exc
            self._torch, self._processor, self._model = torch, processor, model
            self.resolved_device = device
            print(f"[music] {self.model_id} carregado em {device} "
                  f"em {time.monotonic() - started:.1f} s", flush=True)

    def release(self) -> None:
        """Solta o modelo e a memória da GPU (para tentar de novo em outro dispositivo)."""
        torch, self._model, self._processor = self._torch, None, None
        gc.collect()
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()

    def generate(self, prompt: str, seconds: float) -> tuple[Any, int]:
        """Devolve (amostras float em [-1, 1] no formato [canais, amostras], taxa)."""
        self.load()
        torch, model, processor = self._torch, self._model, self._processor
        encoder = model.config.audio_encoder
        frame_rate = float(getattr(encoder, "frame_rate", 50) or 50)
        sample_rate = int(encoder.sampling_rate)
        tokens = max(1, int(math.ceil(seconds * frame_rate)))
        inputs = processor(text=[prompt], padding=True, return_tensors="pt").to(self.resolved_device)
        with torch.no_grad():
            audio = model.generate(**inputs, do_sample=True, guidance_scale=self.guidance,
                                   max_new_tokens=tokens)
        # [lote, canais, amostras] -> [canais, amostras]
        return audio[0].detach().to("cpu").float().numpy(), sample_rate


class IsolatedBackend:
    """Cada tomada num processo à parte, que sai ao terminar e devolve a GPU e a RAM.

    O processo é este mesmo arquivo com `--take`: lê {"prompt", "seconds"} da
    entrada, escreve uma linha JSON ({"rate", "channels", "frames"} ou
    {"error": {...}}) e, em seguida, as amostras em float32.
    """

    resolved_device = ""
    loaded = False  # nada fica carregado entre uma tomada e outra

    def __init__(self, model_id: str = DEFAULT_MODEL, device: str = "auto", *, guidance: float = 3.0,
                 offline: bool = False, half: bool = False, cpu_fallback: bool = False,
                 retries: int = 0, retry_wait: float = RETRY_WAIT_SECONDS,
                 timeout: float = WORKER_TIMEOUT_SECONDS, command: list[str] | None = None) -> None:
        self.model_id, self.device, self.timeout = model_id, device, timeout
        self.retries, self.retry_wait = max(0, int(retries)), retry_wait
        self.command = command or [sys.executable, os.path.abspath(__file__), "--take", "--model", model_id,
                                   "--device", device, "--guidance", str(guidance),
                                   *(["--offline"] if offline else []), *(["--half"] if half else []),
                                   *(["--cpu-fallback"] if cpu_fallback else [])]

    def generate(self, prompt: str, seconds: float) -> tuple[Any, int]:
        """Sem memória é passageiro (outra geração ocupando a GPU): espera e tenta de novo."""
        deadline = time.monotonic() + self.timeout
        for attempt in range(self.retries + 1):
            try:
                return self._take(prompt, seconds, max(1.0, deadline - time.monotonic()))
            except ServerError as exc:
                left = deadline - time.monotonic() - self.retry_wait
                if exc.code != "out_of_memory" or attempt == self.retries or left <= 0:
                    raise
                print(f"[music] sem memória; nova tentativa em {self.retry_wait:g} s "
                      f"({attempt + 1} de {self.retries})", flush=True)
                time.sleep(self.retry_wait)
        raise AssertionError("inalcançável")

    def _take(self, prompt: str, seconds: float, timeout: float) -> tuple[Any, int]:
        ask = json.dumps({"prompt": prompt, "seconds": seconds}).encode("utf-8")
        try:
            done = subprocess.run(self.command, input=ask, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ServerError(500, "generation_timeout",
                              f"A tomada passou de {self.timeout:g} s e foi encerrada.") from None
        except OSError as exc:
            raise ServerError(503, "worker_unavailable", f"Não iniciei o processo da tomada: {exc}") from exc
        head, _, data = done.stdout.partition(b"\n")
        try:
            info = json.loads(head.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            info = None
        if not isinstance(info, dict):
            tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
            raise ServerError(500, "generation_failed",
                              f"O processo da tomada saiu com código {done.returncode}: {tail[0][:200]}")
        error = info.get("error")
        if isinstance(error, dict):
            raise ServerError(int(error.get("status") or 500), str(error.get("code") or "generation_failed"),
                              str(error.get("message") or "A geração falhou."))
        try:
            import numpy as np
        except ImportError as exc:
            raise ServerError(503, "packages_missing",
                              "Falta o numpy no ambiente deste servidor: pip install numpy") from exc
        rate, channels, frames = info.get("rate"), info.get("channels"), info.get("frames")
        if not all(isinstance(value, int) and value > 0 for value in (rate, channels, frames)) \
                or len(data) != channels * frames * 4:
            raise ServerError(500, "invalid_audio", "O processo da tomada não devolveu as amostras que anunciou.")
        self.resolved_device = str(info.get("device") or "")
        return np.frombuffer(data, dtype="<f4").reshape(channels, frames), rate


def out_of_memory(exc: BaseException) -> bool:
    text = f"{type(exc).__name__} {getattr(exc, 'message', '')} {exc}".lower()
    return "outofmemory" in text or "out of memory" in text


def run_take(backends: list[Any], stdin: Any, stdout: Any) -> int:
    """O lado de dentro de `--take`: uma tomada, do pedido na entrada às amostras na saída.

    `backends` vem na ordem de preferência; o seguinte só é tentado quando o
    anterior ficou sem memória (GPU cheia -> CPU).
    """
    def answer(head: dict, data: bytes = b"") -> int:
        stdout.write(json.dumps(head, ensure_ascii=False).encode("utf-8") + b"\n" + data)
        stdout.flush()
        return 1 if "error" in head else 0

    try:
        ask = json.loads(stdin.read().decode("utf-8"))
        prompt, seconds = str(ask["prompt"]), float(ask["seconds"])
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        return answer({"error": {"status": 400, "code": "invalid_request",
                                 "message": "O processo da tomada recebeu um pedido que não entendeu."}})
    for index, backend in enumerate(backends):
        try:
            import numpy as np
            samples, rate = backend.generate(prompt, seconds)
            data = np.asarray(samples, dtype="<f4")
            data = data[np.newaxis, :] if data.ndim == 1 else data
            return answer({"rate": int(rate), "channels": int(data.shape[0]), "frames": int(data.shape[1]),
                           "device": getattr(backend, "resolved_device", "")}, data.tobytes())
        except Exception as exc:  # sem memória na GPU, modelo quebrado
            if out_of_memory(exc):
                if index + 1 < len(backends):
                    print(f"[music] sem memória em {getattr(backend, 'resolved_device', '') or 'GPU'}; "
                          "tentando o próximo dispositivo", file=sys.stderr, flush=True)
                    getattr(backend, "release", lambda: None)()
                    continue
                return answer({"error": {"status": 503, "code": "out_of_memory",
                                         "message": "Faltou memória para gerar a música agora (o narrador e as "
                                                    "imagens usam a mesma máquina). Tente de novo em instantes."}})
            if isinstance(exc, ServerError):
                return answer({"error": {"status": exc.status, "code": exc.code, "message": exc.message}})
            return answer({"error": {"status": 500, "code": "generation_failed",
                                     "message": f"A geração falhou: {type(exc).__name__}: {str(exc)[:200]}"}})
    return answer({"error": {"status": 500, "code": "generation_failed", "message": "Nenhum dispositivo para gerar."}})


# -------------------------------------------------------------------- áudio
def clean_request(raw: bytes) -> tuple[str, float]:
    """Valida o corpo do POST. Devolve (prompt, duração pedida em segundos)."""
    try:
        body = json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        raise ServerError(400, "invalid_json", "O corpo precisa ser JSON: {\"prompt\", \"duration\"}.") from None
    if not isinstance(body, dict):
        raise ServerError(400, "invalid_json", "O corpo precisa ser um objeto JSON: {\"prompt\", \"duration\"}.")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ServerError(400, "invalid_prompt", "prompt: descreva a música em texto.")
    prompt = " ".join(prompt.split())[:MAX_PROMPT_CHARS]
    duration = body.get("duration", MODEL_LIMIT_SECONDS)
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) \
            or duration <= 0:
        raise ServerError(400, "invalid_duration", "duration: número de segundos maior que zero.")
    return prompt, float(duration)


def clamp_seconds(requested: float, max_seconds: float) -> float:
    return max(float(MIN_SECONDS), min(float(max_seconds), float(requested)))


def encode_wav(samples: Any, sample_rate: int, *, seconds: float | None = None) -> bytes:
    """WAV PCM de 16 bits a partir de amostras float [canais, amostras] (ou só [amostras]).

    Corta em `seconds`, suaviza as pontas (a faixa toca em repetição) e recusa
    o que não é áudio: vazio, não numérico, taxa absurda, canais demais.
    """
    try:
        import numpy as np
    except ImportError as exc:
        raise ServerError(503, "packages_missing",
                          "Falta o numpy no ambiente deste servidor: pip install numpy") from exc
    try:
        data = np.asarray(samples, dtype=np.float32)
    except (TypeError, ValueError):
        raise ServerError(500, "invalid_audio", "O modelo não devolveu amostras de áudio.") from None
    if data.ndim == 1:
        data = data[np.newaxis, :]
    if data.ndim != 2 or data.shape[0] not in (1, 2) or data.shape[1] == 0:
        raise ServerError(500, "invalid_audio", "O modelo não devolveu áudio mono ou estéreo.")
    if not isinstance(sample_rate, int) or not 8000 <= sample_rate <= 96000:
        raise ServerError(500, "invalid_audio", f"Taxa de amostragem fora do esperado: {sample_rate!r}.")
    if not np.isfinite(data).all():
        raise ServerError(500, "invalid_audio", "O modelo devolveu amostras inválidas (NaN ou infinito).")
    if seconds is not None:
        data = data[:, : max(1, int(round(seconds * sample_rate)))]
    channels, frames = data.shape
    if 44 + channels * frames * 2 > MAX_AUDIO_BYTES:
        raise ServerError(500, "audio_too_large",
                          "A tomada passou de 40 MB, o limite de uma faixa no jogo. Peça menos segundos.")
    data = np.clip(data, -1.0, 1.0).copy()
    fade = min(int(FADE_SECONDS * sample_rate), frames // 2)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        data[:, :fade] *= ramp
        data[:, -fade:] *= ramp[::-1]
    pcm = (data.T * 32767.0).astype("<i2")  # intercalado: [amostras, canais]
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(pcm.tobytes())
    return out.getvalue()


# ------------------------------------------------------------------ pedidos
Response = tuple[int, dict[str, str], bytes]


def _json(status: int, payload: dict, extra: dict[str, str] | None = None) -> Response:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, {"Content-Type": "application/json", **(extra or {})}, body


def _error(exc: ServerError) -> Response:
    return _json(exc.status, {"error": {"code": exc.code, "message": exc.message}})


class MusicService:
    """O servidor sem a rede: recebe método, caminho, cabeçalhos e corpo, e
    devolve (status, cabeçalhos, corpo). O teste de contrato fala com isto."""

    def __init__(self, backend: Any, *, max_seconds: float = MODEL_LIMIT_SECONDS,
                 log: Callable[[str], None] | None = None) -> None:
        self.backend = backend
        self.max_seconds = max(float(MIN_SECONDS), float(max_seconds))
        self._busy = threading.Lock()
        self._log = log or (lambda text: None)

    def health(self) -> dict:
        return {
            "status": "ok",
            "model": getattr(self.backend, "model_id", ""),
            "device": getattr(self.backend, "resolved_device", "") or getattr(self.backend, "device", ""),
            "loaded": bool(getattr(self.backend, "loaded", False)),
            "max_seconds": self.max_seconds,
        }

    def handle(self, method: str, path: str, headers: dict[str, str] | None = None,
               body: bytes = b"") -> Response:
        route = (path or "/").split("?", 1)[0].rstrip("/") or "/"
        accept = ""
        for name, value in (headers or {}).items():
            if name.lower() == "accept":
                accept = str(value).lower()
        try:
            if route == "/health":
                if method != "GET":
                    raise ServerError(405, "method_not_allowed", "Use GET em /health.")
                return _json(200, self.health())
            if route not in PATHS:
                raise ServerError(404, "not_found", "Use POST /music ou GET /health.")
            if method != "POST":
                raise ServerError(405, "method_not_allowed", "Use POST com JSON {\"prompt\", \"duration\"}.")
            if len(body) > MAX_REQUEST_BYTES:
                raise ServerError(413, "request_too_large", "O pedido passou de 64 KiB.")
            prompt, requested = clean_request(body)
            seconds = clamp_seconds(requested, self.max_seconds)
            wav = self._generate(prompt, seconds)
            meta = {"X-Music-Seconds": f"{_wav_seconds(wav):.2f}",
                    "X-Music-Requested-Seconds": f"{requested:g}",
                    "X-Music-Model": str(getattr(self.backend, "model_id", ""))[:120]}
            if "application/json" in accept and "audio/" not in accept:
                return _json(200, {"audio": base64.b64encode(wav).decode("ascii"),
                                   "format": "wav", "seconds": float(meta["X-Music-Seconds"])}, meta)
            return 200, {"Content-Type": "audio/wav", **meta}, wav
        except ServerError as exc:
            self._log(f"{method} {route} -> {exc.status} {exc.code}: {exc.message}")
            return _error(exc)

    def _generate(self, prompt: str, seconds: float) -> bytes:
        started = time.monotonic()
        with self._busy:  # o modelo gera uma tomada por vez
            try:
                samples, sample_rate = self.backend.generate(prompt, seconds)
            except ServerError:
                raise
            except Exception as exc:
                raise ServerError(500, "generation_failed",
                                  f"A geração falhou: {type(exc).__name__}: {str(exc)[:200]}") from exc
        wav = encode_wav(samples, sample_rate, seconds=seconds)
        self._log(f"POST /music -> 200, {_wav_seconds(wav):.1f} s de áudio em "
                  f"{time.monotonic() - started:.1f} s")
        return wav


def _wav_seconds(wav: bytes) -> float:
    with wave.open(io.BytesIO(wav), "rb") as audio:
        return audio.getnframes() / float(audio.getframerate() or 1)


# --------------------------------------------------------------------- rede
def make_handler(service: MusicService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "aidl-music/1"

        def _answer(self, method: str) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > MAX_REQUEST_BYTES:
                status, headers, body = _error(ServerError(413, "request_too_large",
                                                           "O pedido passou de 64 KiB."))
            else:
                raw = self.rfile.read(length) if length > 0 else b""
                status, headers, body = service.handle(method, self.path, dict(self.headers.items()), raw)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 (nome da biblioteca padrão)
            self._answer("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._answer("POST")

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # o serviço já registra o que importa

    return Handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Servidor local de música gerada (MusicGen) no contrato do jogo.")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help=f"id do modelo no Hugging Face ou pasta local (padrão: {DEFAULT_MODEL})")
    parser.add_argument("--device", default="auto",
                        help="auto, cpu, cuda, cuda:0, mps (padrão: auto; cpu sempre funciona)")
    parser.add_argument("--host", default="127.0.0.1", help="endereço de escuta (padrão: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"porta (padrão: {DEFAULT_PORT})")
    parser.add_argument("--max-seconds", type=float, default=MODEL_LIMIT_SECONDS,
                        help=f"duração máxima de uma tomada (padrão e teto do MusicGen: {MODEL_LIMIT_SECONDS})")
    parser.add_argument("--guidance", type=float, default=3.0,
                        help="peso do texto na geração (padrão: 3.0)")
    parser.add_argument("--offline", action="store_true",
                        help="não baixa nada: o modelo precisa estar no cache local")
    parser.add_argument("--preload", action="store_true",
                        help="carrega o modelo ao subir, em vez de na primeira geração")
    parser.add_argument("--half", action="store_true",
                        help="meia precisão na GPU: metade da VRAM (sem efeito em CPU)")
    parser.add_argument("--isolate", action="store_true",
                        help="cada tomada num processo à parte, que devolve a GPU e a RAM ao terminar")
    parser.add_argument("--cpu-fallback", action="store_true",
                        help="com --isolate: se a GPU estiver sem memória, gera na CPU (mais lento)")
    parser.add_argument("--retries", type=int, default=0,
                        help="com --isolate: quantas vezes tentar de novo, a cada 20 s, quando faltar memória")
    parser.add_argument("--take", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 1 <= args.port <= 65535:
        print("--port precisa estar entre 1 e 65535", file=sys.stderr)
        return 2
    if not MIN_SECONDS <= args.max_seconds <= MODEL_LIMIT_SECONDS:
        print(f"--max-seconds precisa estar entre {MIN_SECONDS} e {MODEL_LIMIT_SECONDS} "
              "(o MusicGen não gera mais que isso por tomada)", file=sys.stderr)
        return 2
    if args.take:
        # A saída padrão leva só a resposta; o que as bibliotecas imprimirem vai para o erro padrão.
        out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
        sys.stdout.flush()
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        options = {"guidance": args.guidance, "offline": args.offline}
        backends = [MusicGenBackend(args.model, args.device, half=args.half, **options)]
        if args.cpu_fallback and args.device.lower() != "cpu":
            backends.append(MusicGenBackend(args.model, "cpu", **options))
        return run_take(backends, sys.stdin.buffer, out)
    if args.isolate and args.preload:
        print("--isolate e --preload não combinam: isolado, nada fica carregado", file=sys.stderr)
        return 2
    if (args.cpu_fallback or args.retries) and not args.isolate:
        print("--cpu-fallback e --retries só valem com --isolate", file=sys.stderr)
        return 2
    if not 0 <= args.retries <= 10:
        print("--retries precisa estar entre 0 e 10", file=sys.stderr)
        return 2
    options = {"guidance": args.guidance, "offline": args.offline, "half": args.half}
    backend = (IsolatedBackend(args.model, args.device, cpu_fallback=args.cpu_fallback,
                               retries=args.retries, **options)
               if args.isolate else MusicGenBackend(args.model, args.device, **options))
    service = MusicService(backend, max_seconds=args.max_seconds,
                           log=lambda text: print(f"[music] {text}", flush=True))
    if args.preload:
        try:
            backend.load()
        except ServerError as exc:
            print(f"[music] {exc.message}", file=sys.stderr)
            return 2
    server = ThreadingHTTPServer((args.host, args.port), make_handler(service))
    print(f"[music] ouvindo em http://{args.host}:{args.port}/music "
          f"(modelo {args.model}, device {args.device}, até {args.max_seconds:g} s por tomada)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[music] encerrado", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
