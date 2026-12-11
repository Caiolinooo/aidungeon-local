import NpcConversation from "./NpcConversation.jsx"
import CharacterCatalog from './CharacterCatalog.jsx'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { useNpcVoices } from '../../hooks/useNpcVoices.js'
import WorldVoicePicker from '../WorldVoicePicker.jsx'
import { voiceSpeed } from '../worldVoiceView.js'
import NpcVoicePreview from './NpcVoicePreview.jsx'
import { useToast } from '../Toast.jsx'
import VoiceCloneModal from '../VoiceCloneModal.jsx'
import { useConfirm } from '../../confirm.jsx'
import { CORE_STATS, roll4d6DropLowest } from '../../utils.js'
import { formatDelta, targetLabel } from '../adjudicationView.js'
import { castCardAction, silentReason } from '../sceneTalk.js'
import { bondGlance, lifeGlance, STANCE_LABEL } from './npcBondView.js'
import { RELATION_LEAD, npcEvents, relationWords } from './worldLifeView.js'
import { feelingsGlance } from '../sceneEnvView.js'

const EMPTY_CARD = {
  type: 'character',
  triggers: [],
  entry: '',
  pinned: false,
  use_for_character_creation: false,
}

// Iniciais para o placeholder quando o NPC ainda não tem retrato.
function initials(title) {
  const words = (title || '').trim().split(/\s+/).filter(Boolean)
  if (words.length === 0) return '?'
  return words.slice(0, 2).map((w) => w[0].toUpperCase()).join('')
}

function isActiveJob(job) {
  return Boolean(job && ['preparing', 'pending', 'running'].includes(job.status))
}

// Miniatura do retrato. <img> não envia o header Bearer, então a imagem é
// baixada via fetch autenticado (api.fetchImageBlob) e exibida como blob URL.
// `blocked`: 'morto' ou 'sumido' — vai no rótulo do retrato.
function PortraitThumb({ card, activeJob, blocked = '' }) {
  const [url, setUrl] = useState(null)

  useEffect(() => {
    if (!card.portrait?.id) {
      setUrl(null)
      return undefined
    }
    let stale = false
    let objectUrl = null
    api.fetchImageBlob(card.portrait.id)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob)
        if (stale) URL.revokeObjectURL(objectUrl)
        else setUrl(objectUrl)
      })
      .catch(() => { /* placeholder com iniciais */ })
    return () => {
      stale = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [card.portrait?.id])

  return (
    <div className="relative h-20 w-20 shrink-0 overflow-hidden rounded-lg border border-subtle bg-surface sm:h-24 sm:w-24">
      {url ? (
        <img
          src={url}
          alt={`${card.title || 'Retrato do NPC'}${blocked ? ` (${blocked})` : ''}`}
          className={`h-full w-full object-cover ${blocked ? 'grayscale' : ''}`}
        />
      ) : (
        <div className="flex h-full w-full items-center justify-center text-2xl font-semibold text-muted">
          {initials(card.title)}
        </div>
      )}
      {blocked && (
        <span className="absolute inset-x-0 bottom-0 bg-black/75 px-1 py-0.5 text-center text-[10px] font-semibold uppercase tracking-wide text-danger-200">
          {blocked}
        </span>
      )}
      {activeJob && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-elevated/60">
          <div className="h-5 w-5 animate-spin rounded-full border-2 border-subtle border-t-accent-pri" />
          <span className="text-[10px] font-medium text-primary">
            {activeJob.status === 'pending' ? 'Queued…' : 'Generating…'}
          </span>
        </div>
      )}
    </div>
  )
}

function ReferencePreview({ adventureId, cardId, referencePath, version, realPerson, wikiName, pageUrl, license }) {
  const [url, setUrl] = useState(null)
  const safePageUrl = /^https?:\/\//i.test(pageUrl || '') ? pageUrl : ''

  useEffect(() => {
    if (!referencePath) {
      setUrl(null)
      return undefined
    }
    let stale = false
    let objectUrl = null
    api.fetchReferenceBlob(adventureId, cardId, 0)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob)
        if (stale) URL.revokeObjectURL(objectUrl)
        else setUrl(objectUrl)
      })
      .catch(() => { if (!stale) setUrl(null) })
    return () => {
      stale = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [adventureId, cardId, referencePath, version])

  if (!referencePath) return null
  return (
    <div className="mt-2 flex items-center gap-2 rounded-lg border border-subtle bg-elevated/40 p-2">
      {url ? (
        <img
          src={url}
          alt={wikiName ? `Referência de ${wikiName}` : 'Foto de referência'}
          className="h-12 w-12 shrink-0 rounded-md border border-subtle object-cover"
        />
      ) : (
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-md border border-subtle bg-surface text-xs text-muted">
          IMG
        </div>
      )}
      <div className="min-w-0 flex-1 text-xs">
        <p className="font-medium text-primary">
          {realPerson ? `Foto real${wikiName ? ` · ${wikiName}` : ''}` : 'Foto de referência ativa'}
        </p>
        <p className="truncate text-[11px] text-muted">
          {safePageUrl ? (
            <a
              href={safePageUrl}
              target="_blank"
              rel="noreferrer"
              className="text-accent-pri underline hover:text-accent-hov"
            >
              Wikipedia{license ? ` (${license})` : ''}
            </a>
          ) : (
            license || 'Usada para travar rosto nos retratos e cenas'
          )}
        </p>
      </div>
    </div>
  )
}

function TurnaroundPreview({ turnaround, title }) {
  const [urls, setUrls] = useState({ master: null, sheet: null, clip: null })
  const masterId = turnaround?.master_image_id
  const sheetId = turnaround?.design_sheet_image_id || turnaround?.sheet_image_id
  const clipId = turnaround?.clip_image_id

  useEffect(() => {
    setUrls({ master: null, sheet: null, clip: null })
    if (!masterId && !sheetId && !clipId) return undefined
    let stale = false
    const objectUrls = []
    const load = (imageId, key) => {
      if (!imageId) return
      api.fetchImageBlob(imageId)
        .then((blob) => {
          const url = URL.createObjectURL(blob)
          if (stale) {
            URL.revokeObjectURL(url)
            return
          }
          objectUrls.push(url)
          setUrls((current) => ({ ...current, [key]: url }))
        })
        .catch(() => { /* mantém o preview indisponível sem quebrar a ficha */ })
    }
    load(masterId, 'master')
    load(sheetId, 'sheet')
    load(clipId, 'clip')
    return () => {
      stale = true
      objectUrls.forEach((url) => URL.revokeObjectURL(url))
    }
  }, [masterId, sheetId, clipId])

  if (!masterId && !sheetId && !clipId) return null
  return (
    <div className="mt-2 rounded-lg border border-subtle bg-elevated/40 p-2">
      <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">Referências 360°</p>
      <div className="mt-2 flex flex-col gap-2">
        {urls.master && (
          <img
            src={urls.master}
            alt={`Retrato-mestre de corpo inteiro de ${title || 'NPC'}`}
            className="w-full rounded-md border border-subtle bg-surface object-contain"
          />
        )}
        {urls.sheet && (
          <img
            src={urls.sheet}
            alt={`Folha de referências 360° de ${title || 'NPC'}`}
            className="w-full rounded-md border border-subtle bg-surface object-contain"
          />
        )}
        {urls.clip && (
          <video
            src={urls.clip}
            controls
            playsInline
            loop
            muted
            autoPlay
            preload="metadata"
            aria-label={`Vídeo de referências 360° de ${title || 'NPC'}`}
            className="w-full rounded-md border border-subtle bg-black"
          />
        )}
      </div>
    </div>
  )
}

