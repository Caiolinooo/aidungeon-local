import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { useToast } from '../Toast.jsx'
import NpcVoicePreview from './NpcVoicePreview.jsx'
import { firstVideoFrame } from './videoReference.js'

const field = 'w-full min-w-0 rounded-md border border-subtle bg-surface px-2 py-1.5 text-sm text-primary'
const label = 'flex min-w-0 flex-col gap-1 text-xs text-secondary'
const button = 'min-h-9 rounded-md border border-subtle px-2.5 py-1 text-xs text-secondary hover:bg-elevated disabled:opacity-50'
const primary = 'min-h-9 rounded-md bg-accent-pri px-3 py-1 text-xs font-medium text-canvas hover:bg-accent-hov disabled:opacity-50'
const states = {
  idle: 'Sem preparo', pending: 'Na fila', preparing: 'Preparando', running: 'Preparando',
  done: 'Ficha preparada', error: 'Falha no preparo', canceled: 'Preparo cancelado',
}
const active = (entry) => ['pending', 'preparing', 'running'].includes(entry.preparation?.status)
const photoLabels = {
  image: 'Foto de referência pública', upload: 'Referência visual enviada', unavailable: 'Foto pública indisponível',
  minor: 'Foto pública indisponível para menores',
}

const identityLabels = { public: 'Figura pública', private: 'Pessoa privada', fictional: 'Personagem fictício' }

function initialMode(entry) {
  return entry?.identity_mode || (entry?.public_figure ? 'public' : 'auto')
}

function ReferenceHelp() {
  return <div className="space-y-1 rounded-md border border-subtle p-2 text-xs text-secondary">
    <p className="font-semibold">O personagem precisa de referências</p>
    <p>Adicione um link público do Facebook, Instagram ou de outro site, envie uma foto ou um quadro de vídeo, ou descreva a aparência ou personalidade.</p>
    <p>Se o perfil exigir login, envie também uma foto ou descrição.</p>
  </div>
}

function webUrl(value) {
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && !url.port ? url.href : ''
  } catch {
    return ''
  }
}

function errorMessage(err) {
  return err.status === 403 ? 'Sua conta não tem permissão para esta ação.' : err.message
}

