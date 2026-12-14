import { useCallback, useEffect, useState } from 'react'

import {
  applyMod, disableAdventureMod, enableAdventureMod, listAdventureMods,
  listMods, previewAdventureMod, publishMod, removeAdventureMod, reorderAdventureMods,
  rollbackAdventureMod, updateAdventureMod,
} from '../api/mods.js'
import { Link } from 'react-router-dom'
import { ChevronRight, Puzzle } from 'lucide-react'

import { contentChips, movedOrder } from './modContents.js'
import ModPreview from './ModPreview.jsx'
import Modal from './Modal.jsx'
import { EmptyState, Field, btnPrimary, btnRow, inputCls, labelCls } from './modalUi.jsx'
import { useToast } from './Toast.jsx'

const emptyPackage = JSON.stringify({
  append: { ai_instructions: '' },
  triggers: [{
    id: 'exemplo',
    when: [{ fact: 'semantic', source: 'action', query: 'O jogador conta uma piada.' }],
    apply: [{ type: 'story', text: 'Quem está presente reage à piada.' }],
    recurring: true,
  }],
  replacements: {},
  cards: [],
  links: [],
  patch: [],
  remove: [],
}, null, 2)

export default function ModsModal({ adventureId, onClose }) {
  const toast = useToast()
  const [catalog, setCatalog] = useState([])
  const [applied, setApplied] = useState([])
  const [title, setTitle] = useState('')
  const [packageText, setPackageText] = useState(emptyPackage)
  const [busy, setBusy] = useState(false)
  // Prévia aberta: { preview, confirm } — confirm aplica o que a prévia mostrou.
  const [pending, setPending] = useState(null)
  const load = useCallback(async () => {
    const [available, current] = await Promise.all([listMods(), listAdventureMods(adventureId)])
    setCatalog(available.mods || [])
    setApplied(current.mods || [])
  }, [adventureId])
  useEffect(() => { load().catch((error) => toast(error.message)) }, [load, toast])

  const run = async (operation) => {
    setBusy(true)
    try { await operation(); await load() } catch (error) { toast(error.message) } finally { setBusy(false) }
  }
  const review = (versionId, confirm) => run(async () => {
    setPending({ preview: await previewAdventureMod(adventureId, versionId), confirm })
  })
  const confirmPending = () => run(async () => {
    await pending.confirm()
    setPending(null)
  })
  const move = (index, delta) => {
    const ids = applied.map((mod) => mod.mod_version_id)
    const order = movedOrder(ids, index, delta)
    if (order !== ids) run(() => reorderAdventureMods(adventureId, order))
  }
  const publish = (event) => {
    event.preventDefault()
    run(async () => {
      let content
      try { content = JSON.parse(packageText) } catch { throw new Error('JSON do mod inválido.') }
      await publishMod({ title, package: content })
      setTitle('')
      setPackageText(emptyPackage)
      toast('Mod publicado.')
    })
  }

  return (
    <Modal title="Mods da aventura" icon={Puzzle} onClose={onClose} wide>
      <div className="flex flex-col gap-5">
        <section>
          <h3 className={`${labelCls} mb-2`}>Instalados</h3>
          {pending && (
            <div className="mb-3">
              <ModPreview preview={pending.preview} busy={busy} onConfirm={confirmPending} onCancel={() => setPending(null)} />
            </div>
          )}
          {applied.length === 0 ? (
            <EmptyState icon={Puzzle} title="Nenhum mod nesta aventura">
              Escolha um no catálogo abaixo. Dá para desativar ou remover quando quiser.
            </EmptyState>
          ) : (
            <ul className="flex flex-col gap-2" data-testid="applied-mods">{applied.map((mod, index) => (
              <li key={mod.mod_version_id} className="rounded-lg border border-subtle p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 text-sm font-medium">
                    {mod.title} · v{mod.version}
                    {mod.deleted && <span className="ml-1 text-xs font-normal text-zinc-500">(saiu do catálogo)</span>}
                  </div>
                  <div className="flex shrink-0 gap-1">
                    <button type="button" disabled={busy || index === 0} onClick={() => move(index, -1)}
                      aria-label={`Subir ${mod.title}`} title="Subir"
                      className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-subtle text-sm text-secondary hover:bg-surface disabled:opacity-30">↑</button>
                    <button type="button" disabled={busy || index === applied.length - 1} onClick={() => move(index, 1)}
                      aria-label={`Descer ${mod.title}`} title="Descer"
                      className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-subtle text-sm text-secondary hover:bg-surface disabled:opacity-30">↓</button>
                  </div>
                </div>
                <div className="mt-1 text-xs text-zinc-500">
                  {contentChips(mod.contents).join(' · ')}
                  {mod.overrides > 0 && ` · mudou ${mod.overrides} ${mod.overrides === 1 ? 'registro' : 'registros'} daqui`}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4">
                  <button disabled={busy} onClick={() => run(() => (mod.enabled
                    ? disableAdventureMod(adventureId, mod.mod_version_id)
                    : enableAdventureMod(adventureId, mod.mod_version_id)))}
                    className="min-h-9 text-xs font-medium text-emerald-400 hover:underline disabled:opacity-50">{mod.enabled ? 'Desativar' : 'Ativar'}</button>
                  {mod.update && (
                    <button disabled={busy} className="min-h-9 text-xs font-medium text-emerald-400 hover:underline disabled:opacity-50"
                      onClick={() => review(mod.update.mod_version_id, () => updateAdventureMod(adventureId, mod.mod_version_id))}>
                      Atualizar para a v{mod.update.version}
                    </button>
                  )}
                  {mod.previous && (
                    <button disabled={busy} className="min-h-9 text-xs font-medium text-amber-300 hover:underline disabled:opacity-50"
                      onClick={() => run(() => rollbackAdventureMod(adventureId, mod.mod_version_id))}>
                      Voltar à versão anterior (v{mod.previous.version})
                    </button>
                  )}
                  <button disabled={busy} onClick={() => run(() => removeAdventureMod(adventureId, mod.mod_version_id))}
                    className="min-h-9 text-xs font-medium text-red-400 hover:underline disabled:opacity-50">Remover</button>
                </div>
              </li>
            ))}</ul>
          )}
          {applied.length > 1 && (
            <p className="mt-2 text-xs text-zinc-500">Quando dois mods mexem na mesma coisa, vale o que está mais abaixo.</p>
          )}
          <div className="mb-2 mt-5 flex items-center justify-between">
            <h3 className={labelCls}>Catálogo de mods</h3>
            <Link to="/catalog/mods" className="inline-flex min-h-9 items-center text-xs text-emerald-400 hover:underline">Ver todos e criar com IA →</Link>
          </div>
          {catalog.length === 0 && <p className="text-sm text-muted">Ainda não há mods no catálogo.</p>}
          <ul className="flex max-h-72 flex-col gap-2 overflow-y-auto">{catalog.map((mod) => {
            const latest = mod.versions?.[mod.versions.length - 1]
            return (
            <li key={mod.id} className="flex items-center justify-between gap-3 rounded-lg border border-subtle py-2 pl-3 pr-2">
              <span className="min-w-0"><span className="block truncate text-sm">{mod.title}</span><span className="line-clamp-2 text-xs text-zinc-500">{mod.description || contentChips(mod.contents).join(' · ')}</span></span>
              <button disabled={busy || !latest || applied.some((item) => item.mod_version_id === latest.id)}
                onClick={() => review(latest.id, () => applyMod(adventureId, latest.id))}
                className={btnRow}>Instalar</button>
            </li>
            )
          })}</ul>
        </section>
        <details className="group rounded-xl border border-subtle" data-testid="mods-advanced">
          <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 px-3 text-sm font-medium text-secondary hover:text-primary [&::-webkit-details-marker]:hidden">
            <ChevronRight className="h-4 w-4 shrink-0 transition-transform group-open:rotate-90" aria-hidden="true" />
            Avançado
            <span className="text-xs font-normal text-muted">publicar mod por JSON</span>
          </summary>
        <form onSubmit={publish} className="flex flex-col gap-3 border-t border-subtle p-3">
          <p className="text-xs text-muted">Instruções (append), gatilhos, trocas de nomes, fichas, links e scripts. Com patch e remove o mod altera ou tira fichas, linhas e ajustes do mundo que já existem; desligar o mod devolve tudo. Não envie saves ou jogadores.</p>
          <Field label="Título do mod">
            <input required aria-label="Título do mod" value={title} onChange={(event) => setTitle(event.target.value)} className={inputCls} />
          </Field>
          <Field label="Pacote (JSON)">
            <textarea required aria-label="Pacote JSON do mod" value={packageText} onChange={(event) => setPackageText(event.target.value)} rows={14} className={`${inputCls} font-mono text-xs`} />
          </Field>
          <button disabled={busy || !title.trim()} className={`${btnPrimary} self-end`}>{busy ? 'Aguarde…' : 'Publicar mod'}</button>
        </form>
        </details>
      </div>
    </Modal>
  )
}
