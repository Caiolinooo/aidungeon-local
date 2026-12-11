"""Modelos pydantic dos REQUESTS (validação → 422 conforme contrato).

As respostas são dicts produzidos pelos helpers de `app.db` (que já emitem
exatamente os campos do openapi.yaml: tags/triggers como arrays, booleans
como true/false, timestamps ISO-8601).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class UserCreate(BaseModel):
    username: str
    password: str


class UserPassword(BaseModel):
    password: str


class StoryStart(BaseModel):
    """Início nomeado. Na lista do scenario, o primeiro é o padrão."""

    id: str | None = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=50000)

    @field_validator("id", "title", "text", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        if value is None:
            return value
        if not isinstance(value, str):
            raise ValueError("deve ser texto")
        return value.strip()

    @field_validator("title", "text")
    @classmethod
    def _nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("não pode ficar em branco")
        return value.strip()

    @field_validator("id")
    @classmethod
    def _blank_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


def _unique_story_starts(starts: list[StoryStart] | None) -> list[StoryStart] | None:
    if not starts:
        return starts
    if len(starts) > 30:
        raise ValueError("Começos da história demais.")
    ids = [item.id for item in starts if item.id]
    if len(ids) != len(set(ids)):
        raise ValueError("Começo da história com id repetido.")
    return starts


class StoryCardUpsert(BaseModel):
    title: str | None = None
    type: str | None = None
    triggers: list[str] | None = None
    entry: str | None = None
    pinned: bool | None = None
    use_for_character_creation: bool | None = None
    # v0.3.0: assets do NPC (portrait_image_id é interno — definido pelo job)
    portrait_prompt: str | None = None
    voice: str | None = None
    vrm_id: str | None = None
    # v0.5.0: ficha estruturada do NPC (objeto JSON — ver docs/openapi.yaml)
    sheet: dict | None = None
    # Fichas de cenário: arte pronta (media_images) e voz do mundo (world.voices[].id).
    image_id: str | None = Field(default=None, max_length=64)
    voice_id: str | None = Field(default=None, max_length=40)


class PortraitSourceRequest(BaseModel):
    source: Literal["anchor", "reference"] = "anchor"


class TurnaroundRequest(BaseModel):
    force: bool = False


class CardRegenerateRequest(BaseModel):
    scope: Literal["all", "field"]
    field: str | None = None
    overwrite: bool = False


class CardBulkAction(BaseModel):
    action: Literal["delete", "pin", "unpin", "retype"]
    card_ids: list[str] = Field(min_length=1)
    new_type: str | None = None  # required if action == "retype"


class ScenarioCreate(BaseModel):
    title: str
    description: str = ""
    ai_instructions: str = ""
    plot_essentials: str = ""
    authors_note: str = ""
    opening_text: str = ""
    story_starts: list[StoryStart] = Field(default_factory=list)
    image_style: str = ""
    tags: list[str] = Field(default_factory=list)
    # cards iniciais do rascunho do assistente (v2) — herdados pela aventura
    story_cards: list[StoryCardUpsert] = Field(default_factory=list)
    third_person: bool = False

    @field_validator("story_starts")
    @classmethod
    def _starts(cls, starts: list[StoryStart]) -> list[StoryStart]:
        return _unique_story_starts(starts) or []


class ScenarioUpdate(BaseModel):
    """PATCH/PUT /api/scenarios/{id} — todos os campos opcionais."""
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    ai_instructions: str | None = None
    plot_essentials: str | None = None
    authors_note: str | None = None
    opening_text: str | None = None
    story_starts: list[StoryStart] | None = None
    image_style: str | None = None
    tags: list[str] | None = None
    story_cards: list[StoryCardUpsert] | None = None
    third_person: bool | None = None

    @field_validator("story_starts")
    @classmethod
    def _starts(cls, starts: list[StoryStart] | None) -> list[StoryStart] | None:
        return _unique_story_starts(starts)


class AdventureCreate(BaseModel):
    initial_mode: str | None = Field(default=None, max_length=40)
    character_name: str | None = Field(default=None, max_length=80)
    character_background: str = Field(default="", max_length=1200)
    premade_name: str | None = Field(default=None, min_length=1, max_length=80)
    scenario_id: str | None = None
    publication_id: str | None = None
    publication_version: int | None = Field(default=None, ge=1)
    title: str | None = None
    tags: list[str] | None = None
    image_style: str | None = None
    ai_instructions: str | None = None
    plot_essentials: str | None = None
    authors_note: str | None = None
    third_person: bool | None = None
    character_rules: str | None = Field(default=None, max_length=4000)
    start_id: str | None = Field(default=None, max_length=80)
    # Abertura escrita por quem cria a aventura: entra no lugar do começo do mundo.
    custom_start: str | None = Field(default=None, max_length=8000)
    # Classe ou traço inicial do mundo, para o personagem criado à mão.
    starting_trait: str | None = Field(default=None, min_length=1, max_length=60)
    # Herói salvo da conta; nível e itens só entram com hero_carry (decisão do anfitrião).
    hero_id: str | None = Field(default=None, min_length=1, max_length=64)
    hero_carry: bool = False


class AdventureUpdate(BaseModel):
    """PATCH /adventures/{id} — campos ausentes não são alterados."""
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    tags: list[str] | None = None
    ai_instructions: str | None = None
    plot_essentials: str | None = None
    authors_note: str | None = None
    story_summary: str | None = None
    image_style: str | None = None
    third_person: bool | None = None
    turn_mode: bool | None = None
    dm_mode: bool | None = None
    character_rules: str | None = Field(default=None, max_length=4000)


class CharacterSheet(BaseModel):
    """Ficha do personagem do jogador. Campos ausentes ficam de fora.

    `class` é palavra reservada: o campo Python é `class_`, o JSON é `class`.
    """
    model_config = ConfigDict(populate_by_name=True)

    appearance: str = ""
    body: str = ""
    clothing: str = ""
    status: str = ""
    stats: dict = Field(default_factory=dict)
    notes: str = ""
    class_: str = Field(default="", alias="class")


class PlayerCharacterUpsert(BaseModel):
    """PUT /adventures/{id}/character — cria ou atualiza o personagem de quem joga."""
    title: str = Field(min_length=1, max_length=80)
    sheet: CharacterSheet = Field(default_factory=CharacterSheet)
    portrait_prompt: str | None = None


class AdventureFromDraft(BaseModel):
    """POST /adventures/from-draft — cenário, aventura, ficha e ruleset numa transação."""
    draft: ScenarioCreate
    character: PlayerCharacterUpsert | None = None
    ruleset_id: str | None = None
    start_id: str | None = Field(default=None, max_length=80)


class AdventureShareCreate(BaseModel):
    """POST /adventures/{id}/sharing — inclui um jogador na aventura."""
    username: str = Field(min_length=1, max_length=32)


class ActionRequest(BaseModel):
    type: Literal["do", "say", "story"]
    text: str = Field(min_length=1)
    web_search: bool = False


class ActionPatch(BaseModel):
    text: str


class MemoryUpdate(BaseModel):
    plot_essentials: str | None = None
    authors_note: str | None = None
    story_summary: str | None = None
    ai_instructions: str | None = None
    image_style: str | None = None
    third_person: bool | None = None


class MemoryCreate(BaseModel):
    """POST /api/adventures/{id}/memories — cria memória avulsa no memory bank."""
    text: str = Field(min_length=1, max_length=4000, description="Texto do fato a ser lembrado")
    seq_start: int | None = Field(default=None, description="Primeira ação coberta")
    seq_end: int | None = Field(default=None, description="Última ação coberta")


class MemoryPatch(BaseModel):
    """PATCH /api/adventures/{id}/memories/{memory_id} — campos ausentes não são alterados."""
    text: str | None = Field(default=None, min_length=1, max_length=4000, description="Novo texto do fato")
    seq_start: int | None = Field(default=None, description="Primeira ação coberta")
    seq_end: int | None = Field(default=None, description="Última ação coberta")


class MemoryRegenerateResponse(BaseModel):
    """Resposta de POST /api/adventures/{id}/memories/regenerate."""
    status: Literal["regenerated"] = "regenerated"
    count: int


class LlmSettingsUpdate(BaseModel):
    """Todos os campos opcionais; omitidos permanecem (api_key="" remove a chave)."""
    base_url: str | None = None
    api_key: str | None = None
    model_alias: str | None = None
    context_size: int | None = Field(default=None, ge=4096, le=262144)
    max_tokens: int | None = Field(default=None, ge=100, le=2048)
    streaming: bool | None = None
    disable_thinking: bool | None = None
    allow_vision_fallback: bool | None = None
    timeout_seconds: int | None = None
    # sampler (persistidos como overrides sampler.*)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    min_p: float | None = Field(default=None, ge=0.0, le=1.0)
    repetition_penalty: float | None = Field(default=None, ge=1.0, le=2.0)
    presence_penalty: float | None = Field(default=None, ge=-2.0, le=2.0)
    frequency_penalty: float | None = Field(default=None, ge=-2.0, le=2.0)
    dry_multiplier: float | None = Field(default=None, ge=0.0, le=5.0)
    dry_base: float | None = Field(default=None, ge=1.0, le=3.0)
    dry_allowed_length: int | None = Field(default=None, ge=1, le=10)
    dry_penalty_last_n: int | None = Field(default=None)
    retry_temperature_step: float | None = Field(default=None, ge=0.0, le=0.5)
    max_retry_temperature: float | None = Field(default=None, ge=0.0, le=2.0)


# ------------------------------------------------------------------ v2: see
class SeeRequest(BaseModel):
    action_seq: int
    extra_prompt: str = ""


class ClipRequest(BaseModel):
    """POST /api/adventures/{id}/clips — PNG de origem e o movimento do clipe."""
    image_id: str = Field(min_length=1)
    prompt: str = Field(min_length=1, max_length=2000)


# ------------------------------------------------------------- v2: settings
class ImageSettingsUpdate(BaseModel):
    """Todos os campos opcionais; omitidos permanecem (openai_api_key="" remove)."""
    enabled: bool | None = None
    provider: Literal["sdwebui", "comfyui", "openai_compatible"] | None = None
    sdwebui_base_url: str | None = None
    sdwebui_steps: int | None = Field(default=None, ge=1, le=150)
    sdwebui_width: int | None = Field(default=None, ge=64, le=4096)
    sdwebui_height: int | None = Field(default=None, ge=64, le=4096)
    comfyui_base_url: str | None = None
    comfyui_steps: int | None = Field(default=None, ge=1, le=150)
    comfyui_width: int | None = Field(default=None, ge=64, le=4096)
    comfyui_height: int | None = Field(default=None, ge=64, le=4096)
    negative_prompt: str | None = None
    openai_base_url: str | None = None
    openai_api_key: str | None = None
    openai_model: str | None = None
    openai_size: str | None = None
    style_suffix: str | None = None
    seed: int | None = Field(default=None, ge=-1, le=2147483647)
    variation: int | None = Field(default=None, ge=0, le=1000000)
    cfg_scale: float | None = Field(default=None, ge=1.0, le=30.0)
    sampler_name: str | None = Field(default=None, min_length=1, max_length=80)
    scheduler: str | None = Field(default=None, min_length=1, max_length=80)
    denoising_strength: float | None = Field(default=None, ge=0.0, le=1.0)
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    sd_model_checkpoint: str | None = Field(default=None, max_length=300)
    comfyui_engine: Literal[
        "qwen", "flux2_klein", "z_image_turbo", "checkpoint", "custom"] | None = None
    flux2_steps: int | None = Field(default=None, ge=1, le=8)
    flux2_cfg: float | None = Field(default=None, ge=1.0, le=2.0)
    flux2_sampler: Literal["euler", "res_multistep"] | None = None
    flux2_megapixels: float | None = None
    zimage_steps: int | None = Field(default=None, ge=1, le=20)
    zimage_cfg: float | None = Field(default=None, ge=0.0, le=20.0)
    zimage_shift: float | None = Field(default=None, ge=0.01, le=100.0)
    video_engine: Literal["ltxv", "wan", "h3"] | None = None
    video_steps: int | None = Field(default=None, ge=1, le=40)
    video_cfg: float | None = Field(default=None, ge=0.0, le=20.0)
    video_width: int | None = Field(default=None, ge=64, le=1920)
    video_height: int | None = Field(default=None, ge=64, le=1920)
    video_frames: int | None = Field(default=None, ge=5, le=241)
    video_fps: float | None = Field(default=None, ge=8.0, le=30.0)

    @field_validator("flux2_megapixels")
    @classmethod
    def _flux2_megapixels(cls, value: float | None) -> float | None:
        if value is None:
            return None
        number = float(value)
        if number not in (0.25, 1.0):
            raise ValueError("flux2_megapixels deve ser 0.25 ou 1")
        return number


# ------------------------------------------------------------------ v4: voice
class SceneSyncRequest(BaseModel):
    """POST /api/adventures/{id}/scene — retry força outra pintura do fundo."""
    retry: bool = False


class TtsRequest(BaseModel):
    """POST /api/tts — voice omitida (null) usa narrator_voice da config.

    `emotion` é uma dica (joy, anger, fear, sadness, tenderness, surprise,
    disgust, neutral). Com `adventure_id`, a emoção atribuída ao NPC citado
    por último vence a varredura global e a dica; sem NPC, a linha global vence.
    """
    text: str
    voice: str | None = None
    emotion: str | None = None
    adventure_id: str | None = None


class TtsPlanRequest(BaseModel):
    """POST /api/tts/plan — divide a narração entre o narrador e os NPCs com voz."""
    text: str = Field(max_length=50000)
    adventure_id: str | None = None


class VoiceSettingsUpdate(BaseModel):
    """Todos os campos opcionais; omitidos permanecem (api_key="" remove a chave)."""
    enabled: bool | None = None
    base_url: str | None = None
    tts_model: str | None = None
    stt_model: str | None = None
    narrator_voice: str | None = None
    voices: list[str] | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    api_key: str | None = None


# ------------------------------------------------------------ v2/v9: assistant
class AssistantScenarioRequest(BaseModel):
    brief: str = Field(min_length=3)
    language: str = "en"
    genre: str | None = None
    tone: str | None = None
    pov: Literal["second", "third", "first"] | None = None
    protagonist_name: str | None = None
    protagonist_role: str | None = None
    protagonist_appearance: str | None = None
    protagonist_description: str | None = None
    ruleset_name: str | None = None
    ruleset_rules: str | None = None
    image_style: str | None = None
    card_count: int | None = Field(default=None, ge=3, le=8)
    web_search_mode: Literal["auto", "always", "off"] = "auto"


class AssistantGenerateRequest(BaseModel):
    brief: str = Field(min_length=3)
    current: dict | None = None
    language: str = "en"
    genre: str = ""
    tone: str = ""
    pov: Literal["second", "third", "first"] | None = None
    protagonist_name: str = ""
    protagonist_role: str = ""
    protagonist_appearance: str = ""
    protagonist_description: str = ""
    ruleset_name: str = ""
    ruleset_rules: str = ""
    image_style: str = ""
    card_count: int = Field(default=5, ge=3, le=8)
    web_search_mode: Literal["auto", "always", "off"] = "auto"
    deep_characters: bool = True


class AssistantFieldRequest(BaseModel):
    field: Literal["title", "description", "ai_instructions", "plot_essentials",
                   "authors_note", "opening_text", "image_style", "tags", "story_cards"]
    brief: str | None = None
    current: str | None = None
    draft: dict | None = None
    instruction: str | None = None
    web_search: bool = False
    language: str = "en"


class AssistantCardRequest(BaseModel):
    concept: str = Field(min_length=2)
    card_type: str = "character"
    adventure_id: str | None = None
    draft: dict | None = None
    current_card: dict | None = None
    instruction: str | None = None
    web_search: bool = False
    language: str = "pt"

class CardEnrichRequest(BaseModel):
    web_search: bool = False


class AssistantSyncPlotRequest(BaseModel):
    adventure_id: str
    instruction: str | None = None
    language: str = "pt"


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=2)
    language: str = "pt"
    max_results: int = Field(default=5, ge=1, le=10)


class EmbeddingsSettingsUpdate(BaseModel):
    enabled: bool | None = None
    base_url: str | None = None
    model: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    api_key: str | None = None


class ModelDiscoverRequest(BaseModel):
    """POST /api/settings/models/discover — puxa e pesquisa modelos de um provedor."""
    kind: Literal["llm", "image", "voice", "embeddings"]
    provider: str | None = Field(default=None, max_length=64)
    profile_id: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    query: str = Field(default="", max_length=200)
    task: Literal["tts", "stt", "all"] | None = None
    only_matching: bool = False
    limit: int = Field(default=120, ge=1, le=500)


class ProviderProfileLlmConfig(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    model_alias: str | None = Field(default=None, max_length=300)


class ProviderProfileImageConfig(BaseModel):
    provider: Literal["openai_compatible", "comfyui", "sdwebui"] | None = None
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, max_length=300)
    size: str | None = Field(default=None, max_length=64)
    sd_model_checkpoint: str | None = Field(default=None, max_length=300)


class ProviderProfileVoiceConfig(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    tts_model: str | None = Field(default=None, max_length=300)
    stt_model: str | None = Field(default=None, max_length=300)
    narrator_voice: str | None = Field(default=None, max_length=120)
    voices: list[str] | None = None


class ProviderProfileEmbeddingsConfig(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, max_length=300)


class ProviderProfileUpsert(BaseModel):
    """POST /api/settings/profiles e PUT /api/settings/profiles/{id}."""
    id: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=120)
    provider_id: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    capabilities: list[Literal["llm", "image", "voice", "embeddings"]] | None = None
    llm: ProviderProfileLlmConfig | None = None
    image: ProviderProfileImageConfig | None = None
    voice: ProviderProfileVoiceConfig | None = None
    embeddings: ProviderProfileEmbeddingsConfig | None = None
    inherit_key_from: Literal["llm", "image", "voice", "embeddings"] | None = None
    sync_active: bool = True


class ProviderProfileActivateRequest(BaseModel):
    """POST /api/settings/profiles/{id}/activate — omitir kinds ativa todas as capabilities."""
    kinds: list[Literal["llm", "image", "voice", "embeddings"]] | None = None


class ProviderProfileCaptureRequest(BaseModel):
    """POST /api/settings/profiles/capture-current — salva o setup atual como perfil."""
    name: str = Field(min_length=1, max_length=120)
    profile_id: str | None = Field(default=None, max_length=64)
    kinds: list[Literal["llm", "image", "voice", "embeddings"]] | None = None
    activate: bool = True


class ScriptingSettingsUpdate(BaseModel):
    input_modifier: str | None = None
    context_modifier: str | None = None
    output_modifier: str | None = None


class RuntimePlacementUpdate(BaseModel):
    llm: Literal["local", "colab"] | None = None
    comfyui: Literal["local", "colab"] | None = None


class RuntimeModelUpdate(BaseModel):
    llm: str | None = Field(default=None, min_length=1, max_length=200)
    image: str | None = Field(default=None, min_length=1, max_length=200)
    video: str | None = Field(default=None, min_length=1, max_length=200)


class RuntimeEndpointUpdate(BaseModel):
    """String vazia é rascunho válido no lado Colab. Não omitir o campo vazio."""
    local_llm: str | None = Field(default=None, max_length=500)
    local_comfyui: str | None = Field(default=None, max_length=500)
    colab_llm: str | None = Field(default=None, max_length=500)
    colab_comfyui: str | None = Field(default=None, max_length=500)

    @field_validator("local_llm", "local_comfyui", "colab_llm", "colab_comfyui")
    @classmethod
    def _strip_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class RuntimeSettingsUpdate(BaseModel):
    """PUT /api/settings/runtime. Campo omitido permanece."""
    mode: Literal["local", "hybrid", "colab"] | None = None
    placements: RuntimePlacementUpdate | None = None
    models: RuntimeModelUpdate | None = None
    endpoints: RuntimeEndpointUpdate | None = None
    project_url: str | None = Field(default=None, max_length=500)

    @field_validator("project_url")
    @classmethod
    def _strip_project_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class RuntimeRegistrationEndpoints(BaseModel):
    llm: str = ""
    comfyui: str = ""
    voice: str = Field(default="", max_length=500)

    @field_validator("llm", "comfyui", "voice")
    @classmethod
    def _strip_endpoint(cls, value: str) -> str:
        return value.strip()


class RuntimeRegistrationModels(BaseModel):
    llm: str = Field(min_length=1, max_length=200)
    image: str = Field(min_length=1, max_length=200)
    video: str = Field(min_length=1, max_length=200)


class RuntimeRegistration(BaseModel):
    """POST /api/runtime/register. Os ids têm de ser os modelos já selecionados."""
    endpoints: RuntimeRegistrationEndpoints
    models: RuntimeRegistrationModels
    hardware: dict[str, Any] = Field(default_factory=dict)
    voice_models: dict[str, str] = Field(default_factory=dict)


class AdventureScriptsUpdate(BaseModel):
    """PUT /api/adventures/{id}/scripts.

    Campo omitido permanece. String vazia ou só espaços apaga o hook da
    aventura para o turno voltar a `script:global:*` daquele hook.
    O texto passa pelo validador do sandbox e não é executado neste endpoint.
    """
    input_modifier: str | None = None
    context_modifier: str | None = None
    output_modifier: str | None = None


class RulesetUpsert(BaseModel):
    """POST exige name e rules (a rota recusa ausência). PUT aceita qualquer subconjunto."""
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    rules: str | None = Field(default=None, min_length=1, max_length=4000)


class RulesetApply(BaseModel):
    """POST /adventures/{id}/rulesets/apply — copia rules para character_rules."""
    ruleset_id: str = Field(min_length=1)
    mode: Literal["replace", "append"] = "replace"


class QuestStageIn(BaseModel):
    id: str = ""
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    done: bool = False


class QuestTriggerClause(BaseModel):
    model_config = ConfigDict(extra="allow")
    fact: Literal[
        "hp", "gold", "san", "resource", "item", "location", "relation",
        "outcome", "turn", "flag", "quest", "event", "arc", "faction", "stage",
        "npc_state", "foe_type", "in_combat", "skill", "attribute", "xp",
    ]
    op: Literal["eq", "ne", "lt", "lte", "gt", "gte"] | None = None
    value: int | str | bool | None = None
    name: str | None = Field(default=None, max_length=80)
    qty: int | None = Field(default=None, ge=0, le=999)
    title: str | None = Field(default=None, max_length=120)
    place: str | None = Field(default=None, max_length=80)
    card_id: str | None = Field(default=None, max_length=80)
    location_id: str | None = Field(default=None, max_length=80)
    a: str | None = Field(default=None, max_length=80)
    b: str | None = Field(default=None, max_length=80)
    stat: str | None = Field(default=None, max_length=40)
    other_id: str | None = Field(default=None, max_length=80)


class QuestTriggerEffect(BaseModel):
    """Sem `type` (ou `quest`) muda uma missão; os outros tipos levam campos extras."""
    model_config = ConfigDict(extra="allow")
    type: Literal[
        "quest", "story", "flag", "event_start", "quest_add", "arc_reveal", "arc_status", "faction",
        "attribute", "skill", "location_move",
    ] = "quest"
    quest_id: str = ""
    # Status de missão ou de arco, conforme o tipo; quests.normalize_effect valida.
    status: str | None = Field(default=None, max_length=20)
    stage_id: str = ""
    done: bool | None = None
    progress: int | None = Field(default=None, ge=0, le=999)
    progress_delta: int | None = Field(default=None, ge=-999, le=999)


class QuestTriggerIn(BaseModel):
    id: str = ""
    recurring: bool = False
    when: list[QuestTriggerClause] = Field(min_length=1, max_length=12)
    apply: list[QuestTriggerEffect] = Field(min_length=1, max_length=8)


class QuestTriggerCreate(BaseModel):
    """POST /adventures/{id}/sim/triggers. `quest_id` no efeito aponta a missão."""
    id: str = ""
    recurring: bool = False
    quest_id: str = ""
    when: list[QuestTriggerClause] = Field(min_length=1, max_length=12)
    apply: list[QuestTriggerEffect] = Field(min_length=1, max_length=8)


class QuestCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    status: Literal["hidden", "planned", "available", "accepted", "completed", "failed"] = "planned"
    stages: list[QuestStageIn] = Field(default_factory=list, max_length=20)
    progress_target: int | None = Field(default=None, ge=1, le=999)
    triggers: list[QuestTriggerIn] = Field(default_factory=list, max_length=12)
    arc_id: str = Field(default="", max_length=80)
    xp: int | None = Field(default=None, ge=0, le=100000)
    # Encadeamento e recompensa (quests.py): ids exigidos e {gold, items: [{name, qty}]}.
    requires: list[str] = Field(default_factory=list, max_length=8)
    reward: dict | None = None


class QuestPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["hidden", "planned", "available", "accepted", "completed", "failed"] | None = None
    stages: list[QuestStageIn] | None = None
    progress_target: int | None = Field(default=None, ge=1, le=999)


class QuestTransition(BaseModel):
    status: Literal["hidden", "planned", "available", "accepted", "completed", "failed"] | None = None
    stage_id: str | None = None
    done: bool | None = None
    progress: int | None = Field(default=None, ge=0, le=999)




class NarrativeEventIn(BaseModel):
    """Evento narrativo: um beat dirigido ao narrador por `target_turns` turnos."""
    id: str = Field(default="", max_length=60)
    title: str = Field(min_length=1, max_length=120)
    beats: str = Field(min_length=1, max_length=1500)
    target_turns: int = Field(default=3, ge=1, le=20)
    on_complete: list[QuestTriggerEffect] = Field(default_factory=list, max_length=8)


class ArcIn(BaseModel):
    id: str = Field(default="", max_length=60)
    title: str = Field(min_length=1, max_length=120)
    theme: str = Field(default="", max_length=300)
    premise: str = Field(default="", max_length=300)
    conclusion: str = Field(default="", max_length=400)
    min_quests: int = Field(default=0, ge=0, le=20)
    secrets: list[str] = Field(default_factory=list, max_length=8)


class ArcReveal(BaseModel):
    index: int | None = Field(default=None, ge=0, le=19)


class ArcStatusIn(BaseModel):
    status: Literal["active", "concluded", "failed"]


class FactionIn(BaseModel):
    id: str = Field(default="", max_length=60)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=400)
    rep: int = Field(default=0, ge=-100, le=100)
    members: list[str] = Field(default_factory=list, max_length=40)


class FactionRepIn(BaseModel):
    delta: int = Field(ge=-200, le=200)
