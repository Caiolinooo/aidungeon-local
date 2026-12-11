import React, { useEffect, useState } from 'react'
import FastVoiceToggle from '../components/FastVoiceToggle.jsx'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api.js'
import { useToast } from '../components/Toast.jsx'
import { useTheme } from '../themeContext.jsx'
import NotificationBell from '../components/NotificationBell.jsx'
import ReaderPreferencesModal from '../components/ReaderPreferencesModal.jsx'
import VoiceCloneModal from '../components/VoiceCloneModal.jsx'
import { HealthCheck, SettingField } from '../components/settings/Controls.jsx'
import ImageAdvancedControls from '../components/settings/ImageAdvancedControls.jsx'
import ImageEngineFields, {
  IMAGE_ENGINE_DEFAULTS,
  imageEnginePayload,
} from '../components/settings/ImageEngineFields.jsx'
import LlmSamplingControls, { LLM_DEFAULTS } from '../components/settings/LlmSamplingControls.jsx'
import ProfileQuickBar from '../components/settings/ProfileQuickBar.jsx'
import ProviderModelPicker from '../components/settings/ProviderModelPicker.jsx'
import ProviderProfilesTab from '../components/settings/ProviderProfilesTab.jsx'
import GameQuality from '../components/settings/GameQuality.jsx'
import ErrorBoundary from '../components/ErrorBoundary.jsx'
import ApiKeysPanel from '../components/ApiKeysPanel.jsx'
import RuntimeSettings, {
  configFromRuntimeResponse,
  extractCatalog,
  extractHardware,
  extractRegistration,
  isAllLocalRuntime,
  normalizeRuntimeConfig,
  runtimePayload,
} from '../components/settings/RuntimeSettings.jsx'
import {
  ArrowLeft,
  Cpu,
  Image as ImageIcon,
  Volume2,
  Brain,
  Code2,
  Save,
  Play,
  Sliders,
  BookOpen,
  Server,
  Layers,
} from 'lucide-react'

const TABS = [
  { id: 'profiles', label: 'Perfis e APIs', icon: Layers },
  { id: 'llm', label: 'Modelo e amostragem', icon: Cpu },
  { id: 'image', label: 'Geração de imagem', icon: ImageIcon },
  { id: 'voice', label: 'Voz e fala', icon: Volume2 },
  { id: 'memory', label: 'Memória e scripts', icon: Brain },
  { id: 'game', label: 'Qualidade do jogo', icon: Sliders },
  { id: 'runtime', label: 'Runtime e modelos', icon: Server },
]

