import { useCallback, useEffect, useId, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ExternalLink } from 'lucide-react'

import { api } from '../api.js'
import {
  addScenarioMod, applyMod, deleteMod, duplicateMod, generateMod, getModTargets, importVoyageMod, listMods,
  previewAdventureMod, previewScenarioMod, removeAdventureMod, removeScenarioMod, updateMod,
} from '../api/mods.js'
import { contentChips } from '../components/modContents.js'
import ModPreview from '../components/ModPreview.jsx'
import { Field, btnPrimary, btnRow, btnRowDanger, btnSecondary, inputCls as fieldCls } from '../components/modalUi.jsx'
import VoyageBrowser, { DetailDialog, inputCls } from '../components/VoyageBrowser.jsx'
import VoyageKey from '../components/VoyageKey.jsx'

function Chips({ rows }) {
  if (!rows.length) return null
  return (
    <div className="flex flex-wrap gap-1">
      {rows.map((row) => (
        <span key={row} className="rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-300">{row}</span>
      ))}
    </div>
  )
}

function TargetList({ title, empty, rows, busy, onLabel, offLabel, onToggle }) {
  const [filter, setFilter] = useState('')
  const needle = filter.trim().toLowerCase()
  const shown = rows.filter((row) => !needle || row.title.toLowerCase().includes(needle))
  return (
    <section>
      <div className="mb-1 flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        {rows.length > 6 && (
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="Filtrar"
            aria-label={`Filtrar ${title}`}
            className="w-36 rounded-lg border border-zinc-700 bg-zinc-800 px-2 py-1 text-xs outline-none focus:border-emerald-600"
          />
        )}
      </div>
      {rows.length === 0 ? <p className="text-sm text-zinc-500">{empty}</p> : (
        <ul className="max-h-44 divide-y divide-zinc-800 overflow-y-auto rounded-lg border border-zinc-800">
          {shown.map((row) => (
            <li key={row.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
              <span className="min-w-0 truncate">{row.title || 'Sem título'}</span>
              <button
                disabled={busy}
                onClick={() => onToggle(row)}
                className={`shrink-0 rounded-lg px-2 py-1 text-xs font-semibold disabled:opacity-50 ${row.mod_version_id
                  ? 'border border-zinc-700 text-zinc-300 hover:border-red-700 hover:text-red-300'
                  : 'bg-emerald-700 text-white hover:bg-emerald-600'}`}
              >
                {row.mod_version_id ? offLabel : onLabel}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ModDialog({ mod, me, onClose, onChanged, onOpen }) {
  const [targets, setTargets] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  // Prévia antes de ligar ou instalar: { preview, confirm, label }.
  const [pending, setPending] = useState(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const latest = mod.versions?.[mod.versions.length - 1]
  const mine = Boolean(me && (me.admin || me.user === mod.owner))

  const load = useCallback(
    () => getModTargets(mod.id).then(setTargets).catch((err) => setError(err.message)),
    [mod.id],
  )
  useEffect(() => { load() }, [load])

  async function run(operation) {
    setBusy(true)
    setError('')
    try {
      await operation()
      await load()
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }

  return (
    <DetailDialog label={mod.title} onClose={onClose} testId="mod-dialog">
      <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
        <span>por {mod.owner || 'sem dono'}</span>
        <span>· v{latest?.version || 1}</span>
        <span className="rounded-full border border-zinc-700 px-2 py-0.5">
          {mod.visibility === 'private' ? 'Privado' : 'Público'}
        </span>
        {mine && (
          <button
            disabled={busy}
            className="text-emerald-400 hover:underline disabled:opacity-50"
            onClick={() => run(async () => {
              await updateMod(mod.id, { visibility: mod.visibility === 'private' ? 'public' : 'private' })
              await onChanged()
            })}
          >
            {mod.visibility === 'private' ? 'Tornar público' : 'Tornar privado'}
          </button>
        )}
        <button
          disabled={busy}
          className="text-emerald-400 hover:underline disabled:opacity-50"
          onClick={() => run(async () => {
            const made = await duplicateMod(mod.id)
            await onChanged()
            onOpen(made.mod.id)
          })}
        >
          Duplicar
        </button>
        {mine && !confirmDelete && (
          <button disabled={busy} className="text-red-400 hover:underline disabled:opacity-50" onClick={() => setConfirmDelete(true)}>
            Apagar
          </button>
        )}
      </div>
      {confirmDelete && (
        <div role="alertdialog" aria-label="Apagar mod" className="flex flex-wrap items-center gap-3 rounded-lg border border-red-900 bg-red-950/30 p-3 text-sm">
          <span className="min-w-0 flex-1 text-zinc-200">
            O mod sai do catálogo. Aventuras e mundos que já usam continuam com ele.
          </span>
          <button disabled={busy} className={btnRow} onClick={() => setConfirmDelete(false)}>
            Cancelar
          </button>
          <button
            disabled={busy}
            className={btnRowDanger}
            onClick={() => run(async () => { await deleteMod(mod.id); await onChanged(); onClose() })}
          >
            Apagar mod
          </button>
        </div>
      )}
      {pending && (
        <ModPreview
          preview={pending.preview}
          busy={busy}
          confirmLabel={pending.label}
          onCancel={() => setPending(null)}
          onConfirm={() => run(async () => { await pending.confirm(); setPending(null) })}
        />
      )}
      <Chips rows={contentChips(mod.contents)} />
      <p className="whitespace-pre-line break-words text-sm text-zinc-300">
        {mod.description || 'Sem descrição.'}
      </p>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {!targets && !error && <p role="status" className="text-sm text-zinc-400">Carregando…</p>}
      {targets && latest && (
        <>
          <TargetList
            title="Mundos"
            empty="Você ainda não tem mundos. Crie ou importe um no Catálogo."
            rows={targets.scenarios}
            busy={busy}
            onLabel="Ligar ao mundo"
            offLabel="Desligar"
            onToggle={(row) => run(async () => {
              if (row.mod_version_id) return removeScenarioMod(row.id, row.mod_version_id)
              setPending({
                preview: await previewScenarioMod(row.id, latest.id),
                label: `Ligar a ${row.title || 'este mundo'}`,
                confirm: () => addScenarioMod(row.id, latest.id),
              })
            })}
          />
          <p className="-mt-2 text-xs text-zinc-500">
            Mod ligado a um mundo já vem instalado em toda aventura nova criada dele.
          </p>
          <TargetList
            title="Aventuras em andamento"
            empty="Você ainda não tem aventuras."
            rows={targets.adventures}
            busy={busy}
            onLabel="Instalar"
            offLabel="Remover"
            onToggle={(row) => run(async () => {
              if (row.mod_version_id) return removeAdventureMod(row.id, row.mod_version_id)
              setPending({
                preview: await previewAdventureMod(row.id, latest.id),
                label: `Instalar em ${row.title || 'esta aventura'}`,
                confirm: () => applyMod(row.id, latest.id),
              })
            })}
          />
        </>
      )}
    </DetailDialog>
  )
}

function GenerateDialog({ seed, hasKey, onClose, onCreated }) {
  const [title, setTitle] = useState(seed?.title || '')
  const [description, setDescription] = useState(seed?.description || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const formId = useId()

  async function importOriginal() {
    setBusy(true)
    setError('')
    try {
      const made = await importVoyageMod({ url: seed.url, title: title.trim(), description: description.trim() })
      onCreated(made.mod)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const made = await generateMod({ title: title.trim(), description: description.trim(), source: seed?.url || '' })
      onCreated(made.mod)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <DetailDialog
      item={seed?.genres ? seed : null}
      label={seed ? seed.title : 'Criar mod com IA'}
      onClose={onClose}
      testId="mod-generate-dialog"
      footer={(
        <>
          <button type="button" onClick={onClose} className={btnSecondary}>Cancelar</button>
          <button
            type="submit"
            form={formId}
            disabled={busy || !title.trim() || description.trim().length < 20}
            className={seed?.url ? btnSecondary : btnPrimary}
          >
            {busy ? 'Aguarde… pode levar um minuto' : 'Gerar mod com minha IA'}
          </button>
        </>
      )}
    >
      {seed?.url && (
        <div data-testid="mod-import-original" className="flex flex-col gap-2 rounded-xl border border-emerald-900 bg-emerald-950/30 p-3">
          <p className="text-sm text-zinc-300">
            Traz o mod de verdade pela API oficial do Voyage: instruções, gatilhos, contadores, lore e
            listas de nomes. O que o jogo daqui não tem fica de fora e aparece na descrição do mod.
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={busy || !hasKey}
              onClick={importOriginal}
              className={btnPrimary}
            >
              {busy ? 'Aguarde…' : 'Importar o mod original'}
            </button>
            {!hasKey && (
              <span className="text-xs text-zinc-500">Salve a chave do Voyage Studio no topo desta aba.</span>
            )}
          </div>
        </div>
      )}
      <form id={formId} onSubmit={submit} className="flex flex-col gap-4">
        <p className="text-sm text-secondary">
          {seed?.url ? 'Ou refaça o mod pela descrição: a' : 'A'} IA do jogo lê a descrição e monta um mod seu,
          com instruções ao narrador, gatilhos e trocas de nomes. {seed?.url
            ? 'O catálogo público só mostra o começo da descrição: cole a descrição completa abaixo para o mod sair mais fiel.'
            : 'Descreva o comportamento que você quer: quando acontece e o que o narrador deve fazer.'}
        </p>
        <Field label="Nome do mod">
          <input
            required
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            aria-label="Nome do mod"
            maxLength={120}
            className={fieldCls}
          />
        </Field>
        <Field label="Descrição do mod" hint="Pelo menos 20 caracteres: quando acontece e o que o narrador deve fazer.">
          <textarea
            required
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            aria-label="Descrição do mod"
            rows={8}
            minLength={20}
            maxLength={12000}
            className={`${fieldCls} resize-y`}
          />
        </Field>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {seed?.url && (
          <a href={seed.url} target="_blank" rel="noreferrer" className="inline-flex min-h-9 items-center gap-1.5 self-start text-sm text-emerald-400 hover:underline">
            Abrir no Voyage
            <ExternalLink className="h-4 w-4" aria-hidden="true" />
          </a>
        )}
      </form>
    </DetailDialog>
  )
}

function LocalMods({ me, openId, onOpen }) {
  const [mods, setMods] = useState(null)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState('')
  const [creating, setCreating] = useState(false)

  const load = useCallback(
    () => listMods().then((data) => { setMods(data.mods || []); setError('') }).catch((err) => setError(err.message)),
    [],
  )
  useEffect(() => { load() }, [load])

  const needle = filter.trim().toLowerCase()
  const shown = (mods || []).filter((mod) => !needle
    || mod.title.toLowerCase().includes(needle) || mod.description.toLowerCase().includes(needle))
  const open = (mods || []).find((mod) => mod.id === openId)

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-2 rounded-xl border border-zinc-800 bg-zinc-900 p-4">
        <input
          type="search"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
          placeholder="Buscar nos mods daqui"
          aria-label="Buscar mods"
          data-testid="mods-search"
          className={`${inputCls} min-w-0 flex-1`}
        />
        <button
          onClick={() => setCreating(true)}
          className="rounded-lg bg-emerald-600 px-3 py-2 text-sm font-semibold text-white hover:bg-emerald-500"
        >
          Criar mod com IA
        </button>
      </div>
      {error && <p role="alert" className="rounded-lg border border-red-900 bg-red-950/40 p-3 text-sm text-red-300">{error}</p>}
      {!mods && !error && <p role="status" className="text-sm text-zinc-400">Carregando…</p>}
      {mods && mods.length === 0 && (
        <p className="rounded-xl border border-zinc-800 p-6 text-center text-sm text-zinc-400">
          Nenhum mod por aqui ainda. Crie um com a IA ou traga uma ideia da aba Mods do Voyage.
        </p>
      )}
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" data-testid="mods-results">
        {shown.map((mod) => (
          <li key={mod.id} className="flex flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900 hover:border-emerald-700">
            <button className="flex flex-1 flex-col gap-2 p-4 text-left" onClick={() => onOpen(mod.id)}>
              <span className="flex items-start justify-between gap-2">
                <span className="line-clamp-2 font-semibold">{mod.title}</span>
                {mod.visibility === 'private' && (
                  <span className="shrink-0 rounded-full border border-zinc-700 px-2 py-0.5 text-xs text-zinc-400">Privado</span>
                )}
              </span>
              <span className="line-clamp-4 text-sm text-zinc-400">{mod.description || 'Sem descrição.'}</span>
              <Chips rows={contentChips(mod.contents)} />
            </button>
          </li>
        ))}
      </ul>
      {open && <ModDialog key={open.id} mod={open} me={me} onClose={() => onOpen('')} onChanged={load} onOpen={onOpen} />}
      {creating && (
        <GenerateDialog
          onClose={() => setCreating(false)}
          onCreated={async (mod) => { setCreating(false); await load(); onOpen(mod.id) }}
        />
      )}
    </div>
  )
}

const VOYAGE_TEXTS = {
  unit: ['mod', 'mods'],
  groupNote: 'O Voyage não publica categorias: estas são deduzidas do título e da descrição, e um mod pode aparecer em mais de uma.',
}

export default function Mods() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'voyage' ? 'voyage' : 'local'
  const [me, setMe] = useState(null)
  const [hasKey, setHasKey] = useState(false)

  useEffect(() => {
    api.checkAuth().then(setMe).catch(() => setMe(null))
  }, [])

  const go = (next) => setParams(next, { replace: true })
  const tabCls = (active) =>
    `rounded-full border px-4 py-1.5 text-sm font-medium ${active
      ? 'border-emerald-500 bg-emerald-600 text-white'
      : 'border-zinc-700 text-zinc-300 hover:border-emerald-600'}`

  return (
    <div className="mx-auto flex h-full max-w-6xl flex-col gap-4 overflow-y-auto px-4 py-8 text-zinc-100">
      <div>
        <Link to="/catalog" className="text-sm text-emerald-400 hover:underline">← Catálogo</Link>
        <h1 className="mt-2 text-2xl font-bold">Mods</h1>
        <p className="text-sm text-zinc-500">
          Regras, comportamentos e filtros que você liga a um mundo ou instala numa aventura.
        </p>
      </div>
      <div className="flex gap-2" role="tablist">
        <button role="tab" aria-selected={tab === 'local'} className={tabCls(tab === 'local')} onClick={() => go({})}>
          Mods daqui
        </button>
        <button role="tab" aria-selected={tab === 'voyage'} className={tabCls(tab === 'voyage')} onClick={() => go({ tab: 'voyage' })}>
          Mods do Voyage
        </button>
      </div>
      {tab === 'local' ? (
        <LocalMods
          me={me}
          openId={params.get('mod') || ''}
          onOpen={(id) => go(id ? { mod: id } : {})}
        />
      ) : (
        <>
        <VoyageKey onChange={(state) => setHasKey(Boolean(state?.saved))} />
        <VoyageBrowser
          base="/mods/voyage"
          texts={VOYAGE_TEXTS}
          renderDialog={(item, { close }) => (
            <GenerateDialog seed={item} hasKey={hasKey} onClose={close} onCreated={(mod) => go({ mod: mod.id })} />
          )}
        />
        </>
      )}
    </div>
  )
}
