"""OmniVoice sempre carregado: um processo omnivoice-serve e uma fila justa.

O omnivoice-tts carregava modelo e codec (~2 s) a cada pedido. O
omnivoice-serve fica vivo e gera um trecho curto por vez. Quem fala divide o
texto em trechos (o primeiro menor, para a voz começar logo) e pede um de cada
vez; a vez na placa vale só durante a geração do trecho, nunca enquanto se
espera um cliente. Um stream abandonado não segura ninguém (30/11/2026: um
gerador esquecido no meio de um yield prendeu a voz de todos por 18 minutos).

Ordem: quem começou primeiro gera primeiro. A narração em curso não perde a
vez para o pedaço seguinte que o jogo já pediu adiantado.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import os
import re
import select
import struct
import subprocess
import threading
import time

logger = logging.getLogger("audio-server")

SERVE_BIN = "/home/caio/voicestudio-build/omnivoice.cpp/build/omnivoice-serve"
STEPS = {"omnivoice": 16, "omnivoice-fast": 12}
READY_TIMEOUT_S = 60
PIECE_TIMEOUT_S = 60
FIRST_PIECE_CHARS = 80
PIECE_CHARS = 220
SAMPLE_RATE = 24000
# Pausa entre frases: cada trecho sai aparado, e colados soariam corridos.
SENTENCE_GAP = b"\x00\x00" * int(SAMPLE_RATE * 0.12)


class WorkerUnavailable(RuntimeError):
    pass


def wav_stream_header(sample_rate: int = SAMPLE_RATE) -> bytes:
    """Cabeçalho WAV PCM16 mono de tamanho aberto, igual ao do omnivoice-tts -o -."""
    size = 0x7FFFFFFF
    return (b"RIFF" + struct.pack("<I", size) + b"WAVE" + b"fmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
            + b"data" + struct.pack("<I", size))


_SENTENCE = re.compile(r"[^.!?…]+(?:[.!?…]+[\"”»')\]]*|$)")


def split_pieces(text: str, first: int = FIRST_PIECE_CHARS, rest: int = PIECE_CHARS) -> list[str]:
    """Trechos de frases inteiras; o primeiro menor. Frase longa demais quebra
    na vírgula e, em último caso, entre palavras."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return []
    units: list[str] = []
    for sentence in (m.group(0).strip() for m in _SENTENCE.finditer(clean)):
        if not sentence:
            continue
        if len(sentence) <= rest:
            units.append(sentence)
            continue
        part = ""
        for clause in re.split(r"(?<=[,;:])\s+", sentence):
            for word in clause.split(" ") if len(clause) > rest else [clause]:
                joined = f"{part} {word}".strip()
                if len(joined) > rest and part:
                    units.append(part)
                    part = word
                else:
                    part = joined
        if part:
            units.append(part)
    pieces: list[str] = []
    current = ""
    for unit in units:
        limit = first if not pieces else rest
        joined = f"{current} {unit}".strip()
        if current and len(joined) > limit:
            pieces.append(current)
            current = unit
        else:
            current = joined
    if current:
        pieces.append(current)
    return pieces


class _Turns:
    """Vez na placa por ordem de chegada do pedido (não do trecho)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._waiting: list[tuple[float, int]] = []
        self._busy = False

    def acquire(self, ticket: tuple[float, int]) -> None:
        with self._cond:
            heapq.heappush(self._waiting, ticket)
            while self._busy or self._waiting[0] != ticket:
                self._cond.wait()
            heapq.heappop(self._waiting)
            self._busy = True

    def release(self) -> None:
        with self._cond:
            self._busy = False
            self._cond.notify_all()


_turns = _Turns()
_seq = itertools.count()


def new_ticket() -> tuple[float, int]:
    return (time.monotonic(), next(_seq))


class OmniWorker:
    def __init__(self, model: str, codec: str, lang: str = "Portuguese") -> None:
        self._args = [SERVE_BIN, "--model", model, "--codec", codec, "--lang", lang]
        self._proc: subprocess.Popen | None = None
        self._start_lock = threading.Lock()

    def start(self) -> None:
        with self._start_lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            if not os.path.isfile(SERVE_BIN):
                raise WorkerUnavailable("omnivoice-serve ausente")
            t = time.time()
            self._proc = subprocess.Popen(self._args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL)
            kind, _ = self._frame(READY_TIMEOUT_S)
            if kind != "R":
                self._kill()
                raise WorkerUnavailable("omnivoice-serve não ficou pronto")
            logger.info("omnivoice-serve carregado em %.1f s (pid %d)", time.time() - t, self._proc.pid)

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()

    def _read(self, n: int, deadline: float) -> bytes:
        out = bytearray()
        fd = self._proc.stdout.fileno()
        while len(out) < n:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise TimeoutError("omnivoice-serve não respondeu")
            chunk = os.read(fd, n - len(out))
            if not chunk:
                raise EOFError("omnivoice-serve saiu")
            out += chunk
        return bytes(out)

    def _frame(self, timeout: float) -> tuple[str, bytes]:
        deadline = time.monotonic() + timeout
        head = self._read(5, deadline)
        size = struct.unpack("<I", head[1:])[0]
        return chr(head[0]), self._read(size, deadline) if size else b""

    def _once(self, text: str, rvq: str, ref_text: str, steps: int) -> bytes:
        self.start()
        body = text.encode()
        ref = ref_text.encode()
        self._proc.stdin.write(f"SYN {steps} 42 {len(body)} {len(ref)} {rvq}\n".encode() + body + ref)
        self._proc.stdin.flush()
        pcm = b""
        while True:
            kind, data = self._frame(PIECE_TIMEOUT_S)
            if kind == "A":
                pcm += data
            elif kind == "E":
                return pcm
            elif kind == "X":
                raise RuntimeError(data.decode(errors="replace"))

    def piece(self, ticket, text: str, rvq: str, ref_text: str, steps: int) -> bytes:
        """PCM16 24 kHz de um trecho. Espera a vez; se o processo caiu, sobe de novo uma vez."""
        _turns.acquire(ticket)
        try:
            try:
                return self._once(text, rvq, ref_text, steps)
            except (BrokenPipeError, EOFError, TimeoutError, OSError) as exc:
                logger.warning("omnivoice-serve reiniciando: %s", exc)
                self._kill()
                return self._once(text, rvq, ref_text, steps)
        finally:
            _turns.release()