const SHEET_FIELDS = [
  'class', 'appearance', 'body', 'clothing', 'personality', 'humor', 'speech',
  'goals', 'background', 'lifestyle', 'habits', 'likes', 'sentiments', 'notes',
]
const FIELD_LABELS = {
  class: 'Classe/Papel',
  appearance: 'Aparência',
  body: 'Corpo',
  clothing: 'Roupa',
  personality: 'Personalidade',
  humor: 'Humor',
  speech: 'Fala',
  goals: 'Objetivos',
  background: 'História',
  lifestyle: 'Rotina',
  habits: 'Manias',
  likes: 'Gosta / não gosta',
  sentiments: 'Sentimentos',
  notes: 'Notas',
}
const REGEN_FIELDS = new Set([
  'personality', 'humor', 'speech', 'goals', 'background',
  'lifestyle', 'habits', 'likes', 'sentiments',
])
const STAT_KEYS = CORE_STATS.map(([key]) => key)
// Mesmos nomes e ponto de partida de backend/app/npc_bonds.py.
const BOND_KEYS = ['relationship', 'trust', 'distrust', 'fear', 'desire', 'boldness']
const BOND_LABELS = {
  relationship: 'Relação',
  trust: 'Confiança',
  distrust: 'Desconf.',
  fear: 'Medo',
  desire: 'Desejo',
  boldness: 'Ousadia',
}
const BOND_DEFAULTS = {
  relationship: 40, trust: 40, distrust: 30, fear: 15, desire: 15, boldness: 40,
}

// sheet armazenada (JSON string) → dict editável (''/inválido → {}).
function parseSheet(raw) {
  if (!raw) return {}
  try {
    const obj = JSON.parse(raw)
    return obj && typeof obj === 'object' && !Array.isArray(obj) ? obj : {}
  } catch {
    return {}
  }
}

// true se a ficha tem algum conteúdo visível (ignora stats default).
function sheetHasContent(sheet) {
  return SHEET_FIELDS.some((k) => (sheet[k] || '').trim()) ||
    Object.keys(sheet.stats || {}).length > 0 ||
    Object.keys(sheet.bonds || {}).length > 0 ||
    Object.keys(sheet.body_state || {}).length > 0 ||
    Boolean(sheet.expression) ||
    Boolean(sheet.alignment) ||
    Boolean(sheet.stance) ||
    (Array.isArray(sheet.bond_log) && sheet.bond_log.length > 0) ||
    Object.keys(sheet.relations || {}).length > 0 ||
    Boolean(sheet.visual_state)
}