function CatalogForm({ entry, adventureId, npcs = [], voiceOptions, onSaved, onClose }) {
  const [original] = useState(entry)
  const [sourceId, setSourceId] = useState('')
  const [name, setName] = useState(entry?.name || '')
  const [brief, setBrief] = useState(entry?.brief || '')
  const [description, setDescription] = useState(entry?.reference_description || '')
  const [voice, setVoice] = useState(entry?.voice || '')
  const [references, setReferences] = useState((entry?.references || []).join('\n'))
  const [identityMode, setIdentityMode] = useState(initialMode(entry))
  const [prepare, setPrepare] = useState(entry?.auto_prepare ?? true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const needsReferences = entry?.identity_status === 'needs_references'
  const missingInput = !entry && ((!name.trim() && !brief.trim()) || (sourceId && !brief.trim()))

  function changeSource(id) {
    const card = npcs.find((npc) => npc.id === id)
    setSourceId(id)
    setName(card?.title || '')
    setVoice(voiceOptions.some((item) => item.id === card?.voice) ? card.voice : '')
    setBrief('')
    setReferences('')
    setIdentityMode('auto')
    setError('')
  }

  async function save(event) {
    event.preventDefault()
    const urls = references.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
    if (urls.length > 12 || urls.some((url) => !webUrl(url))) {
      setError('Informe até 12 links públicos HTTPS, um por linha, sem credenciais.')
      return
    }
    setError('')
    setBusy(true)
    try {
      const fields = { brief: brief.trim(), references: urls, voice }
      if (entry) {
        const patch = {}
        if (fields.brief !== original.brief) patch.brief = fields.brief
        if (description.trim() !== (original.reference_description || '')) patch.reference_description = description.trim()
        if (voice !== original.voice) patch.voice = voice
        if (JSON.stringify(urls) !== JSON.stringify(original.references)) patch.references = urls
        if (identityMode !== initialMode(original)) patch.identity_mode = identityMode
        if (prepare !== original.auto_prepare) patch.auto_prepare = prepare
        onSaved(Object.keys(patch).length ? await api.updateCatalogCharacter(entry.id, patch) : entry)
      } else {
        onSaved(await api.createCatalogCharacter({
          ...fields, name: name.trim(), identity_mode: identityMode, prepare,
          ...(sourceId && { source_adventure_id: adventureId, source_card_id: sourceId }),
        }))
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={save}>
      <fieldset disabled={busy} className="grid min-w-0 gap-3 rounded-lg border border-subtle bg-elevated/40 p-3">
        <legend className="px-1 text-sm font-semibold">{entry ? 'Editar perfil' : 'Cadastrar personagem'}</legend>
        {!entry && npcs.length > 0 && (
          <label className={label}>
            Origem
            <select className={field} value={sourceId} onChange={(e) => changeSource(e.target.value)}>
              <option value="">Criar do zero</option>
              <optgroup label="Salvar NPC desta aventura">
                {npcs.map((npc) => <option key={npc.id} value={npc.id}>{npc.title}</option>)}
              </optgroup>
            </select>
          </label>
        )}
        {needsReferences && <ReferenceHelp />}
        {!entry && !sourceId && <p className="text-xs text-muted">Você pode começar pelo nome ou pela descrição.</p>}
        {!entry && <label className={label}>Nome ou pedido
          <input className={field} required={!brief.trim()} maxLength={160} placeholder="Crie a cantora Anita do Brasil"
            value={name} onChange={(e) => setName(e.target.value)} />
        </label>}
        <label className={label}>Descrição para todas as aventuras
          <textarea className={field} rows={2} required={Boolean(sourceId) || (!entry && !name.trim())} maxLength={4000}
            placeholder={sourceId ? 'Descreva o NPC fora da história de origem' : 'Descreva quem você quer criar, a aparência ou a personalidade'}
            value={brief} onChange={(e) => setBrief(e.target.value)} />
        </label>
        {entry && (needsReferences || entry.identity_kind === 'private' || description || original.reference_description) &&
          <label className={label}>Referência de aparência ou personalidade
            <textarea className={field} rows={2} maxLength={2000} value={description}
              placeholder="Ex.: tem cabelo cacheado e costuma fazer piadas quando fica nervosa."
              onChange={(e) => setDescription(e.target.value)} />
          </label>}
        <label className={label}>Tipo de personagem
          <select className={field} value={identityMode} onChange={(e) => setIdentityMode(e.target.value)}>
            <option value="auto">Identificar automaticamente</option>
            {Object.entries(identityLabels).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>
        </label>
        <label className={label}>Links públicos HTTPS (um por linha)
          <textarea className={field} rows={2} placeholder="https://…" value={references}
            onChange={(e) => setReferences(e.target.value)} />
        </label>
        <div className="flex items-end gap-2">
          <label className={`${label} flex-1`}>Voz
            <select className={field} value={voice} onChange={(e) => setVoice(e.target.value)}>
              <option value="">Automática</option>
              {voiceOptions.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              {voice && !voiceOptions.some((item) => item.id === voice) && <option value={voice}>{voice}</option>}
            </select>
          </label>
          <NpcVoicePreview name={name} description={brief} voice={voice} />
        </div>
        <label className="flex items-start gap-2 text-xs text-secondary">
          <input className="mt-0.5" type="checkbox" checked={prepare} onChange={(e) => setPrepare(e.target.checked)} />
          {needsReferences ? 'Verificar links e preparar a ficha quando houver referências suficientes' : 'Preparar e revisar referências em segundo plano'}
        </label>
        {busy && <p role="status" className="text-xs text-secondary">Analisando o pedido e salvando o perfil…</p>}
        {error && <p role="alert" className="text-xs text-danger-400">{error}</p>}
        <div className="flex flex-wrap gap-2">
          <button className={primary} disabled={missingInput}>
            {busy ? 'Salvando…' : entry ? 'Salvar alterações' : 'Salvar no catálogo'}
          </button>
          <button className={button} type="button" onClick={onClose}>Cancelar</button>
        </div>
      </fieldset>
    </form>
  )
}

function CatalogEntry({ entry, adventure, canCast, justCreated, voiceOptions, onChange, onCast, onRefresh }) {
  const toast = useToast()
  const [memoryId, setMemoryId] = useState('')
  const [busy, setBusy] = useState('')
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState('')
  const photoRef = useRef(null)
  const videoRef = useRef(null)
  const instances = entry.instances || []
  const present = instances.some((row) => row.adventure_id === adventure?.id)
  const origins = canCast ? instances.filter((row) => row.adventure_id !== adventure.id) : []
  const sourceId = origins.some((row) => row.card_id === memoryId) ? memoryId : ''
  const status = entry.preparation?.status || 'idle'
  const needsReferences = entry.identity_status === 'needs_references'
  const identityUrl = webUrl(entry.identity_url)
  const sources = (entry.sources || []).filter((s) => webUrl(s.url))
  const listed = new Set(sources.map((s) => webUrl(s.url)))
  for (const url of entry.references || []) {
    if (webUrl(url) && !listed.has(webUrl(url))) sources.push({ url, status: 'link_only' })
  }
  const voiceName = voiceOptions.find((item) => item.id === entry.voice)?.name || entry.voice
  const profile = entry.profile || entry.brief
  const media = [
    entry.portrait?.id && 'retrato',
    (entry.turnaround?.design_sheet_image_id || entry.turnaround?.sheet_image_id) && 'folha de referências',
    entry.turnaround?.clip_image_id && 'vídeo 360°',
  ].filter(Boolean)
  const researched = entry.researched_at && new Date(entry.researched_at)

  async function act(action, operation) {
    setError('')
    setBusy(action)
    try {
      await operation()
      onRefresh()
    } catch (err) {
      setError(errorMessage(err))
      if (err.status === 403 || err.status === 404 || err.status === 409) onRefresh()
    } finally {
      setBusy('')
    }
  }

  async function cast() {
    const card = await api.castCatalogCharacter(adventure.id, entry.id, sourceId)
    onCast(entry, card)
    toast(`${card.title || entry.name} entrou nesta aventura.`, 'ok')
  }

  function upload(event, isVideo) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    act(isVideo ? 'video' : 'photo', async () => {
      const image = isVideo ? await firstVideoFrame(file) : file
      const isPublic = entry.identity_kind ? entry.identity_kind === 'public' : entry.public_figure
      await api.uploadReference(entry.studio_adventure_id, entry.studio_card_id, image, isPublic ? 'real_person' : 'reference')
      toast(isVideo ? 'Primeiro quadro do vídeo salvo como referência.' : 'Foto salva para as próximas aventuras.', 'ok')
    })
  }

  return (
    <details className="rounded-lg border border-subtle bg-surface/50 px-3 py-2" open={justCreated || undefined}>
      <summary className="cursor-pointer break-words text-sm font-semibold">
        {entry.name}{' '}
        <span className="ml-2 text-xs font-normal text-muted">
          {present ? 'Nesta aventura · ' : ''}{needsReferences ? 'Precisa de referências' : states[status] || status}
        </span>
      </summary>
      <div className="mt-3 grid min-w-0 gap-2">
        {editing ? (
          <CatalogForm entry={entry} voiceOptions={voiceOptions} onClose={() => setEditing(false)}
            onSaved={(updated) => {
              onChange(updated)
              setEditing(false)
              onRefresh()
              toast('Perfil atualizado para as próximas aventuras.', 'ok')
            }} />
        ) : <>
          {needsReferences && <ReferenceHelp />}
          {entry.identity_kind === 'public' && identityUrl
            ? <p className="text-sm text-secondary">Figura pública identificada como <strong>{entry.name}</strong>.{' '}
              <a href={identityUrl} target="_blank" rel="noreferrer" className="break-all text-accent-pri underline">
                Ver fonte em {new URL(identityUrl).hostname}
              </a>
            </p>
            : identityLabels[entry.identity_kind] && <p className="text-xs text-secondary">{identityLabels[entry.identity_kind]}</p>}
          {profile && <p className="whitespace-pre-line break-words text-sm text-secondary">{profile}</p>}
          {needsReferences && entry.references?.length > 0 && active(entry) && <p role="status" className="text-xs text-muted">
            {status === 'pending' ? 'Os links aguardam verificação em segundo plano.' : 'Verificando se os links contêm informações sobre o personagem…'}
          </p>}
          {!needsReferences && status === 'pending' && <p className="text-xs text-muted">
            {adventure ? 'O preparo aguarda você sair da tela da aventura e o jogo ficar ocioso.' : 'O preparo começa quando o jogo fica ocioso.'}
          </p>}
          {media.length > 0 && <p className="text-xs text-secondary">Mídia disponível · {media.join(', ')}</p>}
          {photoLabels[entry.photo_status] && <p className="text-xs text-secondary">{photoLabels[entry.photo_status]}</p>}
          {voiceName && <div className="flex items-center gap-2 text-xs text-secondary">
            <span>Voz · {voiceName}</span>
            <NpcVoicePreview name={entry.name} description={entry.brief} voice={entry.voice}
              adventureId={entry.studio_adventure_id} />
          </div>}
          {entry.career?.length > 0 && <div>
            <p className="text-xs font-semibold">Carreira</p>
            <ul className="list-disc space-y-1 break-words pl-4 text-xs text-secondary">
              {entry.career.map((item, i) => <li key={i}>{item.fact}{' '}
                {webUrl(item.url) && <a href={webUrl(item.url)} target="_blank" rel="noreferrer" className="text-accent-pri underline">Fonte</a>}
              </li>)}
            </ul>
          </div>}
          {sources.length > 0 && <div>
            <p className="text-xs font-semibold">Referências
              {researched && Number.isFinite(researched.getTime()) && <time className="font-normal text-muted" dateTime={entry.researched_at}>
                {' · '}{researched.toLocaleDateString('pt-BR')}
              </time>}
            </p>
            <ul className="list-disc space-y-1 break-words pl-4 text-xs">
              {sources.map((s, i) => <li key={`${s.url}-${i}`}>
                <a href={webUrl(s.url)} target="_blank" rel="noreferrer" className="text-accent-pri underline">{s.title || s.url}</a>
                {s.status === 'link_only' && <span className="text-muted"> · Link salvo</span>}
                {s.status === 'unavailable' && <span className="text-muted"> · Leitura indisponível</span>}
                {s.status === 'read' && <span className="text-muted"> · Consultada</span>}
              </li>)}
            </ul>
          </div>}
          {entry.preparation?.error && <p className="break-words text-xs text-danger-400">{entry.preparation.error}</p>}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={button} disabled={!!busy} onClick={() => setEditing(true)}>
              {needsReferences ? 'Adicionar links ou descrição' : 'Editar perfil'}
            </button>
            {entry.identity_kind === 'unknown' && <button type="button" className={button} disabled={!!busy}
              onClick={() => act('identify', async () => onChange(await api.updateCatalogCharacter(entry.id, { identity_mode: initialMode(entry) })))}>
              {busy === 'identify' ? 'Identificando…' : 'Tentar identificar novamente'}
            </button>}
            {!needsReferences && <button type="button" className={button} disabled={!!busy || active(entry)}
              onClick={() => act('prepare', async () => onChange(await api.prepareCatalogCharacter(entry.id)))}>
              {busy === 'prepare' || active(entry) ? 'Preparando…' : !entry.auto_prepare ? 'Ativar preparo automático' : 'Preparar novamente'}
            </button>}
            <input ref={photoRef} type="file" className="hidden" accept="image/jpeg,image/png,image/webp" onChange={(e) => upload(e, false)} />
            <button type="button" className={button} disabled={!!busy} onClick={() => photoRef.current?.click()}>
              {busy === 'photo' ? 'Enviando…' : 'Enviar foto de referência'}
            </button>
            <input ref={videoRef} type="file" className="hidden" accept="video/*" onChange={(e) => upload(e, true)} />
            <button type="button" className={button} disabled={!!busy} onClick={() => videoRef.current?.click()}>
              {busy === 'video' ? 'Processando quadro…' : 'Enviar primeiro quadro de um vídeo'}
            </button>
          </div>
          {canCast && !present && !needsReferences && <div className="grid gap-2 border-t border-subtle pt-2">
            <p className="text-xs text-muted">A aventura recebe uma cópia da ficha e das referências prontas agora.</p>
            {origins.length > 0 && <label className={label}>Memórias ao entrar
              <select className={field} value={sourceId} disabled={!!busy} onChange={(e) => setMemoryId(e.target.value)}>
                <option value="">Começar sem memórias anteriores</option>
                {origins.map((row) => <option key={row.card_id} value={row.card_id}>Copiar de {row.title || 'Aventura sem título'}</option>)}
              </select>
            </label>}
            {sourceId && <p className="text-xs text-secondary">As memórias serão copiadas uma vez. Depois, cada aventura terá suas próprias memórias.</p>}
            <button type="button" disabled={!!busy} className={primary} onClick={() => act('cast', cast)}>
              {busy === 'cast' ? 'Adicionando…' : 'Adicionar a esta aventura'}
            </button>
          </div>}
          {error && <p role="alert" className="text-xs text-danger-400">{error}</p>}
        </>}
      </div>
    </details>
  )
}

export default function CharacterCatalog({ adventure, canCast = false, cards = [], voiceOptions }) {
  const [open, setOpen] = useState(false)
  const [entries, setEntries] = useState(null)
  const [creating, setCreating] = useState(false)
  const [createdId, setCreatedId] = useState('')
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const toast = useToast()
  const refresh = () => setRevision((current) => current + 1)

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    let timer
    async function load() {
      try {
        const rows = await api.listCharacterCatalog({ signal: controller.signal })
        if (controller.signal.aborted) return
        setEntries(rows)
        setError('')
        if (rows.some(active)) timer = setTimeout(load, 4000)
      } catch (err) {
        if (controller.signal.aborted) return
        if (err.status === 403) setEntries(null)
        setError(errorMessage(err))
      }
    }
    load()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [open, revision])

  function update(entry) {
    setEntries((rows) => [entry, ...(rows || []).filter((row) => row.id !== entry.id)])
  }

  function created(entry) {
    update(entry)
    setCreatedId(entry.id)
    setCreating(false)
    toast(`${entry.name} foi salvo no catálogo.`, 'ok')
    refresh()
  }

  function cast(entry, card) {
    update({ ...entry, instances: [...(entry.instances || []), {
      adventure_id: adventure.id, card_id: card.id, title: adventure.title,
    }] })
    window.dispatchEvent(new CustomEvent('aidungeon-cards-sync', { detail: { adventureId: adventure.id } }))
  }

  const saved = new Set((entries || []).flatMap((entry) => (entry.instances || [])
    .filter((row) => row.adventure_id === adventure?.id).map((row) => row.card_id)))
  const npcs = canCast ? cards.filter((card) => card.type === 'character' && !card.player_username && !saved.has(card.id)) : []
  return (
    <details className="mb-3 rounded-xl border border-subtle bg-surface p-3"
      onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer text-sm font-semibold">{adventure ? 'Catálogo de personagens' : 'Meus personagens'}</summary>
      <div className="mt-3 grid min-w-0 gap-2">
        {error && <div className="flex items-center justify-between gap-2">
          <p role="alert" className="text-xs text-danger-400">{error}</p>
          <button type="button" className={button} onClick={refresh}>Tentar novamente</button>
        </div>}
        {!error && !entries && <p className="text-xs text-muted" role="status">Carregando catálogo…</p>}
        {entries && <>
          {adventure && !canCast && <p className="text-xs text-muted">Somente o dono da aventura pode vincular NPCs ao elenco dela.</p>}
          {creating ? <CatalogForm adventureId={adventure?.id} npcs={npcs} voiceOptions={voiceOptions}
            onSaved={created} onClose={() => setCreating(false)} />
            : <button type="button" className={button} onClick={() => setCreating(true)}>Cadastrar personagem</button>}
          {entries.length === 0 && !creating && <p className="text-xs text-muted">Cadastre seu primeiro personagem para usá-lo em outras aventuras.</p>}
          {entries.map((entry) => <CatalogEntry key={entry.id} entry={entry} adventure={adventure} canCast={canCast}
            justCreated={entry.id === createdId} voiceOptions={voiceOptions}
            onChange={update} onCast={cast} onRefresh={refresh} />)}
        </>}
      </div>
    </details>
  )
}
