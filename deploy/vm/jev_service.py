"""Single-worker inference service for the pinned JevStyle GGUF release."""
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import jev_style_decision_gguf as scorer


OPTIONS = {
    "allow": "O NPC aceita ou coopera livremente.",
    "partial": "O NPC pede uma condição, negocia ou coopera apenas em parte.",
    "refuse": "O NPC rejeita a proposta ou impede a tentativa.",
    "own_beat": "O NPC toma a iniciativa de outra ação por um objetivo próprio.",
}
lock = Lock()


@asynccontextmanager
async def lifespan(app):
    scorer.LLAMA_N_CTX = 2048
    engine = scorer.JevStyleDecisionGGUF(quant="Q4_K_M", n_gpu_layers=0, max_len=1800,
                                         n_ubatch=128, threads=6, verify=True)
    app.state.engine = engine
    try:
        yield
    finally:
        engine.close()


app = FastAPI(lifespan=lifespan)


class Scene(BaseModel):
    action: str = Field(min_length=1, max_length=650)
    scene: str = Field(max_length=600)
    npc: str = Field(max_length=1100)


@app.get("/health")
def health():
    return {"model": scorer.MODEL_NAME, "ready": app.state.engine.proc.poll() is None}


@app.post("/reaction")
def reaction(scene: Scene):
    if not lock.acquire(blocking=False):
        raise HTTPException(429, "busy")
    try:
        result = app.state.engine.decide(scene.model_dump(), "Qual reação do NPC é mais coerente com "
                                         "sua personalidade, sua memória e a ação atual?", OPTIONS)
        return {k: result[k] for k in ("answer", "top_probability", "model")}
    except scorer.InputBudgetError as exc:
        raise HTTPException(422, "input exceeds model context") from exc
    finally:
        lock.release()