// Painel da ficha estruturada (v0.5.0): exibição + edição mínima dos campos.
function SheetPanel({ sheet, onChange, onRegenerateField }) {
  const inputCls =
    'w-full min-w-0 rounded-md border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri'
  // Sem as setas nativas: num input estreito elas cobrem o dígito (40 vira "4(").
  const numberCls =
    `${inputCls} px-1 text-center [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none`
  const set = (key, value) => onChange({ ...sheet, [key]: value })
  const setStat = (key, value) => {
    const n = Math.max(1, Math.min(20, Number.parseInt(value, 10) || 0))
    onChange({ ...sheet, stats: { ...(sheet.stats || {}), [key]: n } })
  }
  const setBond = (key, value) => {
    const n = Math.max(0, Math.min(100, Number.parseInt(value, 10) || 0))
    onChange({
      ...sheet,
      bonds: { ...BOND_DEFAULTS, ...(sheet.bonds || {}), [key]: n },
    })
  }
  const body = sheet.body_state && typeof sheet.body_state === 'object'
    ? sheet.body_state : {}
  const conditions = Array.isArray(body.conditions) ? body.conditions : []
  const setPain = (value) => {
    const n = Math.max(0, Math.min(10, Number.parseInt(value, 10) || 0))
    onChange({ ...sheet, body_state: { ...body, v: body.v || 1, pain: n, conditions } })
  }
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-subtle bg-elevated/60 p-2">
      <label className="flex items-center gap-2">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">Estado</span>
        <select
          value={sheet.status || ''}
          onChange={(e) => set('status', e.target.value)}
          className={inputCls}
        >
          <option value="">desconhecido</option>
          <option value="alive">vivo</option>
          <option value="injured">ferido</option>
          <option value="missing">desaparecido</option>
          <option value="dead">morto</option>
        </select>
      </label>
      <div className="rounded-md border border-subtle bg-surface/60 p-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">
            Corpo e dor
          </span>
          <label className="flex items-center gap-1 text-[10px] text-muted">
            Dor
            <input
              type="number" inputMode="numeric" min={0} max={10} size={2}
              value={body.pain ?? 0}
              onChange={(e) => setPain(e.target.value)}
              className={numberCls}
            />
            /10
          </label>
        </div>
        {sheet.expression && (
          <p className="mt-1 text-[11px] text-secondary">Expressão: {sheet.expression}</p>
        )}
        {conditions.length === 0 ? (
          <p className="mt-1 text-[11px] text-muted">Sem ferimentos registrados.</p>
        ) : (
          <ul className="mt-1 flex flex-col gap-1">
            {conditions.map((condition, index) => (
              <li key={condition.id || index} className="rounded border border-subtle/70 px-1.5 py-1 text-[11px] text-secondary">
                <div className="flex flex-wrap items-center gap-1">
                  <span className="font-medium text-primary">
                    {condition.kind || 'condição'}
                  </span>
                  {condition.location ? <span>· {condition.location}</span> : null}
                  <span>· sev {condition.severity ?? '?'}</span>
                  {condition.permanent ? <span className="text-accent-pri">· permanente</span> : null}
                  {condition.active === false ? <span className="text-muted">· curada</span> : null}
                  {condition.portrait_visible ? <span className="text-accent-pri">· retrato</span> : null}
                  {condition.scene_visible && !condition.portrait_visible
                    ? <span className="text-muted">· cena</span> : null}
                </div>
                {condition.description ? <p>{condition.description}</p> : null}
              </li>
            ))}
          </ul>
        )}
      </div>
      {SHEET_FIELDS.map((key) => (
        <label key={key} className="flex flex-col gap-1">
          <span className="flex items-center justify-between text-[10px] font-semibold uppercase tracking-wide text-muted">
            <span>{FIELD_LABELS[key] || key}</span>
            {REGEN_FIELDS.has(key) && (
              <button
                type="button"
                title={`Regenerate ${FIELD_LABELS[key] || key}`}
                onClick={(e) => {
                  e.preventDefault()
                  onRegenerateField?.(key)
                }}
                className="rounded border border-subtle px-1 text-[10px] normal-case tracking-normal text-secondary hover:bg-elevated"
              >
                ↻
              </button>
            )}
          </span>
          <textarea
            value={sheet[key] ?? ''}
            onChange={(e) => set(key, e.target.value)}
            rows={key === 'class' ? 1 : 2}
            className={`${inputCls} resize-y`}
          />
        </label>
      ))}
      <div className="min-w-0">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">Stats</span>
          <button
            type="button"
            title="Rolar 4d6, descarta o menor"
            onClick={() => {
              const stats = { ...(sheet.stats || {}) }
              for (const key of STAT_KEYS) stats[key] = roll4d6DropLowest()
              onChange({ ...sheet, stats })
            }}
            className="h-7 min-w-7 rounded border border-subtle px-1.5 text-xs text-primary hover:bg-elevated"
          >
            🎲
          </button>
        </div>
        <div className="mt-1 grid grid-cols-2 gap-1.5">
          {STAT_KEYS.map((key) => {
            const parsed = Number.parseInt(sheet.stats?.[key], 10)
            const shown = Number.isFinite(parsed) ? Math.max(1, Math.min(20, parsed)) : null
            const label = CORE_STATS.find(([k]) => k === key)?.[1] || key
            return (
              <div key={key} className="min-w-0">
                <span className="truncate text-[10px] uppercase text-muted" title={key}>{label}</span>
                <div className="flex items-center gap-0.5">
                  <button
                    type="button"
                    aria-label={`Diminuir ${key}`}
                    disabled={shown == null || shown <= 1}
                    onClick={() => setStat(key, String(shown - 1))}
                    className="h-7 w-7 shrink-0 rounded border border-subtle text-sm leading-none text-primary hover:bg-elevated disabled:opacity-40"
                  >
                    −
                  </button>
                  <span className="w-6 shrink-0 text-center text-xs tabular-nums text-primary">
                    {shown ?? '—'}
                  </span>
                  <button
                    type="button"
                    aria-label={`Aumentar ${key}`}
                    disabled={shown != null && shown >= 20}
                    onClick={() => setStat(key, String(shown == null ? 1 : shown + 1))}
                    className="h-7 w-7 shrink-0 rounded border border-subtle text-sm leading-none text-primary hover:bg-elevated disabled:opacity-40"
                  >
                    +
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      </div>
      <div className="min-w-0">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">
          Bonds
        </span>
        <p className="text-[10px] text-muted">Atualizado a cada turno, a partir do que você faz.</p>
        <div className="mt-1 grid grid-cols-2 gap-x-2 gap-y-1 sm:grid-cols-3">
          {BOND_KEYS.map((key) => (
            <label key={key} className="flex min-w-0 items-center gap-2">
              <span className="w-14 shrink-0 truncate text-[10px] uppercase text-muted" title={key}>
                {BOND_LABELS[key]}
              </span>
              <input
                type="number" inputMode="numeric" min={0} max={100} size={3}
                title={key}
                value={sheet.bonds?.[key] ?? BOND_DEFAULTS[key]}
                onChange={(e) => setBond(key, e.target.value)}
                className={numberCls}
              />
            </label>
          ))}
        </div>
      </div>
    </div>
  )
}

// Cor do sentimento pela intensidade (mesmo corte do backend).
const FEELING_TONE = {
  forte: 'font-medium text-accent-gld',
  moderado: 'text-info',
  leve: 'text-secondary',
}

// Cor da relação em palavras (worldLifeView.relationWords).
const RELATION_TONE = {
  ama: 'text-accent-gld',
  confia: 'text-info',
  teme: 'text-warn-200',
  odeia: 'text-danger-300',
  rival: 'text-danger-300',
}

// Vida do NPC no topo da caixa Estado: onde está e o que faz, o que sente,
// o que quer (o desejo principal com barra), a natureza quando foge do comum
// e os últimos acontecimentos da simulação.
function LifeGlance({ sheet, peers, lifeNpc }) {
  const names = {}
  for (const peer of peers || []) names[peer.id] = peer.title || 'NPC'
  const feelings = feelingsGlance(sheet, names)
  const living = lifeGlance(lifeNpc, sheet)
  const happened = npcEvents(lifeNpc)
  if (!living.now && feelings.length === 0 && living.desires.length === 0 && !living.nature
    && happened.length === 0) return null
  return (
    <div className="mb-1 space-y-0.5">
      {living.now && (
        <p><span className="text-muted">Agora: </span><span className="text-primary">{living.now}</span></p>
      )}
      {feelings.length > 0 && (
        <p>
          <span className="text-muted">Sente: </span>
          {feelings.map((feeling, index) => (
            <span key={`${feeling.label}-${index}`}>
              {index > 0 && <span className="text-muted">; </span>}
              <span className={FEELING_TONE[feeling.level] || 'text-secondary'}>{feeling.text}</span>
            </span>
          ))}
        </p>
      )}
      {living.desires.length > 0 && (
        <div>
          <span className="text-muted">Quer: </span>
          {living.desires.map((desire, index) => (
            <span key={`${desire.text}-${index}`} className={index === 0 ? 'text-accent-pri' : 'text-secondary'}>
              {index > 0 && <span className="text-muted">; </span>}
              {desire.text}
            </span>
          ))}
          {living.desires[0].progress != null && (
            <span
              className="mt-0.5 block h-1 w-28 overflow-hidden rounded-full bg-subtle"
              role="img"
              aria-label={`Progresso do desejo principal: ${living.desires[0].progress}%`}
            >
              <span className="block h-full rounded-full bg-accent-pri" style={{ width: `${living.desires[0].progress}%` }} />
            </span>
          )}
        </div>
      )}
      {living.nature && <p className="text-info">{living.nature}</p>}
      {happened.length > 0 && (
        <div>
          <span className="text-muted">Aconteceu:</span>
          <ul className="space-y-0.5 pl-3">
            {happened.map((text, index) => (
              <li key={`${index}-${text}`} className={index === 0 ? 'text-primary' : 'text-secondary'}>{text}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

// Linha de um NPC: retrato + campos editáveis inline + ações.
function BondGlance({ sheet, peers }) {
  const names = {}
  for (const peer of peers || []) names[peer.id] = peer.title || 'NPC'
  const glance = bondGlance(sheet, names)
  const relations = relationWords(sheet, names)
  return (
    <div className="mt-2 min-w-0 break-words rounded-lg border border-subtle bg-elevated/40 p-2 text-xs text-secondary">
      <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">Vínculo</p>
      <p className="mt-1 text-primary">
        {glance.alignmentLabel}
        <span className="text-muted"> · {glance.stage}</span>
        <span> · {STANCE_LABEL[glance.stance] || glance.stance}</span>
      </p>
      <p className="mt-0.5 tabular-nums">
        Desconf. {glance.bonds.distrust}
        <span className="text-muted"> · conf. {glance.bonds.trust} · medo {glance.bonds.fear}</span>
      </p>
      {glance.emotion ? (
        <p className="text-[11px] text-muted">Agora: {glance.emotion}{glance.pose ? ` · ${glance.pose}` : ''}</p>
      ) : null}
      {glance.log.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {glance.log.map((entry, index) => (
            <li key={`${entry.seq}-${index}`} className="text-[11px] leading-snug">
              <span className="text-muted">{targetLabel(entry)}</span>
              {Object.keys(entry.delta || {}).length > 0 ? (
                <span className="tabular-nums text-accent-pri"> {formatDelta(entry.delta)}</span>
              ) : null}
              {entry.reason ? <span> — {entry.reason}</span> : null}
              {entry.evidence ? <span className="text-muted"> · {entry.evidence}</span> : null}
            </li>
          ))}
        </ul>
      )}
      {relations.length > 0 && (
        <ul className="mt-1 space-y-0.5 border-t border-subtle/70 pt-1">
          {relations.map((relation) => (
            <li key={relation.id} className="text-[11px] leading-snug">
              <span className={RELATION_TONE[relation.word] || 'text-secondary'}>{RELATION_LEAD[relation.word]}</span>{' '}
              <span className="font-medium text-primary">{relation.name}</span>
              {relation.reason ? <span className="text-muted"> — {relation.reason}</span> : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function NpcRow({
  card, job, adventureId, peers, lifeNpc, onSave, onRegenerate, onEnrich, onDelete,
  onRegenerateField, onRegenerateAll, onUploadPhoto, onResolveLikeness, onDeleteReference,
  onDeletePortrait, onPortraitFromPhoto, onGenerateTurnaround, saving, enriching, resolving, regenerating,
  voiceOptions, onVoiceSaved, onVoiceDeleted,
}) {
  const [form, setForm] = useState({
    title: card.title ?? '',
    entry: card.entry ?? '',
    portrait_prompt: card.portrait_prompt ?? '',
    voice: card.voice ?? '',
    world_voice_id: card.world_voice_id ?? '',
    sheet: parseSheet(card.sheet),
  })
  const [worldVoices, setWorldVoices] = useState([])
  const [sheetOpen, setSheetOpen] = useState(false)
  const [memories, setMemories] = useState([])
  const [cloneOpen, setCloneOpen] = useState(false)
  const [photoMode, setPhotoMode] = useState('reference')
  const fileRef = useRef(null)
  const uploadedRefPath = form.sheet?.reference?.image_path || ''
  const likenessInfo = form.sheet?.likeness || {}
  const wikiRefPath = likenessInfo?.reference_image_path || ''
  const referencePath = uploadedRefPath || wikiRefPath
  const referenceCount = (form.sheet?.reference?.images?.length || (referencePath ? 1 : 0))
  const turnaround = form.sheet?.reference?.turnaround
  const jobActive = isActiveJob(job)
  const life = form.sheet?.life || {}

  useEffect(() => {
    let cancelled = false
    api.listNpcMemories(adventureId, card.id)
      .then((data) => {
        if (!cancelled) setMemories((data?.memories || []).slice(0, 3))
      })
      .catch(() => { if (!cancelled) setMemories([]) })
    return () => { cancelled = true }
  }, [adventureId, card.id, card.updated_at, card.sheet])

  // Recria o form quando o card muda no backend (ex.: após salvar/reload).
  useEffect(() => {
    setForm({
      title: card.title ?? '',
      entry: card.entry ?? '',
      portrait_prompt: card.portrait_prompt ?? '',
      voice: card.voice ?? '',
      world_voice_id: card.world_voice_id ?? '',
      sheet: parseSheet(card.sheet),
    })
  }, [card])

  // Morto ou sumido: o servidor recusa a conversa (409); a ficha diz o motivo.
  const talkBlock = castCardAction(card) === 'talk' ? '' : silentReason(card)

  const dirty =
    form.title !== (card.title ?? '') ||
    form.entry !== (card.entry ?? '') ||
    form.portrait_prompt !== (card.portrait_prompt ?? '') ||
    form.voice !== (card.voice ?? '') ||
    form.world_voice_id !== (card.world_voice_id ?? '') ||
    JSON.stringify(form.sheet) !== JSON.stringify(parseSheet(card.sheet))

  const inputCls =
    'w-full rounded-lg border border-subtle bg-surface px-2 py-1.5 text-sm outline-none focus:border-accent-pri sm:px-3 sm:py-2'

  return (
    <li className="min-w-0 rounded-lg border border-subtle bg-surface/50 p-2.5 sm:p-3">
      <div className="flex min-w-0 gap-2 sm:gap-3">
        <PortraitThumb card={card} activeJob={jobActive ? job : null} blocked={talkBlock} />
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <input
            value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })}
            placeholder="NPC name"
            className={inputCls}
          />
          <textarea
            value={form.entry}
            onChange={(e) => setForm({ ...form, entry: e.target.value })}
            rows={3}
            placeholder="NPC description"
            className={`${inputCls} resize-y`}
          />
          <label className="flex flex-col gap-1">
            <span className="flex items-center justify-between text-[10px] font-semibold uppercase tracking-wide text-muted">
              <span>Portrait prompt</span>
              <button
                type="button"
                title="Regenerate portrait prompt"
                onClick={() => onRegenerateField?.(card, 'portrait_prompt')}
                className="rounded border border-subtle px-1 text-[10px] normal-case tracking-normal text-secondary hover:bg-elevated"
              >
                ↻
              </button>
            </span>
            <textarea
              value={form.portrait_prompt}
              onChange={(e) => setForm({ ...form, portrait_prompt: e.target.value })}
              rows={2}
              placeholder="deixe vazio e a IA escreve um a partir da descrição"
              className={`${inputCls} resize-y`}
            />
          </label>
          <label className="flex flex-wrap items-center gap-2 text-sm text-secondary">
            <span className="text-xs font-semibold uppercase tracking-wide text-muted">Voz</span>
            <select
              value={form.voice}
              onChange={(e) => setForm({ ...form, voice: e.target.value, world_voice_id: '' })}
              className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-sm outline-none focus:border-accent-pri"
            >
              <option value="">Sem voz</option>
              {voiceOptions.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
              {form.voice && !voiceOptions.some((c) => c.id === form.voice) && (
                <option value={form.voice}>{form.voice}</option>
              )}
            </select>
            <button
              type="button"
              onClick={() => setCloneOpen(true)}
              className="rounded-lg border border-subtle px-2 py-1 text-xs"
            >
              Clonar
            </button>
            {cloneOpen && (
              <VoiceCloneModal
                open
                assign={{
                  kind: 'card',
                  adventureId,
                  cardId: card.id,
                  cardName: card.title || 'Personagem',
                }}
                onDeleted={(id) => {
                  setForm((f) => (f.voice === id ? { ...f, voice: '', world_voice_id: '' } : f))
                  onVoiceDeleted?.(id)
                }}
                onClose={(result) => {
                  setCloneOpen(false)
                  if (!result?.id) return
                  setForm((f) => ({ ...f, voice: result.id, world_voice_id: '' }))
                  onVoiceSaved?.(result)
                }}
              />
            )}
            <NpcVoicePreview voice={form.voice} name={form.title} description={form.entry} adventureId={adventureId}
              speed={voiceSpeed(worldVoices, form.voice, form.world_voice_id)} />
          </label>
          <WorldVoicePicker id={adventureId} value={form.voice} voiceId={form.world_voice_id} onVoices={setWorldVoices}
            onPick={(voice) => setForm((f) => ({ ...f, voice: voice.voice, world_voice_id: voice.id }))} />
          <button
            onClick={() => setSheetOpen((o) => !o)}
            className="flex items-center gap-1 text-left text-xs font-semibold uppercase tracking-wide text-muted hover:text-secondary"
          >
            <span>{sheetOpen ? '▾' : '▸'}</span>
            <span>Character sheet</span>
            {sheetHasContent(parseSheet(card.sheet)) && (
              <span className="h-1.5 w-1.5 rounded-full bg-accent-500" title="Sheet filled" />
            )}
          </button>
          {sheetOpen && (
            <SheetPanel
              sheet={form.sheet}
              onChange={(s) => setForm({ ...form, sheet: s })}
              onRegenerateField={(field) => onRegenerateField?.(card, field)}
            />
          )}
        </div>
      </div>
      <div className="mt-2 min-w-0 break-words rounded-lg border border-subtle bg-elevated/40 p-2 text-xs text-secondary">
        <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">Estado</p>
        <LifeGlance sheet={form.sheet} peers={peers} lifeNpc={lifeNpc} />
        <p>humor: {life.mood || '—'}</p>
        <p>atividade: {life.activity || '—'}</p>
        <p>dia: {life.day ?? 0}</p>
        <p>dor: {form.sheet?.body_state?.pain ?? 0}/10</p>
        {form.sheet?.expression ? <p>expressão: {form.sheet.expression}</p> : null}
        {memories.length > 0 && (
          <ul className="mt-1 list-disc pl-4">
            {memories.map((memory) => (
              <li key={memory.id}>{memory.text}</li>
            ))}
          </ul>
        )}
      </div>
      <BondGlance sheet={form.sheet} peers={peers} />
      <ReferencePreview
        adventureId={adventureId}
        cardId={card.id}
        referencePath={referencePath}
        version={card.updated_at || likenessInfo?.resolved_at || ''}
        realPerson={Boolean(form.sheet?.real_person)}
        wikiName={form.sheet?.real_name || form.sheet?.wiki_title || ''}
        pageUrl={likenessInfo?.page_url || ''}
        license={likenessInfo?.license || ''}
      />
      {!card.player_username && (talkBlock ? (
        <p className="mt-2 rounded-lg border border-subtle bg-elevated/40 px-3 py-2 text-xs text-muted" role="note">
          Não pode conversar: {talkBlock}.
        </p>
      ) : (
        <NpcConversation key={card.id} adventureId={adventureId} card={card} />
      ))}
      <TurnaroundPreview turnaround={turnaround} title={card.title} />
      <div className="mt-2 flex w-full min-w-0 flex-wrap items-center gap-1">
        <input
          ref={fileRef}
          type="file"
          accept="image/jpeg,image/png,image/webp"
          multiple
          className="hidden"
          onChange={(e) => {
            const files = Array.from(e.target.files || [])
            e.target.value = ''
            if (files.length) onUploadPhoto?.(card, files, photoMode)
          }}
        />
        <select
          value={photoMode}
          onChange={(e) => setPhotoMode(e.target.value)}
          className="max-w-full min-w-0 rounded-md border border-subtle bg-surface px-2 py-1 text-xs text-secondary outline-none focus:border-accent-pri"
        >
          <option value="reference">Referência (NPC fictício)</option>
          <option value="real_person">Pessoa real</option>
        </select>
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          title="Envie várias fotos da mesma pessoa para aumentar a fidelidade. Elas definem rosto e aparência nas novas imagens."
          className="rounded-md border border-subtle px-2 py-1 text-xs text-secondary hover:bg-elevated"
        >
          Enviar fotos de referência{referenceCount ? ` (${referenceCount})` : ''}
        </button>
        <button
          type="button"
          onClick={() => onResolveLikeness?.(card)}
          disabled={resolving || enriching}
          title="Buscar foto oficial na Wikipedia para pessoa real e usar como referência de rosto"
          className="rounded-md border border-subtle px-2 py-1 text-xs text-secondary hover:bg-elevated disabled:opacity-50"
        >
          {resolving ? 'Buscando foto…' : '🌐 Buscar foto (Wiki)'}
        </button>
        <button
          type="button"
          onClick={() => onDeleteReference?.(card)}
          className="rounded-md border border-subtle px-2 py-1 text-xs text-secondary hover:bg-elevated"
        >
          Remove photo
        </button>
        <button
          type="button"
          onClick={() => onDeletePortrait?.(card)}
          className="rounded-md border border-danger-900 px-2 py-1 text-xs text-danger-400 hover:bg-danger-950"
        >
          Delete portrait
        </button>
        <button
          type="button"
          disabled={!referencePath}
          onClick={() => onPortraitFromPhoto?.(card)}
          title={referencePath ? 'Gerar um retrato novo a partir da foto de referência' : 'Envie uma foto ou busque na Wikipedia primeiro'}
          className="rounded-md border border-accent-800 px-2 py-1 text-xs text-accent-pri hover:bg-accent-950 disabled:cursor-not-allowed disabled:opacity-40"
        >
          New image from photo
        </button>
      </div>
      <div className="mt-2 flex w-full min-w-0 flex-wrap justify-end gap-1">
        <button
          onClick={() => onSave(card, form)}
          disabled={!dirty || saving}
          className="rounded-md bg-accent-pri px-2 py-1 text-xs font-medium text-canvas hover:bg-accent-hov disabled:opacity-50"
        >
          {saving ? 'Salvando…' : 'Save'}
        </button>
        <button
          onClick={() => onEnrich(card)}
          disabled={enriching || regenerating}
          title="A IA preenche a ficha e um prompt detalhado de retrato a partir da descrição"
          className="rounded-md border border-accent-800 px-2 py-1 text-xs text-accent-pri hover:bg-accent-950 disabled:opacity-50"
        >
          {enriching ? 'Enriching…' : '✨ Enrich'}
        </button>
        <button
          onClick={() => onRegenerateAll?.(card)}
          disabled={regenerating}
          title="Overwrite personality, humor, speech, goals, background, lifestyle, habits, likes and sentiments"
          className="rounded-md border border-subtle px-2 py-1 text-xs text-secondary hover:bg-elevated disabled:opacity-50"
        >
          {regenerating ? 'Regenerating…' : '🎲 Regenerate all'}
        </button>
        <button
          type="button"
          onClick={() => onGenerateTurnaround?.(card)}
          disabled={!card.portrait?.id || jobActive}
          title={!card.portrait?.id
            ? 'Gere um retrato antes das referências 360°'
            : jobActive ? 'Aguarde o job atual deste NPC terminar' : 'Gerar clipe e quatro vistas a partir do retrato'}
          className="rounded-md border border-accent-800 px-2 py-1 text-xs text-accent-pri hover:bg-accent-950 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {turnaround?.master_image_id ? 'Refazer referências 360°' : 'Gerar referências 360°'}
        </button>
        <button
          onClick={() => onRegenerate(card)}
          disabled={jobActive}
          title="Nova imagem deste NPC, a partir do rosto salvo"
          className="rounded-md border border-subtle px-2 py-1 text-xs text-secondary hover:bg-elevated disabled:opacity-50"
        >
          Regenerate portrait
        </button>
        <button
          onClick={() => onDelete(card)}
          className="rounded-md border border-danger-900 px-2 py-1 text-xs text-danger-400 hover:bg-danger-950"
        >
          Apagar
        </button>
      </div>
    </li>
  )
}

// Aba NPCs: roster dos cards type==='character' da aventura, com retratos
// gerados pela fila assíncrona de jobs (v0.3.0).
export default function NpcsTab({ adventure, currentUser }) {
  const toast = useToast()
  const { ask, bar } = useConfirm()
  const [npcName, setNpcName] = useState('')
  const [namingNpc, setNamingNpc] = useState(false)
  const [cards, setCards] = useState(null)
  const [jobs, setJobs] = useState([])
  const [savingId, setSavingId] = useState(null)
  const [enrichingId, setEnrichingId] = useState(null)
  const [resolvingId, setResolvingId] = useState(null)
  const [webOn, setWebOn] = useState(false)
  const [webSources, setWebSources] = useState([])
  const [regeneratingId, setRegeneratingId] = useState(null)
  const { options: voiceOptions, addVoice, removeVoice } = useNpcVoices(currentUser)
  const [dismissed, setDismissed] = useState(() => new Set())
  const prevStatuses = useRef({})
  // life.npcs do /sim por card_id: lugar, atividade e desejos de agora.
  const [lifeNpcs, setLifeNpcs] = useState({})

  const reload = useCallback(async () => {
    api.simGet(adventure.id)
      .then((view) => {
        const list = Array.isArray(view?.life?.npcs) ? view.life.npcs : []
        setLifeNpcs(Object.fromEntries(list.filter((npc) => npc?.card_id).map((npc) => [npc.card_id, npc])))
      })
      .catch(() => {}) // a simulação é acessória: a aba segue sem "Agora"
    try {
      setCards(await api.listCards(adventure.id))
    } catch (e) {
      toast(e.message)
    }
  }, [adventure.id, toast])

  useEffect(() => {
    reload()
  }, [reload])

  // Retrato, ficha e CRUD chegam pelo bus do Play. O poll abaixo fica de fallback.
  useEffect(() => {
    const onLive = (ev) => {
      const detail = ev.detail || {}
      if (detail.adventureId !== adventure.id) return
      if (detail.type !== 'portrait_ready'
        && detail.type !== 'turnaround_ready'
        && detail.type !== 'card_assets_ready'
        && detail.type !== 'card_changed') return
      reload()
    }
    const onSync = (ev) => {
      if ((ev.detail || {}).adventureId !== adventure.id) return
      reload()
    }
    window.addEventListener('aidungeon-live', onLive)
    window.addEventListener('aidungeon-cards-sync', onSync)
    return () => {
      window.removeEventListener('aidungeon-live', onLive)
      window.removeEventListener('aidungeon-cards-sync', onSync)
    }
  }, [adventure.id, reload])

  // Fallback: fila de jobs. Assets prontos também recarregam se o evento SSE faltar.
  // npc_day_tick não tem evento próprio — continua por aqui.
  const fetchJobs = useCallback(async () => {
    try {
      const list = await api.listJobs(adventure.id)
      setJobs(list)
      let assetsDone = false
      for (const j of list) {
        if (j.type === 'character_portrait' || j.type === 'character_turnaround' || j.type === 'npc_day_tick') {
          const prev = prevStatuses.current[j.id]
          if (prev && prev !== 'done' && j.status === 'done') assetsDone = true
        }
        prevStatuses.current[j.id] = j.status
      }
      if (assetsDone) reload()
    } catch (e) {
      toast(e.message)
    }
  }, [adventure.id, reload, toast])

  // Poll inicial ao montar.
  useEffect(() => {
    fetchJobs()
  }, [fetchJobs])

  // Enquanto houver job pending/running, repolla a cada 3s; para quando
  // a fila esvaziar (o intervalo é recriado/destruído conforme hasActive).
  const hasActive = jobs.some(isActiveJob)
  useEffect(() => {
    if (!hasActive) return undefined
    const t = setInterval(fetchJobs, 3000)
    return () => clearInterval(t)
  }, [hasActive, fetchJobs])

  const [searchQuery, setSearchQuery] = useState('')
  const npcs = (cards || []).filter((c) => {
    if (c.type !== 'character') return false
    if (!searchQuery.trim()) return true
    const q = searchQuery.toLowerCase()
    return (c.title || '').toLowerCase().includes(q) || (c.entry || '').toLowerCase().includes(q)
  })

  // Último job de retrato/360° (qualquer status) de cada NPC, para overlay/erro/disable.
  const latestJobFor = (cardId) => {
    let best = null
    for (const j of jobs) {
      if ((j.type !== 'character_portrait' && j.type !== 'character_turnaround') || j.ref_id !== cardId) continue
      if (!best || String(j.created_at) > String(best.created_at)) best = j
    }
    return best
  }

  const addNpc = async (name) => {
    const title = String(name || '').trim()
    if (!title) return
    setNamingNpc(false)
    try {
      await api.createCard(adventure.id, { ...EMPTY_CARD, title })
      toast('NPC created.', 'ok')
      reload()
    } catch (e) {
      toast(e.message)
    }
  }

  const simulateDay = async () => {
    try {
      await api.simulateDay(adventure.id)
      toast('Day queued.', 'ok')
      fetchJobs()
    } catch (e) {
      toast(e.message)
    }
  }

  const generateAll = async () => {
    try {
      const { jobs: queued } = await api.generateAllPortraits(adventure.id)
      toast(queued.length
        ? `${queued.length} portrait job(s) queued.`
        : 'Every NPC already has a saved portrait.', 'ok')
      fetchJobs()
    } catch (e) {
      toast(e.message)
    }
  }

  const save = async (card, form) => {
    // PATCH só dos campos alterados (omitidos são preservados pelo backend).
    const patch = {}
    if (form.title !== (card.title ?? '')) patch.title = form.title
    if (form.entry !== (card.entry ?? '')) patch.entry = form.entry
    if (form.portrait_prompt !== (card.portrait_prompt ?? '')) patch.portrait_prompt = form.portrait_prompt
    if (form.voice !== (card.voice ?? '')) patch.voice = form.voice
    // Voz do mundo: o id vai junto para a fala sair na velocidade dela.
    if (form.voice !== (card.voice ?? '') || form.world_voice_id !== (card.world_voice_id ?? '')) {
      patch.voice = form.voice
      patch.voice_id = form.world_voice_id || null
    }
    if (JSON.stringify(form.sheet) !== JSON.stringify(parseSheet(card.sheet))) patch.sheet = form.sheet
    if (Object.keys(patch).length === 0) return
    setSavingId(card.id)
    try {
      await api.updateCard(adventure.id, card.id, patch)
      toast('NPC saved.', 'ok')
      reload()
    } catch (e) {
      toast(e.message)
    } finally {
      setSavingId(null)
    }
  }

  // v0.5.0: LLM preenche a ficha + portrait_prompt (síncrono) — o card
  // atualizado vem na resposta e substitui o item local, sem reload.
  const enrich = async (card) => {
    setEnrichingId(card.id)
    try {
      const updated = await api.enrichCard(adventure.id, card.id, { webSearch: webOn })
      const { web_sources: sources = [], likeness_resolved: gotPhoto = false, ...savedCard } = updated
      setCards((cs) => cs.map((c) => (c.id === card.id ? savedCard : c)))
      setWebSources(sources)
      if (gotPhoto && sources.length) {
        toast(`NPC enriquecido com ${sources.length} fontes + foto real da Wikipedia! Clique em "New image from photo" ou "Regenerate portrait".`, 'ok')
      } else if (gotPhoto) {
        toast('NPC enriquecido + foto real da Wikipedia salva!', 'ok')
      } else if (sources.length) {
        toast(`NPC enriquecido com ${sources.length} fontes da web.`, 'ok')
      } else if (webOn) {
        toast('NPC enriquecido, mas a busca não encontrou fontes úteis.', 'ok')
      } else {
        toast('Sheet enriched.', 'ok')
      }
    } catch (e) {
      toast(e.message)
    } finally {
      setEnrichingId(null)
    }
  }

  const resolveLikeness = async (card) => {
    setResolvingId(card.id)
    try {
      const updated = await api.resolveLikeness(adventure.id, card.id, { force: true })
      setCards((cs) => cs.map((c) => (c.id === card.id ? updated : c)))
      const sheet = parseSheet(updated.sheet)
      const who = sheet?.real_name || updated.title || 'NPC'
      toast(`Foto real de ${who} salva da Wikipedia! Use "New image from photo" ou "Regenerate portrait".`, 'ok')
    } catch (e) {
      toast(e.message)
    } finally {
      setResolvingId(null)
    }
  }

  const applyRegenerated = (cardId, data) => {
    if (data?.card) setCards((cs) => cs.map((c) => (c.id === cardId ? data.card : c)))
  }

  const regenerateFields = async (card, field) => {
    setRegeneratingId(card.id)
    try {
      const data = await api.regenerateCard(adventure.id, card.id, { scope: 'field', field })
      applyRegenerated(card.id, data)
      toast('Field regenerated.', 'ok')
    } catch (e) {
      toast(e.message)
    } finally {
      setRegeneratingId(null)
    }
  }

  const regenerateAll = async (card) => {
    if (!ask(`regen-all-${card.id}`, 'Regenerar todos os campos deste personagem? Os valores atuais são substituídos.')) return
    setRegeneratingId(card.id)
    try {
      const data = await api.regenerateCard(adventure.id, card.id, { scope: 'all', overwrite: true })
      applyRegenerated(card.id, data)
      toast('Campos do personagem regenerados.', 'ok')
    } catch (e) {
      toast(e.message)
    } finally {
      setRegeneratingId(null)
    }
  }

  const regenerate = async (card) => {
    try {
      await api.regeneratePortrait(adventure.id, card.id)
      toast('Portrait job queued.', 'ok')
      fetchJobs()
    } catch (e) {
      toast(e.message)
    }
  }

  const generateTurnaround = async (card) => {
    const saved = parseSheet(card.sheet)?.reference?.turnaround
    try {
      const queued = await api.generateTurnaround(
        adventure.id, card.id, Boolean(saved?.master_image_id))
      toast(queued.status === 'done'
        ? 'Referências 360° já estavam prontas.'
        : 'Referências 360° em fila.', 'ok')
      if (queued.status === 'done') reload()
      else fetchJobs()
    } catch (e) {
      toast(e.message)
    }
  }

  const uploadPhoto = async (card, files, mode) => {
    const queue = Array.isArray(files) ? files : [files]
    try {
      let updated = card
      for (const file of queue) {
        updated = await api.uploadReference(adventure.id, card.id, file, mode)
        setCards((cs) => cs.map((c) => (c.id === card.id ? updated : c)))
      }
      toast(queue.length > 1 ? `${queue.length} fotos salvas.` : 'Photo saved.', 'ok')
    } catch (e) {
      toast(e.message)
    }
  }

  const deleteReference = async (card) => {
    try {
      const updated = await api.deleteReference(adventure.id, card.id)
      setCards((cs) => cs.map((c) => (c.id === card.id ? updated : c)))
      toast('Photo removed.', 'ok')
    } catch (e) {
      toast(e.message)
    }
  }

  const deletePortrait = async (card) => {
    if (!ask(`portrait-${card.id}`, 'Apagar este retrato?')) return
    try {
      await api.deletePortrait(adventure.id, card.id)
      toast('Portrait deleted.', 'ok')
      reload()
    } catch (e) {
      toast(e.message)
    }
  }

  const portraitFromPhoto = async (card) => {
    try {
      await api.regeneratePortrait(adventure.id, card.id, { source: 'reference' })
      toast('Portrait job queued.', 'ok')
      fetchJobs()
    } catch (e) {
      toast(e.message)
    }
  }

  const remove = async (card) => {
    if (!ask(`npc-${card.id}`, `Apagar o NPC "${card.title || 'Sem título'}"?`)) return
    try {
      await api.deleteCard(adventure.id, card.id)
      toast('NPC deleted.', 'ok')
      reload()
    } catch (e) {
      toast(e.message)
    }
  }

  const dismissError = (jobId) => {
    setDismissed((s) => new Set([...s, jobId]))
  }

  if (cards === null) return <p className="text-sm text-muted">Carregando…</p>

  return (
    <div>
      {bar}
      <CharacterCatalog adventure={adventure} canCast={Boolean(currentUser && currentUser === adventure.owner)}
        cards={cards} voiceOptions={voiceOptions} />
      {namingNpc && (
        <div className="mb-2 flex flex-col gap-1">
          <input
            value={npcName}
            onChange={(e) => setNpcName(e.target.value)}
            placeholder="Nome do NPC"
            className="rounded-lg border border-subtle bg-surface px-2 py-1 text-sm text-primary outline-none focus:border-accent-pri"
          />
          <div className="flex gap-2">
            <button type="button" className="text-xs underline" onClick={() => addNpc(npcName)}>Confirmar</button>
            <button type="button" className="text-xs underline" onClick={() => setNamingNpc(false)}>Cancelar</button>
          </div>
        </div>
      )}
      <div className="mb-3 flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-secondary">
            NPCs ({npcs.length})
          </h3>
          <label className="flex cursor-pointer items-center gap-1.5 text-xs text-secondary" title="Pesquisar na internet ao enriquecer NPCs">
            <input
              type="checkbox"
              checked={webOn}
              onChange={(e) => setWebOn(e.target.checked)}
              className="rounded accent-emerald-600"
            />
            <span>🌐 web</span>
          </label>
        </div>
        <div className="flex flex-wrap gap-1">
          <button
            onClick={() => { setNpcName(''); setNamingNpc(true) }}
            className="min-h-9 flex-1 rounded-md bg-accent-pri px-2 py-1.5 text-xs font-medium text-canvas hover:bg-accent-hov sm:flex-none sm:px-3 sm:text-sm"
          >
            <span className="sm:hidden">+ NPC</span>
            <span className="hidden sm:inline">+ Adicionar NPC</span>
          </button>
          <button
            onClick={simulateDay}
            title="Invent one off-screen day for every NPC"
            className="min-h-9 flex-1 rounded-md border border-subtle px-2 py-1.5 text-xs text-secondary hover:bg-elevated sm:flex-none sm:px-3 sm:text-sm"
          >
            <span className="sm:hidden">⏩ Dia</span>
            <span className="hidden sm:inline">⏩ Simulate a day</span>
          </button>
          <button
            onClick={generateAll}
            title="Only NPCs that don't have a portrait yet. Saved faces stay."
            className="min-h-9 flex-1 rounded-md border border-subtle px-2 py-1.5 text-xs text-secondary hover:bg-elevated sm:flex-none sm:px-3 sm:text-sm"
          >
            <span className="sm:hidden">Retratos</span>
            <span className="hidden sm:inline">Generate missing portraits</span>
          </button>
        </div>
      </div>

      <div className="mb-3">
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="Buscar NPCs por nome ou descrição…"
          className="w-full rounded-xl border border-subtle bg-surface px-3 py-1.5 text-xs text-primary placeholder-muted outline-none focus:border-accent-pri transition"
        />
      </div>


      {npcs.length === 0 && (
        <p className="rounded-lg border border-dashed border-subtle p-4 text-sm text-muted">
          No NPCs yet. NPCs are fichas of type "character" — add one and
          generate its portrait.
        </p>
      )}

      <ul className="flex flex-col gap-2">
        {npcs.map((c) => {
          const job = latestJobFor(c.id)
          const showError = job && job.status === 'error' && !dismissed.has(job.id)
          return (
            <div key={c.id}>
              <NpcRow
                card={c}
                job={job}
                adventureId={adventure.id}
                peers={npcs}
                lifeNpc={lifeNpcs[c.id]}
                saving={savingId === c.id}
                enriching={enrichingId === c.id}
                resolving={resolvingId === c.id}
                regenerating={regeneratingId === c.id}
                onSave={save}
                onRegenerate={regenerate}
                onEnrich={enrich}
                onRegenerateField={regenerateFields}
                onRegenerateAll={regenerateAll}
                onUploadPhoto={uploadPhoto}
                onResolveLikeness={resolveLikeness}
                onDeleteReference={deleteReference}
                onDeletePortrait={deletePortrait}
                onPortraitFromPhoto={portraitFromPhoto}
                onGenerateTurnaround={generateTurnaround}
                onDelete={remove}
                voiceOptions={voiceOptions}
                onVoiceSaved={addVoice}
                onVoiceDeleted={removeVoice}
              />
              {showError && (
                <div className="mt-1 flex items-start justify-between gap-2 rounded-lg border border-danger-900 bg-danger-950/60 px-3 py-2 text-xs text-danger-300">
                  <span className="break-words">
                    {job.type === 'character_turnaround' ? '360° reference generation failed: ' : 'Portrait generation failed: '}
                    {job.error}
                  </span>
                  <button
                    onClick={() => dismissError(job.id)}
                    className="shrink-0 text-secondary hover:text-primary"
                    aria-label="Dispensar"
                  >
                    ✕
                  </button>
                </div>
              )}
            </div>
          )
        })}
      </ul>
      {webSources.length > 0 && (
        <div className="mt-3 rounded-xl border border-subtle bg-elevated/40 p-3">
          <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">
            Fontes da pesquisa
          </p>
          <ul className="space-y-1 text-xs text-secondary">
            {webSources.map((source, index) => (
              <li key={`${source.url}-${index}`}>
                <a
                  href={source.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-accent-pri underline hover:text-accent-hov"
                >
                  {source.title}
                </a>
                {source.snippet && <span className="block text-muted">{source.snippet}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
