import { useCallback, useEffect, useState } from 'react'

import {
  createSceneShare, listSceneShares, patchSceneShare, previewSceneShare, revokeSceneShare,
  setSceneSharePlayers,
} from '../api/community.js'
import Modal from './Modal.jsx'
import { useToast } from './Toast.jsx'
import {
  PLAYER_RULES, QUICK_RANGES, canTogglePublic, clampRange, lastTurns, rangeLabel, sceneLines,
  shareLinkNote, shareScope, shareUrl,
} from './sharedSceneView.js'

export const SHARE_SCENE_EVENT = 'aidl:share-scene'

const inputCls = 'w-full rounded-lg border border-subtle bg-elevated px-3 py-2 text-sm text-primary outline-none focus:border-accent-pri'

// Compartilhar cena: escolher os turnos, ver exatamente o que o link vai
// mostrar, criar o link e revogar. Montado uma vez no App; o menu da partida
// só dispara o evento `aidl:share-scene` com o id da aventura.
function ShareScene({ adventureId, onClose }) {
  const toast = useToast()
  const [meta, setMeta] = useState(null)
  const [range, setRange] = useState({ from: 0, to: 0 })
  const [preview, setPreview] = useState(null)
  const [previewError, setPreviewError] = useState('')
  const [title, setTitle] = useState('')
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    const next = await listSceneShares(adventureId)
    setMeta(next)
    return next
  }, [adventureId])

  useEffect(() => {
    load()
      .then((next) => {
        if (next.last_seq != null) setRange(lastTurns(5, next.first_seq, next.last_seq, next.max_turns))
      })
      .catch((error) => { toast(error.message); onClose() })
  }, [load]) // eslint-disable-line react-hooks/exhaustive-deps

  // A prévia acompanha a faixa (com um respiro enquanto a pessoa digita).
  useEffect(() => {
    if (!meta || meta.last_seq == null || meta.can_share === false) return undefined
    let cancel = false
    const timer = setTimeout(() => {
      previewSceneShare(adventureId, range.from, range.to)
        .then((next) => { if (!cancel) { setPreview(next); setPreviewError('') } })
        .catch((error) => { if (!cancel) { setPreview(null); setPreviewError(error.message) } })
    }, 250)
    return () => { cancel = true; clearTimeout(timer) }
  }, [adventureId, meta, range.from, range.to])

  const setBound = (key, value) => {
    const next = { ...range, [key]: value === '' ? '' : Number(value) }
    setRange(next)
  }
  const settle = () => setRange(clampRange(range.from, range.to, meta.first_seq, meta.last_seq, meta.max_turns))

  const copy = async (path) => {
    const url = shareUrl(window.location.origin, path)
    try {
      await navigator.clipboard.writeText(url)
      toast('Link copiado.')
    } catch {
      toast(url)
    }
  }

  const run = async (fn) => {
    setBusy(true)
    try {
      await fn()
      await load()
    } catch (error) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }

  const create = () => run(async () => {
    const fixed = clampRange(range.from, range.to, meta.first_seq, meta.last_seq, meta.max_turns)
    const share = await createSceneShare(adventureId, {
      from_seq: fixed.from, to_seq: fixed.to, title, public: open && shareScope(meta).canPublic,
    })
    setTitle('')
    await copy(share.path)
  })

  if (!meta) {
    return <Modal title="Compartilhar cena" onClose={onClose}><p className="text-sm text-muted">Carregando…</p></Modal>
  }
  const scope = shareScope(meta)
  const links = meta.shares.length > 0 && (
    <div>
      <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">Links ativos</div>
      <ul className="flex flex-col gap-2">
        {meta.shares.map((share) => (
          <li key={share.token} className="flex flex-wrap items-center gap-2 rounded-lg border border-subtle p-2 text-sm">
            <span className="min-w-0 flex-1">
              <span className="block truncate text-primary">{share.title || rangeLabel(share.from_seq, share.to_seq)}</span>
              <span className="text-xs text-muted">{shareLinkNote(share, scope)}</span>
            </span>
            {!share.paused && (
              <>
                <button type="button" onClick={() => copy(share.path)} className="rounded-lg border border-subtle px-3 py-1.5 text-xs text-secondary hover:bg-elevated">Copiar</button>
                <a href={share.path} target="_blank" rel="noreferrer" className="rounded-lg border border-subtle px-3 py-1.5 text-xs text-secondary hover:bg-elevated">Abrir</a>
              </>
            )}
            {canTogglePublic(share) && (
              <button
                type="button"
                disabled={busy}
                onClick={() => run(() => patchSceneShare(adventureId, share.token, { public: !share.public }))}
                className="rounded-lg border border-subtle px-3 py-1.5 text-xs text-secondary hover:bg-elevated disabled:opacity-50"
              >
                {share.public ? 'Exigir login' : 'Tornar público'}
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => run(async () => { await revokeSceneShare(adventureId, share.token); toast('Link revogado.') })}
              className="rounded-lg border border-danger-900 px-3 py-1.5 text-xs text-danger-300 hover:bg-danger-950 disabled:opacity-50"
            >
              Revogar
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
  const playersRule = scope.owner && (
    <label className="flex flex-col gap-1 text-xs text-muted" data-testid="share-players-rule">
      Jogadores da mesa
      <select
        value={meta.players || 'accounts'}
        disabled={busy}
        onChange={(event) => run(() => setSceneSharePlayers(adventureId, event.target.value))}
        className={inputCls}
      >
        {PLAYER_RULES.map((rule) => <option key={rule.value} value={rule.value}>{rule.label}</option>)}
      </select>
      <span>Eles só compartilham cenas de que participaram, e você é avisado a cada link.</span>
    </label>
  )
  if (!scope.canShare || !scope.hasTurns) {
    return (
      <Modal title="Compartilhar cena" onClose={onClose}>
        <div className="flex flex-col gap-4" data-testid="share-scene">
          <p className="text-sm text-muted">{scope.blocked || scope.empty}</p>
          {playersRule}
          {links}
        </div>
      </Modal>
    )
  }
  const lines = preview ? sceneLines(preview.beats) : []
  return (
    <Modal title="Compartilhar cena" onClose={onClose} wide minimizable={false}>
      <div className="flex flex-col gap-4" data-testid="share-scene">
        <p className="text-sm text-secondary">{scope.intro}</p>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-[7rem_7rem_1fr]">
          <label className="flex flex-col gap-1 text-xs text-muted">
            Do turno
            <input
              type="number" min={meta.first_seq} max={meta.last_seq} value={range.from}
              data-testid="share-from"
              onChange={(event) => setBound('from', event.target.value)} onBlur={settle} className={inputCls}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted">
            Até o turno
            <input
              type="number" min={meta.first_seq} max={meta.last_seq} value={range.to}
              data-testid="share-to"
              onChange={(event) => setBound('to', event.target.value)} onBlur={settle} className={inputCls}
            />
          </label>
          <div className="col-span-2 flex flex-wrap items-end gap-1 sm:col-span-1">
            {QUICK_RANGES.map((count) => (
              <button
                key={count}
                type="button"
                onClick={() => setRange(lastTurns(count, meta.first_seq, meta.last_seq, meta.max_turns))}
                className="min-h-9 rounded-full border border-subtle px-3 py-1 text-xs text-secondary hover:bg-elevated"
              >
                Últimos {count}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-lg border border-subtle bg-canvas p-3" data-testid="share-preview">
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">
            Prévia · {preview ? rangeLabel(preview.from_seq, preview.to_seq) : '…'}
          </div>
          {previewError ? (
            <p className="text-sm text-danger-300">{previewError}</p>
          ) : !preview ? (
            <p className="text-sm text-muted">Montando a prévia…</p>
          ) : (
            <div className="flex max-h-56 flex-col gap-2 overflow-y-auto pr-1 text-sm">
              {lines.map((line) => (
                <p key={line.key} className={line.kind === 'player' ? 'text-accent-pri' : 'text-primary'}>
                  {line.kind === 'player' && line.showSpeaker && <span className="font-semibold">{line.speaker}: </span>}
                  {line.text}
                </p>
              ))}
              <p className="text-xs text-muted">
                {preview.beats.filter((beat) => beat.image_id).length} imagem(ns) de cena neste trecho.
              </p>
            </div>
          )}
        </div>

        <div className="grid gap-2 sm:grid-cols-[1fr_auto]">
          <input
            aria-label="Título do trecho"
            maxLength={120}
            value={title}
            placeholder="Título do trecho (opcional)"
            onChange={(event) => setTitle(event.target.value)}
            className={inputCls}
          />
          <button
            type="button"
            data-testid="share-create"
            disabled={busy || !preview}
            onClick={create}
            className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
          >
            Criar link
          </button>
        </div>
        {scope.canPublic ? (
          <label className="flex min-h-9 items-center gap-2 text-sm text-primary">
            <input type="checkbox" checked={open} onChange={(event) => setOpen(event.target.checked)} />
            Público: abre sem login
            <span className="text-xs text-muted">(desmarcado, só contas deste servidor veem)</span>
          </label>
        ) : (
          <p className="text-xs text-muted">Nesta mesa, o seu link abre só para contas deste servidor.</p>
        )}
        {playersRule}

        {links}
      </div>
    </Modal>
  )
}

export default function SceneShareHost() {
  const [adventureId, setAdventureId] = useState('')

  useEffect(() => {
    const onOpen = (event) => setAdventureId(String(event.detail?.adventureId || ''))
    window.addEventListener(SHARE_SCENE_EVENT, onOpen)
    return () => window.removeEventListener(SHARE_SCENE_EVENT, onOpen)
  }, [])

  if (!adventureId) return null
  return <ShareScene key={adventureId} adventureId={adventureId} onClose={() => setAdventureId('')} />
}