export default function Settings() {
  const navigate = useNavigate()
  const toast = useToast()
  const { theme } = useTheme()
  const [activeTab, setActiveTab] = useState('llm')
  const [showReaderModal, setShowReaderModal] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [providerPresets, setProviderPresets] = useState({
    llm: [],
    image: [],
    voice: [],
    embeddings: [],
  })
  const [providerProfiles, setProviderProfiles] = useState({
    profiles: [],
    active: { llm: null, image: null, voice: null, embeddings: null },
    templates: [],
  })
  const [activatingProfileId, setActivatingProfileId] = useState(null)

  // LLM Settings State
  const [llmForm, setLlmForm] = useState({
    provider: 'llamacpp',
    base_url: '',
    api_key: '',
    model_alias: 'auto',
    context_size: 65536,
    streaming: true,
    disable_thinking: true,
    allow_vision_fallback: true,
    timeout_seconds: 180,
    ...LLM_DEFAULTS,
  })
  const [llmApiKeyMasked, setLlmApiKeyMasked] = useState(null)
  const [llmHealth, setLlmHealth] = useState(null)

  // Image Settings State
  const [imageForm, setImageForm] = useState({
    enabled: true,
    provider: 'comfyui',
    sdwebui_base_url: 'http://127.0.0.1:7860',
    sdwebui_steps: 20,
    sdwebui_width: 1024,
    sdwebui_height: 1024,
    comfyui_base_url: 'http://127.0.0.1:8188',
    comfyui_steps: 8,
    comfyui_width: 1024,
    comfyui_height: 1024,
    ...IMAGE_ENGINE_DEFAULTS,
    negative_prompt: '',
    style_suffix: '',
    openai_base_url: 'https://api.openai.com/v1',
    openai_api_key: '',
    openai_model: 'dall-e-3',
    openai_size: '1024x1024',
    seed: '',
    variation: 0,
    timeout_seconds: 300,
    cfg_scale: 5,
    sampler_name: 'DPM++ 2M',
    scheduler: 'Karras',
    denoising_strength: 0.35,
    sd_model_checkpoint: '',
  })
  const [imageApiKeyMasked, setImageApiKeyMasked] = useState(null)

  // Voice Settings State
  const [voiceForm, setVoiceForm] = useState({
    enabled: true,
    base_url: 'http://127.0.0.1:8000',
    tts_model: 'omnivoice',
    stt_model: 'whisper-large-v3',
    narrator_voice: 'M1',
    voices: ['M1', 'M2', 'M3', 'F1', 'F2', 'F3'],
    cloned: [],
    timeout_seconds: 30,
    api_key: '',
  })
  const [voiceSettings, setVoiceSettings] = useState(null)
  const [previewingVoice, setPreviewingVoice] = useState(null)
  const [cloneOpen, setCloneOpen] = useState(false)
  // Embeddings & Scripting State
  const [embeddingsForm, setEmbeddingsForm] = useState({
    enabled: true,
    base_url: 'http://127.0.0.1:8081/v1',
    model: 'Qwen3-Embedding-0.6B',
    timeout_seconds: 30,
    api_key: '',
  })
  const [embeddingsApiKeyMasked, setEmbeddingsApiKeyMasked] = useState(null)
  const [scriptingForm, setScriptingForm] = useState({
    input_modifier: '',
    context_modifier: '',
    output_modifier: '',
  })
  const [runtimeForm, setRuntimeForm] = useState(() => normalizeRuntimeConfig(null))
  const [runtimeSaved, setRuntimeSaved] = useState(() => normalizeRuntimeConfig(null))
  const [runtimeCatalog, setRuntimeCatalog] = useState({ llm: {}, image: {}, video: {} })
  const [runtimeHardware, setRuntimeHardware] = useState(null)
  const [runtimeRegistration, setRuntimeRegistration] = useState(null)
  const [runtimeLoaded, setRuntimeLoaded] = useState(false)
  const [runtimeLoadError, setRuntimeLoadError] = useState('')
  const [downloadingNotebook, setDownloadingNotebook] = useState(false)
  const contextSizeMax = llmForm.context_size_max ?? 106496
  const contextPresets = [
    { label: '32k', val: 32768 },
    { label: '64k', val: 65536 },
    { label: '128k', val: 131072 },
  ]
    .filter((preset) => preset.val <= contextSizeMax)
    .concat([{ label: `${Math.round(contextSizeMax / 1024)}k máx.`, val: contextSizeMax }])

  const voiceOptions = [
    ...(voiceForm.voices || ['M1', 'M2', 'M3', 'F1', 'F2', 'F3']).map((voice) => ({
      value: voice,
      label: /^M\d+$/.test(voice)
        ? `${voice} (masculina)`
        : /^F\d+$/.test(voice)
          ? `${voice} (feminina)`
          : voice,
    })),
    ...(voiceForm.cloned || []).map((clone) => ({ value: clone.id, label: `${clone.name} (clone)` })),
  ]
  if (voiceForm.narrator_voice && !voiceOptions.some((option) => option.value === voiceForm.narrator_voice)) {
    voiceOptions.push({ value: voiceForm.narrator_voice, label: voiceForm.narrator_voice })
  }

  useEffect(() => {
    let cancelled = false
    async function loadAllSettings() {
      setLoading(true)
      api.healthLlm().then((health) => {
        if (!cancelled && health) setLlmHealth(health)
      }).catch(() => {})
      try {
        const [llm, img, vce, emb, scr, presetsRes, profilesRes, runtime] = await Promise.all([
          api.getLlmSettings().catch(() => ({})),
          api.getImageSettings().catch(() => ({})),
          api.getVoiceSettings().catch(() => ({})),
          api.getEmbeddingsSettings().catch(() => ({})),
          api.getScriptingSettings().catch(() => ({})),
          api.getProviderPresets().catch(() => ({})),
          api.getProviderProfiles().catch(() => ({})),
          api.getRuntimeSettings().then(
            (data) => ({ ok: true, data }),
            (error) => ({ ok: false, error }),
          ),
        ])
        if (cancelled) return

        if (presetsRes?.providers) {
          setProviderPresets((prev) => ({ ...prev, ...presetsRes.providers }))
        }
        if (profilesRes && Array.isArray(profilesRes.profiles)) {
          setProviderProfiles({
            profiles: profilesRes.profiles,
            active: profilesRes.active || { llm: null, image: null, voice: null, embeddings: null },
            templates: profilesRes.templates || [],
          })
        }
        if (llm && Object.keys(llm).length) {
          setLlmApiKeyMasked(llm.api_key || null)
          setLlmForm((prev) => ({
            ...prev,
            ...llm,
            api_key: '',
            context_size: Math.min(llm.context_size_max ?? 106496, llm.context_size || 65536),
          }))
        }
        if (img && Object.keys(img).length) {
          setImageApiKeyMasked(img.openai_api_key || null)
          setImageForm((prev) => ({ ...prev, ...img, openai_api_key: '' }))
        }
        if (vce && Object.keys(vce).length) {
          setVoiceSettings({ ...vce, cloned: [] })
          setVoiceForm((prev) => ({
            ...prev,
            ...vce,
            voices: vce.voices || prev.voices,
            cloned: [],
            api_key: '',
          }))
          api.voice.list().then((voiceList) => {
            if (cancelled || !voiceList) return
            const cloned = voiceList.cloned || []
            setVoiceSettings((prev) => ({ ...(prev || vce), cloned }))
            setVoiceForm((prev) => ({
              ...prev,
              voices: voiceList.voices || prev.voices,
              cloned,
            }))
          }).catch(() => {})
        }
        if (emb && Object.keys(emb).length) {
          setEmbeddingsApiKeyMasked(emb.api_key || null)
          setEmbeddingsForm((prev) => ({ ...prev, ...emb, api_key: '' }))
        }
        if (scr && Object.keys(scr).length) setScriptingForm((prev) => ({ ...prev, ...scr }))
        if (runtime?.ok) {
          const form = normalizeRuntimeConfig(runtime.data)
          setRuntimeForm(form)
          setRuntimeSaved(normalizeRuntimeConfig(form))
          setRuntimeCatalog(extractCatalog(runtime.data))
          setRuntimeHardware(extractHardware(runtime.data))
          setRuntimeRegistration(extractRegistration(runtime.data))
          setRuntimeLoadError('')
          setRuntimeLoaded(true)
        } else {
          setRuntimeLoaded(false)
          const message = runtime?.error?.message || 'erro desconhecido'
          setRuntimeLoadError(message)
          toast('Falha ao carregar o runtime: ' + message)
        }
      } catch (e) {
        toast('Falha ao carregar algumas configurações: ' + e.message)
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    loadAllSettings()
    return () => { cancelled = true }
  }, [toast])

  const refreshProfiles = () => {
    api.getProviderProfiles().then((res) => {
      if (res && Array.isArray(res.profiles)) {
        setProviderProfiles({
          profiles: res.profiles,
          active: res.active || { llm: null, image: null, voice: null, embeddings: null },
          templates: res.templates || [],
        })
      }
    }).catch(() => {})
  }

  const applyReturnedSettings = (res) => {
    if (res?.llm) {
      setLlmApiKeyMasked(res.llm.api_key || null)
      setLlmForm((prev) => ({
        ...prev,
        ...res.llm,
        api_key: '',
        context_size: Math.min(res.llm.context_size_max ?? contextSizeMax, res.llm.context_size),
      }))
    }
    if (res?.image) {
      setImageApiKeyMasked(res.image.openai_api_key || null)
      setImageForm((prev) => ({ ...prev, ...res.image, openai_api_key: '' }))
    }
    if (res?.voice) {
      setVoiceSettings((prev) => ({ ...prev, ...res.voice }))
      setVoiceForm((prev) => ({
        ...prev,
        ...res.voice,
        voices: res.voice.voices || prev.voices,
        api_key: '',
      }))
    }
    if (res?.embeddings) {
      setEmbeddingsApiKeyMasked(res.embeddings.api_key || null)
      setEmbeddingsForm((prev) => ({ ...prev, ...res.embeddings, api_key: '' }))
    }
  }

  const handleActivateProfile = async (profileId, kinds = null) => {
    setActivatingProfileId(profileId)
    try {
      const res = await api.activateProviderProfile(profileId, kinds)
      applyReturnedSettings(res)
      setProviderProfiles((prev) => ({
        ...prev,
        profiles: res.profiles || prev.profiles,
        active: res.active || prev.active,
      }))
      const profName = (res.profiles || providerProfiles.profiles).find((p) => p.id === profileId)?.name || profileId
      const labelMap = { llm: 'LLM', image: 'Imagem', voice: 'Voz', embeddings: 'Embeddings' }
      const applied = (res.activated || []).map((k) => labelMap[k] || k).join(', ')
      toast(`Perfil "${profName}" ativado em: ${applied}.`, 'ok')
    } catch (e) {
      toast('Falha ao ativar perfil: ' + e.message)
    } finally {
      setActivatingProfileId(null)
    }
  }

  const handleCreateOrUpdateProfile = async (profileId, payload) => {
    try {
      const res = profileId
        ? await api.updateProviderProfile(profileId, payload)
        : await api.createProviderProfile(payload)
      setProviderProfiles({
        profiles: res.profiles || [],
        active: res.active || { llm: null, image: null, voice: null, embeddings: null },
        templates: res.templates || providerProfiles.templates,
      })
      if (Array.isArray(res.synced) && res.synced.length > 0) {
        const [llm, img, vce, emb] = await Promise.all([
          res.synced.includes('llm') ? api.getLlmSettings().catch(() => null) : null,
          res.synced.includes('image') ? api.getImageSettings().catch(() => null) : null,
          res.synced.includes('voice') ? api.getVoiceSettings().catch(() => null) : null,
          res.synced.includes('embeddings') ? api.getEmbeddingsSettings().catch(() => null) : null,
        ])
        applyReturnedSettings({ llm, image: img, voice: vce, embeddings: emb })
      }
      toast(
        profileId
          ? `Perfil "${res.profile?.name}" atualizado.${res.synced?.length ? ' Configurações ativas sincronizadas.' : ''}`
          : `Perfil "${res.profile?.name}" criado.`,
        'ok',
      )
    } catch (e) {
      toast('Falha ao salvar perfil: ' + e.message)
      throw e
    }
  }

  const handleDeleteProfile = async (prof) => {
    try {
      const res = await api.deleteProviderProfile(prof.id)
      setProviderProfiles({
        profiles: res.profiles || [],
        active: res.active || { llm: null, image: null, voice: null, embeddings: null },
        templates: res.templates || providerProfiles.templates,
      })
      toast(`Perfil "${prof.name}" removido.`, 'ok')
    } catch (e) {
      toast('Falha ao remover perfil: ' + e.message)
    }
  }

  const handleCaptureCurrentProfile = async (name, kinds = null) => {
    try {
      const res = await api.captureCurrentProfile({ name, kinds, activate: true })
      setProviderProfiles({
        profiles: res.profiles || [],
        active: res.active || { llm: null, image: null, voice: null, embeddings: null },
        templates: res.templates || providerProfiles.templates,
      })
      toast(`Configuração atual salva no perfil "${res.profile?.name}".`, 'ok')
    } catch (e) {
      toast('Falha ao capturar a configuração atual: ' + e.message)
      throw e
    }
  }

  const handleQuickSaveTabProfile = async (kind, name) => {
    try {
      const payload = {
        name,
        provider_id: 'custom',
        capabilities: [kind],
        sync_active: false,
      }
      if (kind === 'llm') {
        payload.base_url = llmForm.base_url.trim()
        if (llmForm.api_key.trim()) payload.api_key = llmForm.api_key.trim()
        else payload.inherit_key_from = 'llm'
        payload.llm = { model_alias: llmForm.model_alias.trim() || 'auto' }
      } else if (kind === 'image') {
        const prov = imageForm.provider || 'openai_compatible'
        if (prov === 'comfyui') {
          payload.base_url = imageForm.comfyui_base_url.trim()
          payload.image = { provider: 'comfyui' }
        } else if (prov === 'sdwebui') {
          payload.base_url = imageForm.sdwebui_base_url.trim()
          payload.image = { provider: 'sdwebui', sd_model_checkpoint: imageForm.sd_model_checkpoint.trim() }
        } else {
          payload.base_url = imageForm.openai_base_url.trim()
          if (imageForm.openai_api_key.trim()) payload.api_key = imageForm.openai_api_key.trim()
          else payload.inherit_key_from = 'image'
          payload.image = {
            provider: 'openai_compatible',
            model: imageForm.openai_model.trim(),
            size: imageForm.openai_size.trim() || '1024x1024',
          }
        }
      } else if (kind === 'voice') {
        payload.base_url = voiceForm.base_url.trim()
        if (voiceForm.api_key.trim()) payload.api_key = voiceForm.api_key.trim()
        else payload.inherit_key_from = 'voice'
        payload.voice = {
          tts_model: voiceForm.tts_model.trim(),
          stt_model: voiceForm.stt_model.trim(),
          narrator_voice: voiceForm.narrator_voice.trim(),
          voices: voiceForm.voices || [],
        }
      } else if (kind === 'embeddings') {
        payload.base_url = embeddingsForm.base_url.trim()
        if (embeddingsForm.api_key.trim()) payload.api_key = embeddingsForm.api_key.trim()
        else payload.inherit_key_from = 'embeddings'
        payload.embeddings = { model: embeddingsForm.model.trim() }
      }

      const created = await api.createProviderProfile(payload)
      if (created?.profile?.id) {
        await handleActivateProfile(created.profile.id, [kind])
      } else {
        refreshProfiles()
      }
    } catch (e) {
      toast('Falha ao salvar perfil: ' + e.message)
      throw e
    }
  }

  // Save current active tab settings
  const handleSave = async () => {
    setSaving(true)
    try {
      if (activeTab === 'llm') {
        const payload = {
          ...llmForm,
          context_size: Math.min(contextSizeMax, Number(llmForm.context_size) || 65536),
          max_tokens: Number(llmForm.max_tokens),
          temperature: Number(llmForm.temperature),
          top_p: Number(llmForm.top_p),
          min_p: Number(llmForm.min_p),
          repetition_penalty: Number(llmForm.repetition_penalty),
          presence_penalty: Number(llmForm.presence_penalty),
          frequency_penalty: Number(llmForm.frequency_penalty),
          dry_multiplier: Number(llmForm.dry_multiplier),
          dry_base: Number(llmForm.dry_base),
          dry_allowed_length: Number(llmForm.dry_allowed_length),
          dry_penalty_last_n: Number(llmForm.dry_penalty_last_n),
          retry_temperature_step: Number(llmForm.retry_temperature_step),
          max_retry_temperature: Number(llmForm.max_retry_temperature),
          timeout_seconds: Number(llmForm.timeout_seconds),
        }
        if (!llmForm.api_key) delete payload.api_key
        const updated = await api.putLlmSettings(payload)
        setLlmApiKeyMasked(updated.api_key || null)
        setLlmForm((prev) => ({
          ...prev,
          ...updated,
          api_key: '',
          context_size: Math.min(updated.context_size_max ?? contextSizeMax, updated.context_size),
        }))
        refreshProfiles()
        toast('Configurações do modelo salvas.', 'ok')
      } else if (activeTab === 'image') {
        const payload = {
          enabled: imageForm.enabled,
          provider: imageForm.provider,
          sdwebui_base_url: imageForm.sdwebui_base_url,
          sdwebui_steps: Number(imageForm.sdwebui_steps),
          sdwebui_width: Number(imageForm.sdwebui_width),
          sdwebui_height: Number(imageForm.sdwebui_height),
          comfyui_base_url: imageForm.comfyui_base_url,
          negative_prompt: imageForm.negative_prompt,
          style_suffix: imageForm.style_suffix,
          openai_base_url: imageForm.openai_base_url,
          openai_model: imageForm.openai_model,
          openai_size: imageForm.openai_size,
          seed: imageForm.seed === '' || imageForm.seed == null ? null : Number(imageForm.seed),
          variation: Number(imageForm.variation),
          timeout_seconds: Number(imageForm.timeout_seconds),
          cfg_scale: Number(imageForm.cfg_scale),
          sampler_name: imageForm.sampler_name,
          scheduler: imageForm.scheduler,
          denoising_strength: Number(imageForm.denoising_strength),
          sd_model_checkpoint: imageForm.sd_model_checkpoint,
          comfyui_steps: Number(imageForm.comfyui_steps),
          comfyui_width: Number(imageForm.comfyui_width),
          comfyui_height: Number(imageForm.comfyui_height),
          ...imageEnginePayload(imageForm),
        }
        if (imageForm.openai_api_key) payload.openai_api_key = imageForm.openai_api_key
        const updated = await api.putImageSettings(payload)
        setImageApiKeyMasked(updated.openai_api_key || null)
        setImageForm((prev) => ({ ...prev, ...updated, openai_api_key: '' }))
        refreshProfiles()
        toast('Configurações de imagem salvas.', 'ok')
      } else if (activeTab === 'voice') {
        const payload = {
          enabled: voiceForm.enabled,
          base_url: voiceForm.base_url,
          tts_model: voiceForm.tts_model,
          stt_model: voiceForm.stt_model,
          narrator_voice: voiceForm.narrator_voice,
          voices: voiceForm.voices,
          timeout_seconds: Number(voiceForm.timeout_seconds),
        }
        if (voiceForm.api_key) payload.api_key = voiceForm.api_key
        const updated = await api.putVoiceSettings(payload)
        setVoiceSettings((prev) => ({ ...prev, ...updated }))
        setVoiceForm((prev) => ({ ...prev, ...updated, api_key: '' }))
        refreshProfiles()
        toast('Configurações de voz salvas.', 'ok')
      } else if (activeTab === 'memory') {
        const embPayload = {
          enabled: embeddingsForm.enabled,
          base_url: embeddingsForm.base_url,
          model: embeddingsForm.model,
          timeout_seconds: Number(embeddingsForm.timeout_seconds),
        }
        if (embeddingsForm.api_key) embPayload.api_key = embeddingsForm.api_key
        const [updatedEmb] = await Promise.all([
          api.putEmbeddingsSettings(embPayload),
          api.putScriptingSettings(scriptingForm),
        ])
        if (updatedEmb) {
          setEmbeddingsApiKeyMasked(updatedEmb.api_key || null)
          setEmbeddingsForm((prev) => ({ ...prev, ...updatedEmb, api_key: '' }))
        }
        refreshProfiles()
        toast('Configurações de memória salvas.', 'ok')
      } else if (activeTab === 'runtime') {
        if (!runtimeLoaded) {
          toast('Configuração de runtime não carregada; nada foi salvo.')
        } else {
          const sent = runtimePayload(runtimeForm)
          const modelsChanged = JSON.stringify(sent.models) !== JSON.stringify(runtimePayload(runtimeSaved).models)
          const updated = await api.putRuntimeSettings(sent)
          const before = runtimePayload(runtimeSaved).models
          if (sent.models.image !== before.image || sent.models.video !== before.video) {
            // O servidor passa a pintar pelo ComfyUI quando o modelo muda aqui.
            setImageForm((prev) => ({ ...prev, provider: 'comfyui' }))
          }
          const form = configFromRuntimeResponse(sent, updated)
          setRuntimeForm(form)
          setRuntimeSaved(normalizeRuntimeConfig(form))
          if (updated && typeof updated === 'object') {
            if ('catalog' in updated) setRuntimeCatalog(extractCatalog(updated))
            if ('hardware' in updated || 'local_hardware' in updated) {
              setRuntimeHardware(extractHardware(updated))
            }
            if (
              'registration' in updated
              || 'last_registration' in updated
              || 'colab_registration' in updated
            ) {
              setRuntimeRegistration(extractRegistration(updated))
            }
          }
          toast(
            modelsChanged && !isAllLocalRuntime(form)
              ? 'Salvo. Gere o notebook de novo para o Colab baixar o modelo novo.'
              : 'Configurações de runtime salvas.',
            'ok',
          )
        }
      }
    } catch (e) {
      toast('Falha ao salvar: ' + e.message)
    } finally {
      setSaving(false)
    }
  }

  const clearLlmKey = async () => {
    try {
      const updated = await api.putLlmSettings({ api_key: '' })
      setLlmApiKeyMasked(updated.api_key || null)
      setLlmForm((prev) => ({ ...prev, api_key: '' }))
      toast('Chave da API do LLM removida.', 'ok')
    } catch (e) {
      toast('Falha ao remover a chave: ' + e.message)
    }
  }

  const clearImageKey = async () => {
    try {
      const updated = await api.putImageSettings({ openai_api_key: '' })
      setImageApiKeyMasked(updated.openai_api_key || null)
      setImageForm((prev) => ({ ...prev, openai_api_key: '' }))
      toast('Chave da API de imagem removida.', 'ok')
    } catch (e) {
      toast('Falha ao remover a chave: ' + e.message)
    }
  }

  const clearVoiceKey = async () => {
    try {
      const updated = await api.putVoiceSettings({ api_key: '' })
      setVoiceSettings((prev) => ({ ...prev, ...updated }))
      setVoiceForm((prev) => ({ ...prev, api_key: '' }))
      toast('Chave da API de voz removida.', 'ok')
    } catch (e) {
      toast('Falha ao remover a chave: ' + e.message)
    }
  }

  const clearEmbeddingsKey = async () => {
    try {
      const updated = await api.putEmbeddingsSettings({ api_key: '' })
      setEmbeddingsApiKeyMasked(updated.api_key || null)
      setEmbeddingsForm((prev) => ({ ...prev, api_key: '' }))
      toast('Chave da API de embeddings removida.', 'ok')
    } catch (e) {
      toast('Falha ao remover a chave: ' + e.message)
    }
  }

  // Voice Preview test
  const handlePreviewVoice = async (voiceKey) => {
    setPreviewingVoice(voiceKey)
    try {
      const sampleText = `Olá, aventureiro! Esta é a prévia da voz ${voiceKey}. Pronto para explorar?`
      const blob = await api.voice.tts(sampleText, voiceKey)
      const audioUrl = URL.createObjectURL(blob)
      const audio = new Audio(audioUrl)
      audio.onended = () => {
        setPreviewingVoice(null)
        URL.revokeObjectURL(audioUrl)
      }
      audio.onerror = () => {
        setPreviewingVoice(null)
        URL.revokeObjectURL(audioUrl)
        toast('Não foi possível ouvir a prévia da voz.')
      }
      await audio.play()
    } catch (e) {
      setPreviewingVoice(null)
      toast('Erro na prévia da voz: ' + e.message)
    }
  }

  const runtimeDirty = JSON.stringify(runtimeForm) !== JSON.stringify(runtimeSaved)

  const refreshRuntimeStatus = async () => {
    try {
      setRuntimeRegistration(extractRegistration(await api.getRuntimeSettings()))
    } catch {
      // a próxima conferência tenta de novo
    }
  }

  const handleLlmContext = async (value) => {
    try {
      const updated = await api.putLlmSettings({ context_size: value })
      setLlmForm((prev) => ({ ...prev, context_size: updated.context_size }))
      toast('Contexto do narrador salvo.', 'ok')
    } catch (e) {
      toast('Não consegui salvar o contexto: ' + e.message)
    }
  }

  const useComfyForImages = async () => {
    try {
      const saved = await api.putImageSettings({ provider: 'comfyui' })
      setImageForm((prev) => ({ ...prev, ...saved, provider: 'comfyui', openai_api_key: '' }))
      toast('As imagens agora saem pelo ComfyUI.', 'ok')
    } catch (e) {
      toast('Não consegui trocar o provedor: ' + e.message)
    }
  }

  // Biblioteca mudou: recarrega o catálogo e marca o modelo no formulário.
  // Quando a edição foi no modelo em uso, o servidor já a aplicou.
  const handleLibraryChange = async (kind, id) => {
    const data = await api.getRuntimeSettings()
    const server = normalizeRuntimeConfig(data)
    setRuntimeCatalog(extractCatalog(data))
    setRuntimeRegistration(extractRegistration(data))
    setRuntimeSaved((prev) => ({ ...prev, models: server.models }))
    setRuntimeForm((prev) => ({
      ...prev,
      models: { ...prev.models, [kind]: id || server.models[kind] },
    }))
  }

  const handleDownloadNotebook = async () => {
    if (!runtimeLoaded || isAllLocalRuntime(runtimeForm)) return
    if (runtimeDirty) {
      toast('Salve a configuração antes de gerar o notebook.')
      return
    }
    setDownloadingNotebook(true)
    try {
      const blob = await api.downloadRuntimeNotebook()
      if (!blob || blob.size === 0) {
        toast('O notebook veio vazio.')
        return
      }
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'aidungeon-runtime.ipynb'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
      toast('Notebook gerado a partir da configuração salva.', 'ok')
    } catch (e) {
      toast('Falha ao gerar o notebook: ' + e.message)
    } finally {
      setDownloadingNotebook(false)
    }
  }

  const inputCls =
    'w-full rounded-xl border border-subtle bg-surface px-3 py-2 text-xs text-primary outline-none focus:border-accent-pri transition'
  const labelCls = 'mb-1 block text-xs font-semibold uppercase tracking-wider text-muted'

  return (
    <div className="flex h-full flex-col bg-canvas text-primary">
      {/* Top Header */}
      <header className="flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-2 border-b border-subtle bg-surface px-3 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] sm:flex-nowrap sm:px-6">
        <div className="flex items-center gap-3">
          <button
            onClick={() => navigate(-1)}
            aria-label="Voltar"
            className="rounded-xl border border-subtle p-2 text-secondary hover:text-primary hover:bg-elevated transition"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div>
            <h1 className="text-base font-bold tracking-tight text-primary flex items-center gap-2">
              <Sliders className="w-4 h-4 text-accent-pri" />
              <span>Configurações</span>
            </h1>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <NotificationBell className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-subtle text-secondary transition hover:bg-elevated hover:text-primary" />
          <button
            onClick={() => setShowReaderModal(true)}
            title="Preferências de leitura e tema"
            className="flex items-center gap-1.5 rounded-xl border border-subtle bg-elevated px-3 py-1.5 text-xs text-secondary hover:text-primary transition"
          >
            <BookOpen className="w-3.5 h-3.5 text-accent-pri" />
            <span className="hidden sm:inline">Tema / tipografia</span>
          </button>

          {activeTab !== 'profiles' && activeTab !== 'game' && (
            <button
              onClick={handleSave}
              disabled={saving || loading || (activeTab === 'runtime' && !runtimeLoaded)}
              className="flex items-center gap-1.5 rounded-xl bg-accent-pri px-4 py-1.5 text-xs font-semibold text-canvas shadow hover:bg-accent-hov transition disabled:opacity-50"
            >
              <Save className="w-3.5 h-3.5" />
              <span>{saving ? 'Salvando…' : 'Salvar'}</span>
            </button>
          )}
        </div>
      </header>

      {/* Main Content Area */}
      <div className="flex flex-1 overflow-hidden flex-col md:flex-row">
        {/* Sidebar Tabs */}
        <nav className="flex w-full shrink-0 snap-x snap-mandatory scroll-px-2 gap-1 overflow-x-auto border-b border-subtle bg-surface/50 p-2 sm:p-3 md:w-64 md:flex-col md:overflow-x-visible md:border-b-0 md:border-r">
          {TABS.map((tab) => {
            const Icon = tab.icon
            const active = activeTab === tab.id
            return (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`flex min-h-11 shrink-0 snap-start items-center gap-2.5 whitespace-nowrap rounded-xl px-3 py-2.5 text-left text-xs font-medium transition ${
                  active
                    ? 'bg-accent-pri text-canvas font-semibold shadow-sm'
                    : 'text-secondary hover:text-primary hover:bg-elevated/60'
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>{tab.label}</span>
              </button>
            )
          })}
        </nav>

        {/* Tab Body */}
        <main className="min-w-0 w-full max-w-4xl flex-1 overflow-y-auto p-4 pb-[max(1rem,env(safe-area-inset-bottom))] sm:p-6">
          {loading ? (
            <div className="flex h-64 items-center justify-center text-xs text-muted">
              Carregando configurações…
            </div>
          ) : (
            <ErrorBoundary key={activeTab}>
              {/* TAB 0: Provider Profiles & Shared APIs */}
              {activeTab === 'profiles' && (
                <ProviderProfilesTab
                  profiles={providerProfiles.profiles}
                  active={providerProfiles.active}
                  templates={providerProfiles.templates}
                  activatingId={activatingProfileId}
                  onCreateOrUpdate={handleCreateOrUpdateProfile}
                  onDelete={handleDeleteProfile}
                  onActivate={handleActivateProfile}
                  onCaptureCurrent={handleCaptureCurrentProfile}
                  inputCls={inputCls}
                  labelCls={labelCls}
                />
              )}
              {activeTab === 'profiles' && <ApiKeysPanel />}

              {/* TAB 1: LLM & Samplers */}
              {activeTab === 'llm' && (
                <div className="space-y-6">
                  <div className="border-b border-subtle pb-3 flex items-center justify-between">
                    <div>
                      <h2 className="text-sm font-bold uppercase tracking-wider text-primary">
                        Modelo e amostragem
                      </h2>
                      <p className="text-xs text-secondary mt-0.5">
                        Servidor do modelo, orçamento de contexto e parâmetros da geração.
                      </p>
                    </div>
                    {llmHealth && (
                      <span className="flex items-center gap-1 rounded-full bg-accent-950/60 border border-accent-800 px-2.5 py-1 text-[11px] font-mono text-accent-pri">
                        <span className="w-1.5 h-1.5 rounded-full bg-accent-500 animate-pulse" />
                        {llmHealth.status === 'ok' ? 'Online' : 'Aviso'}
                      </span>
                    )}
                  </div>

                  <HealthCheck service="llm" />

                  <ProfileQuickBar
                    kind="llm"
                    profiles={providerProfiles.profiles}
                    activeProfileId={providerProfiles.active?.llm || null}
                    activatingId={activatingProfileId}
                    onActivate={handleActivateProfile}
                    onQuickSaveCurrent={(name) => handleQuickSaveTabProfile('llm', name)}
                    onManageProfiles={() => setActiveTab('profiles')}
                  />

                  {/* Server Connection */}
                  <div className="rounded-2xl border border-subtle bg-surface p-4 space-y-4">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
                      Endpoint e modelo
                    </h3>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <SettingField label="URL base" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={llmForm.base_url}
                          onChange={(e) => setLlmForm({ ...llmForm, base_url: e.target.value })}
                          placeholder="http://127.0.0.1:1234/v1"
                          className={inputCls}
                        />
                      </SettingField>
                      <SettingField label="Apelido do modelo" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={llmForm.model_alias}
                          onChange={(e) => setLlmForm({ ...llmForm, model_alias: e.target.value })}
                          placeholder="auto (ou o nome exato do modelo)"
                          className={inputCls}
                        />
                      </SettingField>
                    </div>

                    <div className="flex flex-col sm:flex-row sm:items-end gap-3">
                      <SettingField
                        label="Chave da API (opcional / oculta)"
                        labelClassName={labelCls}
                        className="flex-1"
                      >
                        <input
                          type="password"
                          autoComplete="new-password"
                          value={llmForm.api_key || ''}
                          onChange={(e) => setLlmForm({ ...llmForm, api_key: e.target.value })}
                          placeholder={
                            llmApiKeyMasked
                              ? `Atual: ${llmApiKeyMasked} (em branco mantém)`
                              : 'Deixe em branco para usar a chave atual ou o .env'
                          }
                          className={inputCls}
                        />
                      </SettingField>
                      {llmApiKeyMasked && (
                        <button
                          type="button"
                          onClick={clearLlmKey}
                          className="shrink-0 rounded-lg border border-danger-900 px-3 py-2 text-xs text-danger-400 hover:bg-danger-950"
                        >
                          Remover chave
                        </button>
                      )}
                    </div>

                    <ProviderModelPicker
                      kind="llm"
                      profileId={providerProfiles.active?.llm || null}
                      presets={providerPresets.llm || []}
                      baseUrl={llmForm.base_url}
                      apiKey={llmForm.api_key}
                      selectedModel={llmForm.model_alias}
                      onSelectPreset={(preset) =>
                        setLlmForm((prev) => ({
                          ...prev,
                          base_url: preset.base_url,
                          model_alias: preset.default_model || prev.model_alias,
                        }))
                      }
                      onSelectModel={(modelId) => {
                        setLlmForm((prev) => ({ ...prev, model_alias: modelId }))
                        toast(`Modelo LLM selecionado: ${modelId}. Clique em Salvar para aplicar.`, 'ok')
                      }}
                      title="Provedores e modelos LLM"
                      subtitle="Escolha um provedor (OpenRouter, OpenAI, Groq, Together, DeepSeek, Mistral, xAI, Gemini, Ollama ou local), puxe a lista de modelos da API e pesquise."
                    />
                  </div>

                  {/* Context Size & Long-Horizon Durability */}
                  <div className="rounded-2xl border border-subtle bg-surface p-4 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
                          Janela de contexto (até {contextSizeMax.toLocaleString()} tokens)
                        </h3>
                        <p className="text-[11px] text-secondary mt-0.5">
                          A escala do cânone e a âncora de continuidade mantêm campanhas longas coerentes.
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {contextPresets.map((preset) => (
                          <button
                            key={preset.val}
                            type="button"
                            onClick={() => setLlmForm({ ...llmForm, context_size: preset.val })}
                            className={`rounded-lg px-2 py-1 text-[10px] font-mono transition ${
                              llmForm.context_size === preset.val
                                ? 'bg-accent-pri text-canvas font-bold'
                                : 'border border-subtle bg-elevated text-secondary hover:text-primary'
                            }`}
                          >
                            {preset.label}
                          </button>
                        ))}
                        <span className="ml-1 font-mono text-xs font-bold text-accent-pri">
                          {llmForm.context_size.toLocaleString()} tk
                        </span>
                      </div>
                    </div>

                    <div>
                      <input
                        type="range"
                        aria-label="Tamanho da janela de contexto"
                        min="4096"
                        max={contextSizeMax}
                        step="4096"
                        value={llmForm.context_size}
                        onChange={(e) =>
                          setLlmForm({ ...llmForm, context_size: Math.min(contextSizeMax, Number(e.target.value)) })
                        }
                        className="w-full accent-accent-500 h-1.5 bg-elevated rounded-lg appearance-none cursor-pointer"
                      />
                      <div className="flex justify-between text-[10px] text-muted font-mono mt-1">
                        <span>4.096 mín.</span>
                        <span>65.536 (padrão 64k)</span>
                        <span className="font-semibold text-accent-pri">{contextSizeMax.toLocaleString()} máx. por slot</span>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-2">
                      <SettingField label="Tempo limite (segundos)" labelClassName={labelCls}>
                        <input
                          type="number"
                          min="10"
                          max="600"
                          value={llmForm.timeout_seconds}
                          onChange={(e) => setLlmForm({ ...llmForm, timeout_seconds: Number(e.target.value) })}
                          className={inputCls}
                        />
                      </SettingField>
                      <div className="flex flex-col justify-end gap-2 pb-1">
                        <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                          <input
                            type="checkbox"
                            checked={llmForm.streaming}
                            onChange={(e) => setLlmForm({ ...llmForm, streaming: e.target.checked })}
                            className="accent-accent-600 rounded"
                          />
                          <span>Transmitir tokens</span>
                        </label>
                        <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                          <input
                            type="checkbox"
                            checked={llmForm.disable_thinking}
                            onChange={(e) => setLlmForm({ ...llmForm, disable_thinking: e.target.checked })}
                            className="accent-accent-600 rounded"
                          />
                          <span>
                            Desligar o raciocínio (Qwen3)
                            <span className="block text-xs text-muted">Desmarcado: só a narração pensa antes de escrever, ~15–20 s a mais por turno.</span>
                          </span>
                        </label>
                        <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                          <input
                            type="checkbox"
                            checked={llmForm.allow_vision_fallback}
                            onChange={(e) => setLlmForm({ ...llmForm, allow_vision_fallback: e.target.checked })}
                          />
                          Usar outro perfil de IA para ler imagens se o modelo escolhido falhar
                        </label>
                      </div>
                    </div>
                  </div>

                  {/* Samplers & Penalties */}
                  <section className="rounded-2xl border border-subtle bg-surface p-4" aria-labelledby="llm-sampling-title">
                    <h3 id="llm-sampling-title" className="mb-4 text-xs font-semibold uppercase tracking-wider text-muted">
                      Amostragem e penalidades
                    </h3>
                    <LlmSamplingControls form={llmForm} onChange={setLlmForm} inputCls={inputCls} labelCls={labelCls} />
                  </section>
                </div>
              )}

              {/* TAB 2: Image Generation */}
              {activeTab === 'image' && (
                <div className="space-y-6">
                  <div className="border-b border-subtle pb-3">
                    <h2 className="text-sm font-bold uppercase tracking-wider text-primary">
                      Geração de imagem
                    </h2>
                    <p className="text-xs text-secondary mt-0.5">
                      FineView Qwen Image 2.1 no ComfyUI, SDXL WebUI ou um endpoint compatível com OpenAI, para pinturas de cena e retratos.
                    </p>
                  </div>

                  <HealthCheck service="image" />

                  <ProfileQuickBar
                    kind="image"
                    profiles={providerProfiles.profiles}
                    activeProfileId={providerProfiles.active?.image || null}
                    activatingId={activatingProfileId}
                    onActivate={handleActivateProfile}
                    onQuickSaveCurrent={(name) => handleQuickSaveTabProfile('image', name)}
                    onManageProfiles={() => setActiveTab('profiles')}
                  />

                  <div className="rounded-2xl border border-subtle bg-surface p-4 space-y-4">
                    <div className="flex items-center justify-between">
                      <label className="flex items-center gap-2 text-xs font-semibold text-primary cursor-pointer">
                        <input
                          type="checkbox"
                          checked={imageForm.enabled}
                          onChange={(e) => setImageForm({ ...imageForm, enabled: e.target.checked })}
                          className="accent-accent-600 rounded"
                        />
                        <span>Ativar geração de imagem (cena e retratos)</span>
                      </label>

                      <div className="flex rounded-lg border border-subtle overflow-hidden p-0.5 bg-elevated" role="group" aria-label="Provedor de imagem">
                        <button
                          type="button"
                          onClick={() => setImageForm({ ...imageForm, provider: 'sdwebui' })}
                          aria-pressed={imageForm.provider === 'sdwebui'}
                          className={`px-3 py-1 text-xs font-medium rounded-md transition ${
                            imageForm.provider === 'sdwebui' ? 'bg-surface text-primary shadow font-semibold' : 'text-secondary'
                          }`}
                        >
                          SD WebUI (Local)
                        </button>
                        <button
                          type="button"
                          onClick={() => setImageForm({ ...imageForm, provider: 'comfyui' })}
                          className={`px-3 py-1 text-xs font-medium rounded-md transition ${
                            imageForm.provider === 'comfyui' ? 'bg-surface text-primary shadow font-semibold' : 'text-secondary'
                          }`}
                        >
                          ComfyUI (FineView)
                        </button>
                        <button
                          type="button"
                          onClick={() => setImageForm({ ...imageForm, provider: 'openai_compatible' })}
                          aria-pressed={imageForm.provider === 'openai_compatible'}
                          className={`px-3 py-1 text-xs font-medium rounded-md transition ${
                            imageForm.provider === 'openai_compatible' ? 'bg-surface text-primary shadow font-semibold' : 'text-secondary'
                          }`}
                        >
                          Compatível com OpenAI
                        </button>
                      </div>
                    </div>

                    {imageForm.provider === 'sdwebui' ? (
                      <div className="space-y-4 pt-2">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <SettingField label="URL base do SD WebUI" labelClassName={labelCls}>
                            <input
                              type="text"
                              value={imageForm.sdwebui_base_url}
                              onChange={(e) => setImageForm({ ...imageForm, sdwebui_base_url: e.target.value })}
                              placeholder="http://127.0.0.1:7860"
                              className={inputCls}
                            />
                          </SettingField>
                          <SettingField label="Passos de inferência (20 recomendados)" labelClassName={labelCls}>
                            <input
                              type="number"
                              min="1"
                              max="150"
                              step="1"
                              value={imageForm.sdwebui_steps}
                              onChange={(e) => setImageForm({ ...imageForm, sdwebui_steps: e.target.value })}
                              className={inputCls}
                            />
                          </SettingField>
                        </div>

                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <SettingField label="Largura (1024)" labelClassName={labelCls}>
                            <input
                              type="number"
                              min="64"
                              max="4096"
                              step="64"
                              value={imageForm.sdwebui_width}
                              onChange={(e) => setImageForm({ ...imageForm, sdwebui_width: e.target.value })}
                              className={inputCls}
                            />
                          </SettingField>
                          <SettingField label="Altura (1024)" labelClassName={labelCls}>
                            <input
                              type="number"
                              min="64"
                              max="4096"
                              step="64"
                              value={imageForm.sdwebui_height}
                              onChange={(e) => setImageForm({ ...imageForm, sdwebui_height: e.target.value })}
                              className={inputCls}
                            />
                          </SettingField>
                        </div>

                        <SettingField label="Prompt negativo padrão" labelClassName={labelCls}>
                          <textarea
                            rows={3}
                            value={imageForm.negative_prompt}
                            onChange={(e) => setImageForm({ ...imageForm, negative_prompt: e.target.value })}
                            placeholder="text, watermark, signature, low quality, deformed, blurry..."
                            className={inputCls}
                          />
                        </SettingField>

                        <SettingField label="Sufixo de estilo" labelClassName={labelCls}>
                          <input
                            type="text"
                            value={imageForm.style_suffix || ''}
                            onChange={(e) => setImageForm({ ...imageForm, style_suffix: e.target.value })}
                            placeholder="ex.: pintura a óleo de fantasia sombria, luz cinematográfica"
                            className={inputCls}
                          />
                        </SettingField>

                        <ProviderModelPicker
                          kind="image"
                          provider="sdwebui"
                          baseUrl={imageForm.sdwebui_base_url}
                          selectedModel={imageForm.sd_model_checkpoint}
                          onSelectModel={(modelId) => {
                            setImageForm((prev) => ({ ...prev, sd_model_checkpoint: modelId }))
                            toast(`Checkpoint SD WebUI selecionado: ${modelId}. Clique em Salvar.`, 'ok')
                          }}
                          title="Checkpoints instalados no SD WebUI"
                          subtitle="Puxa e pesquisa os checkpoints diretamente de /sdapi/v1/sd-models."
                        />
                      </div>
                    ) : imageForm.provider === 'comfyui' ? (
                      <div className="space-y-4 pt-2">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <div>
                            <label className={labelCls}>URL base do ComfyUI</label>
                            <input
                              type="text"
                              value={imageForm.comfyui_base_url}
                              onChange={(e) => setImageForm({ ...imageForm, comfyui_base_url: e.target.value })}
                              placeholder="http://127.0.0.1:8188"
                              className={inputCls}
                            />
                          </div>
                        </div>

                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <div>
                            <label className={labelCls}>Largura (1024)</label>
                            <input
                              type="number"
                              value={imageForm.comfyui_width}
                              onChange={(e) => setImageForm({ ...imageForm, comfyui_width: Number(e.target.value) })}
                              className={inputCls}
                            />
                          </div>
                          <div>
                            <label className={labelCls}>Altura (1024)</label>
                            <input
                              type="number"
                              value={imageForm.comfyui_height}
                              onChange={(e) => setImageForm({ ...imageForm, comfyui_height: Number(e.target.value) })}
                              className={inputCls}
                            />
                          </div>
                        </div>

                        <ImageEngineFields
                          form={imageForm}
                          onChange={setImageForm}
                          inputCls={inputCls}
                          labelCls={labelCls}
                        />

                        <div>
                          <label className={labelCls}>Sufixo de estilo</label>
                          <input
                            type="text"
                            value={imageForm.style_suffix || ''}
                            onChange={(e) => setImageForm({ ...imageForm, style_suffix: e.target.value })}
                            placeholder="ex.: photorealistic photograph, natural skin texture"
                            className={inputCls}
                          />
                        </div>

                        <ProviderModelPicker
                          kind="image"
                          provider="comfyui"
                          baseUrl={imageForm.comfyui_base_url}
                          allowSelect={false}
                          title="Modelos instalados no ComfyUI"
                          subtitle="Consulta e pesquisa UNETs/checkpoints disponíveis no servidor ComfyUI via /object_info."
                        />

                        <p className="text-xs text-secondary">
                          Os nomes dos arquivos continuam nas configurações. Este formulário não pede o nome do arquivo.
                        </p>
                      </div>
                    ) : (
                      <div className="space-y-4 pt-2">
                        <SettingField label="Endpoint OpenAI" labelClassName={labelCls}>
                          <input
                            type="text"
                            value={imageForm.openai_base_url}
                            onChange={(e) => setImageForm({ ...imageForm, openai_base_url: e.target.value })}
                            placeholder="https://api.openai.com/v1"
                            className={inputCls}
                          />
                        </SettingField>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <SettingField label="Modelo" labelClassName={labelCls}>
                            <input
                              type="text"
                              value={imageForm.openai_model}
                              onChange={(e) => setImageForm({ ...imageForm, openai_model: e.target.value })}
                              placeholder="gpt-image-1 / dall-e-3"
                              className={inputCls}
                            />
                          </SettingField>
                          <SettingField label="Tamanho da imagem (largura x altura)" labelClassName={labelCls}>
                            <input
                              type="text"
                              value={imageForm.openai_size}
                              onChange={(e) => setImageForm({ ...imageForm, openai_size: e.target.value })}
                              placeholder="1024x1024"
                              className={inputCls}
                            />
                          </SettingField>
                        </div>
                        <div className="flex flex-col sm:flex-row sm:items-end gap-3">
                          <SettingField
                            label="Chave da API OpenAI"
                            labelClassName={labelCls}
                            className="flex-1"
                          >
                            <input
                              type="password"
                              autoComplete="new-password"
                              value={imageForm.openai_api_key}
                              onChange={(e) => setImageForm({ ...imageForm, openai_api_key: e.target.value })}
                              placeholder={
                                imageApiKeyMasked
                                  ? `Atual: ${imageApiKeyMasked} (em branco mantém)`
                                  : 'Em branco mantém a chave atual'
                              }
                              className={inputCls}
                            />
                          </SettingField>
                          {imageApiKeyMasked && (
                            <button
                              type="button"
                              onClick={clearImageKey}
                              className="shrink-0 rounded-lg border border-danger-900 px-3 py-2 text-xs text-danger-400 hover:bg-danger-950"
                            >
                              Remover chave
                            </button>
                          )}
                        </div>

                        <ProviderModelPicker
                          kind="image"
                          provider="openai_compatible"
                          profileId={providerProfiles.active?.image || null}
                          presets={providerPresets.image || []}
                          baseUrl={imageForm.openai_base_url}
                          apiKey={imageForm.openai_api_key}
                          selectedModel={imageForm.openai_model}
                          onSelectPreset={(preset) =>
                            setImageForm((prev) => ({
                              ...prev,
                              provider: 'openai_compatible',
                              openai_base_url: preset.base_url,
                              openai_model: preset.default_model || prev.openai_model,
                              openai_size: preset.default_size || prev.openai_size,
                            }))
                          }
                          onSelectModel={(modelId) => {
                            setImageForm((prev) => ({ ...prev, openai_model: modelId }))
                            toast(`Modelo de imagem selecionado: ${modelId}. Clique em Salvar.`, 'ok')
                          }}
                          title="Provedores e modelos de imagem (API)"
                          subtitle="Escolha OpenAI, Together AI (FLUX), xAI, Nebius, Fireworks ou endpoint compatível, puxe e pesquise os modelos."
                        />
                      </div>
                    )}

                    <ImageAdvancedControls
                      form={imageForm}
                      onChange={setImageForm}
                      inputCls={inputCls}
                      labelCls={labelCls}
                    />
                  </div>
                </div>
              )}

              {/* TAB 3: Voice & Speech */}
              {activeTab === 'voice' && (
                <div className="space-y-6">
                  <div className="border-b border-subtle pb-3">
                    <h2 className="text-sm font-bold uppercase tracking-wider text-primary">
                      Voz e fala
                    </h2>
                    <p className="text-xs text-secondary mt-0.5">
                      Narração (TTS) e transcrição (STT) local ou via APIs OpenAI-compatíveis.
                    </p>
                  </div>

                  <HealthCheck service="voice" />

                  <ProfileQuickBar
                    kind="voice"
                    profiles={providerProfiles.profiles}
                    activeProfileId={providerProfiles.active?.voice || null}
                    activatingId={activatingProfileId}
                    onActivate={handleActivateProfile}
                    onQuickSaveCurrent={(name) => handleQuickSaveTabProfile('voice', name)}
                    onManageProfiles={() => setActiveTab('profiles')}
                  />

                  <div className="rounded-2xl border border-subtle bg-surface p-4 space-y-4">
                    <label className="flex items-center gap-2 text-xs font-semibold text-primary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={voiceForm.enabled}
                        onChange={(e) => setVoiceForm({ ...voiceForm, enabled: e.target.checked })}
                        className="accent-accent-600 rounded"
                      />
                      <span>Ativar o motor de voz</span>
                    </label>

                    {voiceForm.serving && voiceForm.serving !== 'server' && (
                      <p role="status" className="rounded-xl border border-subtle bg-surface px-3 py-2 text-xs text-secondary">
                        Hoje a voz é atendida pelo servidor de voz do jogo ({voiceForm.serving === 'colab' ? 'no Colab' : 'nesta máquina'}), escolhido em Runtime e modelos. O endereço e os modelos abaixo são os do servidor configurado e voltam a valer quando você escolher ele lá.
                      </p>
                    )}

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <SettingField label="URL base do serviço de voz" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={voiceForm.base_url}
                          onChange={(e) => setVoiceForm({ ...voiceForm, base_url: e.target.value })}
                          placeholder="https://host/voice/v1"
                          className={inputCls}
                        />
                      </SettingField>
                      <SettingField label="Voz padrão do narrador" labelClassName={labelCls}>
                        <select
                          value={voiceForm.narrator_voice}
                          onChange={(e) => setVoiceForm({ ...voiceForm, narrator_voice: e.target.value })}
                          className={inputCls}
                        >
                          {voiceOptions.map((option) => (
                            <option key={option.value} value={option.value}>{option.label}</option>
                          ))}
                        </select>
                      </SettingField>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <SettingField label="Modelo de voz (TTS)" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={voiceForm.tts_model}
                          onChange={(e) => setVoiceForm({ ...voiceForm, tts_model: e.target.value })}
                          placeholder="omnivoice / gpt-4o-mini-tts"
                          className={inputCls}
                        />
                        <FastVoiceToggle
                          model={voiceForm.tts_model}
                          onChange={(tts_model) => setVoiceForm({ ...voiceForm, tts_model })}
                          className="mt-2"
                        />
                      </SettingField>
                      <SettingField label="Modelo de transcrição (STT)" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={voiceForm.stt_model}
                          onChange={(e) => setVoiceForm({ ...voiceForm, stt_model: e.target.value })}
                          placeholder="whisper-1"
                          className={inputCls}
                        />
                      </SettingField>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <SettingField label="Chave da API de voz (opcional / oculta)" labelClassName={labelCls}>
                        <input
                          type="password"
                          autoComplete="new-password"
                          value={voiceForm.api_key}
                          onChange={(e) => setVoiceForm({ ...voiceForm, api_key: e.target.value })}
                          placeholder={voiceSettings?.api_key ? `Atual: ${voiceSettings.api_key}` : 'Em branco mantém a chave atual'}
                          className={inputCls}
                        />
                      </SettingField>
                      <SettingField label="Tempo limite (segundos)" labelClassName={labelCls}>
                        <input
                          type="number"
                          min="1"
                          max="600"
                          step="1"
                          value={voiceForm.timeout_seconds}
                          onChange={(e) => setVoiceForm({ ...voiceForm, timeout_seconds: e.target.value })}
                          className={inputCls}
                        />
                      </SettingField>
                    </div>

                    <ProviderModelPicker
                      kind="voice"
                      profileId={providerProfiles.active?.voice || null}
                      presets={providerPresets.voice || []}
                      baseUrl={voiceForm.base_url}
                      apiKey={voiceForm.api_key}
                      selectedTtsModel={voiceForm.tts_model}
                      selectedSttModel={voiceForm.stt_model}
                      selectedVoice={voiceForm.narrator_voice}
                      onSelectPreset={(preset) =>
                        setVoiceForm((prev) => ({
                          ...prev,
                          base_url: preset.base_url,
                          tts_model: preset.default_tts_model || prev.tts_model,
                          stt_model: preset.default_stt_model || prev.stt_model,
                          voices: preset.default_voices?.length ? preset.default_voices : prev.voices,
                          narrator_voice:
                            preset.default_narrator_voice
                            || preset.default_voices?.[0]
                            || prev.narrator_voice,
                        }))
                      }
                      onSelectTtsModel={(modelId) => {
                        setVoiceForm((prev) => ({ ...prev, tts_model: modelId }))
                        toast(`Modelo TTS selecionado: ${modelId}. Clique em Salvar.`, 'ok')
                      }}
                      onSelectSttModel={(modelId) => {
                        setVoiceForm((prev) => ({ ...prev, stt_model: modelId }))
                        toast(`Modelo STT selecionado: ${modelId}. Clique em Salvar.`, 'ok')
                      }}
                      onApplyVoices={(discoveredVoices, chosenVoice) => {
                        setVoiceForm((prev) => ({
                          ...prev,
                          voices: discoveredVoices.length ? discoveredVoices : prev.voices,
                          narrator_voice: chosenVoice || discoveredVoices[0] || prev.narrator_voice,
                        }))
                        toast(`Voz selecionada: ${chosenVoice || discoveredVoices[0]}. Clique em Salvar.`, 'ok')
                      }}
                      title="Provedores e modelos de voz (TTS / STT)"
                      subtitle="Escolha Local (OmniVoice/Whisper), OpenAI Audio, Groq, DeepInfra, Kokoro ou Speaches, puxe modelos e vozes da API."
                    />

                    <div className="flex flex-wrap justify-end gap-2">
                      {voiceSettings?.api_key && (
                        <button type="button" onClick={clearVoiceKey} className="rounded-lg border border-danger-900 px-3 py-2 text-xs text-danger-400 hover:bg-danger-950">
                          Remover chave
                        </button>
                      )}
                      <button type="button" onClick={() => setCloneOpen(true)} className="rounded-lg border border-subtle px-3 py-2 text-xs text-secondary hover:text-primary">
                        Clonar ou gerenciar vozes
                      </button>
                    </div>

                    <div className="pt-3 border-t border-subtle">
                      <h3 className={labelCls}>Prévia das vozes</h3>
                      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2 mt-2">
                        {voiceOptions.map((option) => {
                          const voiceKey = option.value
                          const isPreviewing = previewingVoice === voiceKey
                          const isSelected = voiceForm.narrator_voice === voiceKey
                          return (
                            <div
                              key={voiceKey}
                              className={`flex flex-col items-center justify-center p-3 rounded-xl border transition ${
                                isSelected
                                  ? 'border-accent-pri bg-elevated ring-1 ring-accent-pri'
                                  : 'border-subtle bg-surface hover:bg-elevated/50'
                              }`}
                            >
                              <span className="max-w-full truncate text-xs font-bold text-primary" title={option.label}>{option.label}</span>
                              <button
                                type="button"
                                onClick={() => handlePreviewVoice(voiceKey)}
                                disabled={isPreviewing}
                                aria-label={`Ouvir prévia de ${option.label}`}
                                className="mt-2 flex items-center gap-1 rounded-lg bg-accent-pri/20 border border-accent-pri/40 px-2 py-1 text-[10px] font-semibold text-accent-pri hover:bg-accent-pri/30 transition disabled:opacity-50"
                              >
                                <Play className={`w-2.5 h-2.5 ${isPreviewing ? 'animate-spin' : ''}`} />
                                <span>{isPreviewing ? 'Reproduzindo…' : 'Ouvir'}</span>
                              </button>
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  </div>

                  {cloneOpen && (
                    <VoiceCloneModal
                      open
                      assign={{ kind: 'narrator' }}
                      onDeleted={(id) => {
                        setVoiceForm((current) => ({
                          ...current,
                          cloned: (current.cloned || []).filter((clone) => clone.id !== id),
                          narrator_voice: current.narrator_voice === id ? 'M1' : current.narrator_voice,
                        }))
                        setVoiceSettings((current) => ({
                          ...current,
                          cloned: (current?.cloned || []).filter((clone) => clone.id !== id),
                        }))
                      }}
                      onClose={(result) => {
                        setCloneOpen(false)
                        if (!result?.id) return
                        setVoiceForm((current) => ({
                          ...current,
                          narrator_voice: result.id,
                          cloned: (current.cloned || []).some((clone) => clone.id === result.id)
                            ? current.cloned
                            : [...(current.cloned || []), { id: result.id, name: result.name }],
                        }))
                      }}
                    />
                  )}
                </div>
              )}

              {/* TAB 4: Memory & Scripting */}
              {activeTab === 'memory' && (
                <div className="space-y-6">
                  <div className="border-b border-subtle pb-3">
                    <h2 className="text-sm font-bold uppercase tracking-wider text-primary">
                      Embeddings de memória e scripts isolados
                    </h2>
                    <p className="text-xs text-secondary mt-0.5">
                      Busca vetorial (local ou via API) e ganchos de script Python isolados.
                    </p>
                  </div>

                  <HealthCheck service="embeddings" />

                  <ProfileQuickBar
                    kind="embeddings"
                    profiles={providerProfiles.profiles}
                    activeProfileId={providerProfiles.active?.embeddings || null}
                    activatingId={activatingProfileId}
                    onActivate={handleActivateProfile}
                    onQuickSaveCurrent={(name) => handleQuickSaveTabProfile('embeddings', name)}
                    onManageProfiles={() => setActiveTab('profiles')}
                  />

                  {/* Embeddings Vector Engine */}
                  <div className="rounded-2xl border border-subtle bg-surface p-4 space-y-4">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
                      Embeddings semânticos (contexto por busca)
                    </h3>
                    <label className="flex items-center gap-2 text-xs font-semibold text-primary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={embeddingsForm.enabled}
                        onChange={(e) => setEmbeddingsForm({ ...embeddingsForm, enabled: e.target.checked })}
                        className="accent-accent-600 rounded"
                      />
                      <span>Ativar embeddings vetoriais</span>
                    </label>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <SettingField label="URL base dos embeddings" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={embeddingsForm.base_url}
                          onChange={(e) => setEmbeddingsForm({ ...embeddingsForm, base_url: e.target.value })}
                          placeholder="http://127.0.0.1:8081/v1"
                          className={inputCls}
                        />
                      </SettingField>
                      <SettingField label="Modelo de embedding" labelClassName={labelCls}>
                        <input
                          type="text"
                          value={embeddingsForm.model}
                          onChange={(e) => setEmbeddingsForm({ ...embeddingsForm, model: e.target.value })}
                          placeholder="Qwen3-Embedding-0.6B"
                          className={inputCls}
                        />
                      </SettingField>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      <div className="flex items-end gap-2">
                        <SettingField
                          label="Chave da API de embeddings (opcional / oculta)"
                          labelClassName={labelCls}
                          className="flex-1"
                        >
                          <input
                            type="password"
                            autoComplete="new-password"
                            value={embeddingsForm.api_key || ''}
                            onChange={(e) => setEmbeddingsForm({ ...embeddingsForm, api_key: e.target.value })}
                            placeholder={
                              embeddingsApiKeyMasked
                                ? `Atual: ${embeddingsApiKeyMasked} (em branco mantém)`
                                : 'Opcional (ou EMBEDDINGS_API_KEY no .env)'
                            }
                            className={inputCls}
                          />
                        </SettingField>
                        {embeddingsApiKeyMasked && (
                          <button
                            type="button"
                            onClick={clearEmbeddingsKey}
                            className="shrink-0 rounded-lg border border-danger-900 px-3 py-2 text-xs text-danger-400 hover:bg-danger-950"
                          >
                            Remover
                          </button>
                        )}
                      </div>
                      <SettingField label="Tempo limite (segundos)" labelClassName={labelCls}>
                        <input
                          type="number"
                          min="1"
                          max="600"
                          step="1"
                          value={embeddingsForm.timeout_seconds}
                          onChange={(e) =>
                            setEmbeddingsForm({ ...embeddingsForm, timeout_seconds: Number(e.target.value) })
                          }
                          className={inputCls}
                        />
                      </SettingField>
                    </div>

                    <ProviderModelPicker
                      kind="embeddings"
                      profileId={providerProfiles.active?.embeddings || null}
                      presets={providerPresets.embeddings || []}
                      baseUrl={embeddingsForm.base_url}
                      apiKey={embeddingsForm.api_key}
                      selectedModel={embeddingsForm.model}
                      onSelectPreset={(preset) =>
                        setEmbeddingsForm((prev) => ({
                          ...prev,
                          base_url: preset.base_url,
                          model: preset.default_model || prev.model,
                        }))
                      }
                      onSelectModel={(modelId) => {
                        setEmbeddingsForm((prev) => ({ ...prev, model: modelId }))
                        toast(`Modelo de embedding selecionado: ${modelId}. Clique em Salvar.`, 'ok')
                      }}
                      title="Provedores e modelos de embeddings"
                      subtitle="Escolha Local (llama-server), OpenAI, OpenRouter, Together, Fireworks, Mistral, Voyage, Jina ou Ollama, puxe e pesquise os modelos."
                    />
                  </div>

                  {/* Sandboxed Scripting Hooks */}
                  <div className="rounded-2xl border border-subtle bg-surface p-4 space-y-4">
                    <div>
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-muted flex items-center gap-2">
                        <Code2 className="w-4 h-4 text-accent-pri" />
                        <span>Ganchos de script Python isolados</span>
                      </h3>
                      <p className="text-[11px] text-secondary mt-1">
                        Roda num processo isolado, com inspeção da árvore, limite de 1 segundo e recuo seguro se falhar.
                      </p>
                    </div>

                    <div className="space-y-4">
                      <SettingField label="Modificador de entrada (altera a ação do jogador antes do motor)" labelClassName={labelCls}>
                        <textarea
                          rows={4}
                          value={scriptingForm.input_modifier}
                          onChange={(e) =>
                            setScriptingForm({ ...scriptingForm, input_modifier: e.target.value })
                          }
                          placeholder="# Exemplo:&#10;def modify(action):&#10;    action['text'] = action['text'].strip()&#10;    return action"
                          className={`${inputCls} font-mono`}
                        />
                      </SettingField>

                      <SettingField label="Modificador de contexto (altera as mensagens antes de enviar ao modelo)" labelClassName={labelCls}>
                        <textarea
                          rows={4}
                          value={scriptingForm.context_modifier}
                          onChange={(e) =>
                            setScriptingForm({ ...scriptingForm, context_modifier: e.target.value })
                          }
                          placeholder="# Exemplo:&#10;def modify(context):&#10;    # context é uma lista de {role, content}&#10;    return context"
                          className={`${inputCls} font-mono`}
                        />
                      </SettingField>

                      <SettingField label="Modificador de saída (altera a geração antes de gravar o turno)" labelClassName={labelCls}>
                        <textarea
                          rows={4}
                          value={scriptingForm.output_modifier}
                          onChange={(e) =>
                            setScriptingForm({ ...scriptingForm, output_modifier: e.target.value })
                          }
                          placeholder="# Exemplo:&#10;def modify(text):&#10;    return text.replace('  ', ' ')"
                          className={`${inputCls} font-mono`}
                        />
                      </SettingField>
                    </div>
                  </div>
                </div>
              )}

              {activeTab === 'game' && <GameQuality />}

              {activeTab === 'runtime' && (
                <RuntimeSettings
                  form={runtimeForm}
                  catalog={runtimeCatalog}
                  hardware={runtimeHardware}
                  registration={runtimeRegistration}
                  loaded={runtimeLoaded}
                  loadError={runtimeLoadError}
                  dirty={runtimeDirty}
                  downloading={downloadingNotebook}
                  onChange={setRuntimeForm}
                  onDownload={handleDownloadNotebook}
                  onLibraryChange={handleLibraryChange}
                  onRefresh={refreshRuntimeStatus}
                  imageProvider={imageForm.provider}
                  llmContext={llmForm.context_size}
                  llmContextMax={contextSizeMax}
                  onLlmContext={handleLlmContext}
                  onUseComfy={useComfyForImages}
                  inputCls={inputCls}
                  labelCls={labelCls}
                />
              )}
            </ErrorBoundary>
          )}
        </main>
      </div>

      <ReaderPreferencesModal
        isOpen={showReaderModal}
        onClose={() => setShowReaderModal(false)}
      />
    </div>
  )
}
