import StartingCharacter from '../components/StartingCharacter.jsx'
import NotificationBell from '../components/NotificationBell.jsx'
import OpenTables from '../components/OpenTables.jsx'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api.js'
import { storyStartsFromScenario } from '../api/storyStarts.js'
import { clearToken } from '../auth.js'
import { useToast } from '../components/Toast.jsx'
import Modal from '../components/Modal.jsx'
import GenerateAdventureModal from '../components/GenerateAdventureModal.jsx'
import PublicationPlayModal from '../components/PublicationPlayModal.jsx'
import WorldStartJourney from '../components/WorldStartJourney.jsx'
import { getPublication, listPublications } from '../api/publications.js'
import {
  adventuresByRecent, arrangeAdventures, campaignCover, canManage, fallbackArt, initialOf, starterStrip, worldsForHome,
} from './homeEntry.js'
import { listTrash, myStats, restoreAdventure, starterWorlds } from '../api/home.js'
import { listHeroes } from '../api/heroes.js'
import HomeTrash from '../components/HomeTrash.jsx'
import MyHeroes from '../components/SavedHeroes.jsx'
import { ActivityCard, SavesToolbar, StarterStrip, UndoDeleteBar } from '../components/HomeExtras.jsx'
import { SEARCH_EVENT } from '../components/globalSearch.js'
import ReaderPreferencesModal from '../components/ReaderPreferencesModal.jsx'
import { fmtDate } from '../utils.js'
import { useConfirm } from '../confirm.jsx'
import { downloadPackage, duplicateAdventure, importAnyBackup, importSummary } from '../api/portability.js'
import {
  Upload,
  Download,
  Sparkles,
  Plus,
  LogOut,
  Settings as SettingsIcon,
  MoreVertical,
  Edit2,
  Trash2,
  BookOpen,
  RefreshCw,
  Users as UsersIcon,
  ShieldCheck,
  Play,
  Feather,
  Copy,
  Package,
  Search, Images,
} from 'lucide-react'

// Tela 1 — Home: entrada do jogo. Primeiro a tarefa do jogador — continuar a
// campanha mais recente ou escolher um mundo (personagem, modo e começo) —,
// depois biblioteca/backups. Os dados vêm de /api/adventures, /api/scenarios e
// /api/publications; nada é inventado para preencher os cards.

// Slug seguro p/ nome de arquivo: "My Story!" → "my-story".
function slugify(title) {
  return (title || 'adventure').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'adventure'
}

// Download client-side de um Blob (Âncoras <a href> não levam Bearer — o fetch
// autenticado já foi feito em api.js; aqui só materializamos o arquivo).
function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

const iconBtn =
  'flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full border border-subtle bg-surface text-secondary transition hover:bg-elevated hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-pri'
const focusRing =
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-pri'

// A faixa "Comece por aqui" some de vez neste navegador quando o jogador dispensa.
const STARTERS_DISMISSED_KEY = 'aidl:home:starters-dismissed'
const UNDO_DELETE_MS = 10_000

function startersDismissed() {
  try {
    return localStorage.getItem(STARTERS_DISMISSED_KEY) === '1'
  } catch {
    return false
  }
}

export default function Home() {
  const toast = useToast()
  const navigate = useNavigate()
  const [adventures, setAdventures] = useState(null)
  const [error, setError] = useState(null) // backend fora do ar / erro de API
  const [scenarios, setScenarios] = useState(null)
  const [publications, setPublications] = useState([])
  const [worldsError, setWorldsError] = useState(null)
  const [params, setParams] = useSearchParams()
  const scenarioId = params.get('scenario')
  const publicationId = params.get('publication')
  const [showNew, setShowNew] = useState(false)
  const [showImport, setShowImport] = useState(false)
  const [showGenerate, setShowGenerate] = useState(false)
  const [showReaderModal, setShowReaderModal] = useState(false)
  const [menuOpenId, setMenuOpenId] = useState(null) // id da aventura com menu ⋯ aberto
  const [renaming, setRenaming] = useState(null) // aventura alvo do Rename modal
  const [deleting, setDeleting] = useState(null) // aventura alvo do Delete modal
  const [backingUp, setBackingUp] = useState(false)
  const [session, setSession] = useState(null)
  const [worldTarget, setWorldTarget] = useState(null) // cenário local escolhido
  const [pubTarget, setPubTarget] = useState(null) // publicação (detalhe com snapshot)
  const [openingPub, setOpeningPub] = useState(null)
  const [startingBlank, setStartingBlank] = useState(false)
  const [sort, setSort] = useState('recent') // ordem da lista de saves
  const [query, setQuery] = useState('') // filtro por texto da lista de saves
  const [trash, setTrash] = useState(null) // aventuras na lixeira
  const [undo, setUndo] = useState(null) // { id, title } da aventura recém-apagada
  const [undoing, setUndoing] = useState(false)
  const [heroes, setHeroes] = useState([])
  const [stats, setStats] = useState(null)
  const [starters, setStarters] = useState([])
  const [hideStarters, setHideStarters] = useState(startersDismissed)

  // Atualiza/remove uma aventura na lista local após PATCH/DELETE.
  const patchLocal = (updated) =>
    setAdventures((list) => list?.map((a) => (a.id === updated.id ? { ...a, ...updated } : a)))
  const removeLocal = (id) => setAdventures((list) => list?.filter((a) => a.id !== id))

  const backupAll = async () => {
    setBackingUp(true)
    try {
      const blob = await api.downloadBackupAll()
      downloadBlob(blob, 'aidungeon-backup.zip')
    } catch (e) {
      toast(e.message)
    } finally {
      setBackingUp(false)
    }
  }

  const load = useCallback(async () => {
    setError(null)
    try {
      setAdventures(await api.listAdventures())
    } catch (e) {
      setError(e)
      setAdventures([])
    }
  }, [])

  const loadTrash = useCallback(async () => {
    try {
      setTrash(await listTrash())
    } catch {
      setTrash([])
    }
  }, [])

  const loadHeroes = useCallback(async () => {
    try {
      setHeroes(await listHeroes())
    } catch {
      setHeroes([])
    }
  }, [])

  // Apagar manda para a lixeira: some da lista e abre o aviso com "Desfazer".
  const afterDelete = (adventure) => {
    removeLocal(adventure.id)
    setUndo({ id: adventure.id, title: adventure.title || 'Sem título' })
    loadTrash()
  }

  const undoDelete = async () => {
    if (!undo) return
    setUndoing(true)
    try {
      await restoreAdventure(undo.id)
      setUndo(null)
      await Promise.all([load(), loadTrash()])
    } catch (e) {
      toast(e.message)
    } finally {
      setUndoing(false)
    }
  }

  useEffect(() => {
    if (!undo || undoing) return undefined
    const timer = setTimeout(() => setUndo(null), UNDO_DELETE_MS)
    return () => clearTimeout(timer)
  }, [undo, undoing])

  const dismissStarters = () => {
    setHideStarters(true)
    try {
      localStorage.setItem(STARTERS_DISMISSED_KEY, '1')
    } catch {
      // Sem localStorage a faixa só some até recarregar.
    }
  }

  const loadWorlds = useCallback(async () => {
    setWorldsError(null)
    const [scenarioRes, pubRes] = await Promise.allSettled([api.listScenarios(), listPublications({ limit: 200 })])
    if (scenarioRes.status === 'fulfilled') setScenarios(scenarioRes.value || [])
    else {
      setWorldsError(scenarioRes.reason)
      setScenarios([])
    }
    // Catálogo fora do ar não esconde a biblioteca local.
    setPublications(pubRes.status === 'fulfilled' ? pubRes.value || [] : [])
  }, [])

  useEffect(() => {
    load()
    loadWorlds()
    loadTrash()
    loadHeroes()
    myStats().then(setStats).catch(() => setStats(null))
    starterWorlds().then(setStarters).catch(() => setStarters([]))
    api.checkAuth().then(setSession).catch(() => setSession(null))
  }, [load, loadWorlds, loadTrash, loadHeroes])

  // ?scenario=<id> (vindo do estúdio Voyage, por exemplo) abre direto o começo daquele mundo.
  useEffect(() => {
    if (!scenarioId || scenarios === null) return
    const found = scenarios.find((s) => s.id === scenarioId)
    if (found) setWorldTarget(found)
    else toast('Cenário indisponível nesta biblioteca.')
    setParams((prev) => { prev.delete('scenario'); return prev }, { replace: true })
  }, [scenarioId, scenarios, setParams, toast])

  // ?publication=<id> (vindo da busca global) abre o começo daquela publicação.
  useEffect(() => {
    if (!publicationId) return
    setParams((prev) => { prev.delete('publication'); return prev }, { replace: true })
    getPublication(publicationId).then(setPubTarget).catch((e) => toast(e.message))
  }, [publicationId, setParams, toast])

  const logout = () => {
    clearToken()
    navigate('/login', { replace: true })
  }

  const openWorld = async (world) => {
    if (world.kind === 'scenario') {
      setWorldTarget(world.scenario)
      return
    }
    setOpeningPub(world.id)
    try {
      setPubTarget(await getPublication(world.id))
    } catch (e) {
      toast(e.message)
    } finally {
      setOpeningPub(null)
    }
  }

  const startBlank = async () => {
    setStartingBlank(true)
    try {
      const adv = await api.createAdventure({})
      navigate(`/play/${adv.id}`)
    } catch (e) {
      toast(e.message)
      setStartingBlank(false)
    }
  }

  const ordered = adventures ? adventuresByRecent(adventures) : null
  const featured = ordered?.[0] || null
  const others = ordered ? ordered.slice(1) : []
  // Sem filtro nem ordem própria a lista é "o resto"; com eles, todas as aventuras.
  const arranging = query.trim() !== '' || sort !== 'recent'
  const listed = arranging ? arrangeAdventures(adventures || [], { sort, query }) : others
  const worlds = scenarios === null ? null : worldsForHome({ scenarios, publications, session })
  const firstSteps = adventures?.length === 0 && !hideStarters ? starterStrip(worlds || [], starters) : []

  const cardMenu = (a) => (
    <AdventureMenu
      adventure={a}
      open={menuOpenId === a.id}
      onToggle={() => setMenuOpenId(menuOpenId === a.id ? null : a.id)}
      onClose={() => setMenuOpenId(null)}
      onRename={() => setRenaming(a)}
      onDelete={() => setDeleting(a)}
      onDuplicated={load}
      toast={toast}
    />
  )

  const createTiles = (
    <CreateTiles
      onBlank={startBlank}
      blankBusy={startingBlank}
      onGenerate={() => setShowGenerate(true)}
    />
  )

  const continueSection = featured ? (
    <section aria-labelledby="home-continue" className="flex flex-col gap-4">
      <div className="flex items-end justify-between gap-3">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent-pri">Retomar</p>
          <h2 id="home-continue" className="font-prose text-2xl font-semibold text-primary sm:text-3xl">
            Continue sua campanha
          </h2>
        </div>
        <span className="hidden text-xs text-muted sm:inline">{ordered.length} {ordered.length === 1 ? 'aventura' : 'aventuras'}</span>
        <a
          href="#home-worlds"
          onClick={(e) => {
            e.preventDefault()
            document.getElementById('home-worlds')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          }}
          className={`inline-flex min-h-11 shrink-0 items-center rounded-full border border-subtle bg-surface px-3 text-xs font-semibold text-accent-gld sm:hidden ${focusRing}`}
        >
          Novo mundo ↓
        </a>
      </div>

      <FeaturedAdventure cover={campaignCover(featured, publications)} adventure={featured} session={session} menu={cardMenu(featured)} />

      {(others.length > 0 || arranging) && (
        <div className="flex flex-col gap-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">
            {arranging ? `Todas as aventuras · ${listed.length} de ${ordered.length}` : 'Outras aventuras'}
          </h3>
          {(ordered.length > 2 || arranging) && (
            <SavesToolbar query={query} onQuery={setQuery} sort={sort} onSort={setSort} />
          )}
          {listed.length === 0 ? (
            <p className="rounded-2xl border border-dashed border-subtle bg-surface/60 p-4 text-sm text-muted">
              Nenhuma aventura com “{query.trim()}”.
            </p>
          ) : (
            <ul className="-mx-4 flex snap-x gap-3 overflow-x-auto px-4 pb-2 sm:mx-0 sm:grid sm:grid-cols-2 sm:overflow-visible sm:px-0 lg:grid-cols-3">
              {listed.map((a) => (
                <li key={a.id} className="w-[78%] shrink-0 snap-start sm:w-auto">
                  <AdventureCard adventure={a} session={session} menu={cardMenu(a)} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  ) : null

  const worldsSection = (
    <section aria-labelledby="home-worlds" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="max-w-2xl">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-accent-gld">Nova jornada</p>
          <h2 id="home-worlds" className="scroll-mt-4 font-prose text-2xl font-semibold text-primary sm:text-3xl">
            Escolha um mundo
          </h2>
          <p className="mt-1 text-sm text-secondary">
            Escolha o mundo, monte seu personagem e o começo da história — depois é só jogar o primeiro turno.
          </p>
        </div>
        <Link to="/catalog" className={`rounded-full text-sm font-medium text-accent-pri hover:underline ${focusRing}`}>
          Ver catálogo completo →
        </Link>
      </div>

      {worldsError && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-danger-900 bg-danger-950/60 px-4 py-3 text-sm text-danger-200">
          <span>Não foi possível carregar os mundos: {worldsError.message}</span>
          <button onClick={loadWorlds} className="rounded-md border border-danger-800 px-3 py-1 text-xs font-semibold hover:bg-danger-900">
            ↻ Tentar de novo
          </button>
        </div>
      )}

      {worlds === null ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-64 animate-pulse rounded-2xl border border-subtle bg-surface" />
          ))}
          <span className="sr-only">Carregando mundos…</span>
        </div>
      ) : worlds.length === 0 && !worldsError ? (
        <div className="flex flex-col gap-4 rounded-2xl border border-dashed border-subtle bg-surface/60 p-6 sm:p-8">
          <div>
            <p className="font-prose text-lg text-primary">Ainda não há mundos na sua biblioteca.</p>
            <p className="mt-1 max-w-xl text-sm text-muted">
              Crie um mundo do zero, peça para a IA rascunhar um a partir de uma ideia, ou comece uma
              aventura em branco e defina a cena você mesmo.
            </p>
          </div>
          {createTiles}
        </div>
      ) : (
        <>
          <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {worlds.map((w) => (
              <li key={w.key}>
                <WorldCard world={w} busy={openingPub === w.id} onPlay={() => openWorld(w)} />
              </li>
            ))}
          </ul>
          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">Ou crie o seu</h3>
            {createTiles}
          </div>
        </>
      )}
    </section>
  )

  return (
    <div className="h-full overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-6xl flex-col gap-10 px-4 pb-12 pt-6 sm:pt-8">
        <header className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="flex flex-wrap items-baseline gap-x-2 text-xl font-extrabold leading-tight tracking-tight text-primary sm:text-3xl">
              <span className="whitespace-nowrap">AI Dungeon</span> <span className="text-accent-pri">Local</span>
            </h1>
            <p className="mt-0.5 hidden text-xs text-muted sm:block">Contos interativos no seu servidor — 100% privado, modelo local.</p>
          </div>
          <nav aria-label="Conta e preferências" className="flex shrink-0 items-center gap-1.5 sm:gap-2">
            <NotificationBell className={`${iconBtn} relative`} />
            <button
              onClick={() => window.dispatchEvent(new Event(SEARCH_EVENT))}
              title="Buscar aventuras, mundos e mods (Ctrl+K)"
              aria-label="Buscar aventuras, mundos e mods"
              aria-keyshortcuts="Control+K"
              className={iconBtn}
            >
              <Search className="h-4 w-4" />
            </button>
            <button
              onClick={() => setShowReaderModal(true)}
              title="Tema e tipografia da leitura"
              aria-label="Tema e tipografia da leitura"
              className={iconBtn}
            >
              <BookOpen className="h-4 w-4 text-accent-pri" />
            </button>
            <Link to="/users" title="Contas e senha" aria-label="Contas e senha" className={`${iconBtn} hidden sm:flex`}>
              <UsersIcon className="h-4 w-4" />
            </Link>
            {session?.admin && (
              <Link to="/rulesets" title="Rulesets de personagem" aria-label="Rulesets de personagem" className={`${iconBtn} hidden sm:flex`}>
                <ShieldCheck className="h-4 w-4" />
              </Link>
            )}
            <Link
              to="/settings"
              title="Configurações (modelo, imagem, voz, memória)"
              aria-label="Configurações (modelo, imagem, voz, memória)"
              className={iconBtn}
            >
              <SettingsIcon className="h-4 w-4" />
            </Link>
            <button onClick={logout} title="Sair e voltar para o login" aria-label="Sair" className={`${iconBtn} text-muted hover:text-danger-400`}>
              <LogOut className="h-4 w-4" />
            </button>
          </nav>
        </header>

        <ReaderPreferencesModal isOpen={showReaderModal} onClose={() => setShowReaderModal(false)} />

        {error && (
          <div className="flex items-center justify-between rounded-lg border border-danger-900 bg-danger-950/60 px-4 py-3 text-sm text-danger-200">
            <span>
              {error.status === 0
                ? 'Não foi possível falar com o servidor (http://127.0.0.1:8000). Ele está no ar?'
                : error.message}
            </span>
            <button onClick={load} className="rounded-md border border-danger-800 px-3 py-1 text-xs font-semibold hover:bg-danger-900">
              ↻ Tentar de novo
            </button>
          </div>
        )}

        {adventures === null ? (
          <div className="h-56 animate-pulse rounded-3xl border border-subtle bg-surface" aria-busy="true">
            <span className="sr-only">Carregando aventuras…</span>
          </div>
        ) : (
          <>
            {continueSection}
            <StarterStrip worlds={firstSteps} busyId={openingPub} onPlay={openWorld} onDismiss={dismissStarters} />
            {worldsSection}
            {(heroes.length > 0 || adventures.length > 0) && <MyHeroes heroes={heroes} onChanged={loadHeroes} />}
            <ActivityCard stats={stats} />
          </>
        )}

        <OpenTables />

        <section aria-labelledby="home-tools" className="border-t border-subtle pt-6">
          <h2 id="home-tools" className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted">
            Biblioteca e backups
          </h2>
          <div className="flex flex-wrap gap-2">
            <ToolButton onClick={() => setShowNew(true)} icon={<Plus className="h-4 w-4" />}>
              Nova aventura (lista completa)
            </ToolButton>
            <ToolButton onClick={() => setShowImport(true)} icon={<Upload className="h-4 w-4" />}>
              Importar backup ou pacote
            </ToolButton>
            <ToolButton
              onClick={backupAll}
              disabled={backingUp}
              icon={<Download className="h-4 w-4" />}
              title="Baixar um .zip com todas as aventuras"
            >
              {backingUp ? 'Exportando…' : 'Baixar backup (.zip)'}
            </ToolButton>
            <ToolLink to="/entrar" icon={<UsersIcon className="h-4 w-4" />}>Entrar em uma mesa</ToolLink>
            <ToolLink to="/catalog" icon={<BookOpen className="h-4 w-4" />}>Catálogo</ToolLink>
            <ToolLink to="/galeria" icon={<Images className="h-4 w-4" />}>Galeria</ToolLink>
            <ToolLink to="/users" icon={<UsersIcon className="h-4 w-4" />} className="sm:hidden">Contas e senha</ToolLink>
            {session?.admin && (
              <ToolLink to="/rulesets" icon={<ShieldCheck className="h-4 w-4" />} className="sm:hidden">Rulesets</ToolLink>
            )}
          </div>
        </section>

        <HomeTrash items={trash} onChanged={() => Promise.all([load(), loadTrash()])} />
      </div>
      <UndoDeleteBar item={undo} busy={undoing} onUndo={undoDelete} onDismiss={() => setUndo(null)} />

      {showNew && (
        <NewAdventureModal
          session={session}
          onClose={() => setShowNew(false)}
          onDeleted={afterDelete}
          onScenariosChanged={loadWorlds}
        />
      )}
      {worldTarget && (
        <WorldStartModal
          scenario={worldTarget}
          cover={worlds?.find((w) => w.kind === 'scenario' && w.id === worldTarget.id)?.cover}
          onClose={() => setWorldTarget(null)}
        />
      )}
      {pubTarget && <PublicationPlayModal publication={pubTarget} onClose={() => setPubTarget(null)} />}
      {showImport && <ImportModal onClose={() => setShowImport(false)} onImported={load} />}
      {showGenerate && <GenerateAdventureModal onClose={() => setShowGenerate(false)} />}
      {renaming && (
        <RenameModal adventure={renaming} onClose={() => setRenaming(null)} onRenamed={patchLocal} />
      )}
      {deleting && (
        <DeleteModal adventure={deleting} onClose={() => setDeleting(null)} onDeleted={() => afterDelete(deleting)} />
      )}
    </div>
  )
}

function ToolButton({ icon, children, className = '', ...props }) {
  return (
    <button
      type="button"
      {...props}
      className={`flex min-h-11 items-center gap-2 rounded-full border border-subtle bg-surface px-4 text-sm text-secondary transition hover:bg-elevated hover:text-primary disabled:opacity-50 ${focusRing} ${className}`}
    >
      <span className="text-muted">{icon}</span>
      {children}
    </button>
  )
}

function ToolLink({ icon, children, className = '', ...props }) {
  return (
    <Link
      {...props}
      className={`flex min-h-11 items-center gap-2 rounded-full border border-subtle bg-surface px-4 text-sm text-secondary transition hover:bg-elevated hover:text-primary ${focusRing} ${className}`}
    >
      <span className="text-muted">{icon}</span>
      {children}
    </Link>
  )
}

// Arte da capa: a imagem publicada, se houver e carregar; senão um gradiente
// próprio derivado do título (sem imagem externa).
function CoverArt({ src, seed, className = '' }) {
  const [broken, setBroken] = useState(false)
  return (
    <div className={`relative overflow-hidden ${className}`} style={{ background: fallbackArt(seed) }} aria-hidden="true">
      {src && !broken ? (
        <img src={src} alt="" loading="lazy" onError={() => setBroken(true)} className="absolute inset-0 h-full w-full object-cover" />
      ) : (
        <span className="absolute inset-0 flex items-center justify-center font-prose text-6xl font-semibold text-white/25 select-none">
          {initialOf(seed)}
        </span>
      )}
    </div>
  )
}

function AdventureBadges({ adventure: a, session }) {
  const myTurn = a.turn_mode && session?.user && a.turn_user === session.user
  if (!a.shared_by && !myTurn && a.source !== 'import' && a.source !== 'playtest') return null
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {a.source === 'import' && (
        <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] uppercase text-secondary">importada</span>
      )}
      {a.source === 'playtest' && (
        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-300">Teste</span>
      )}
      {a.shared_by ? (
        <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] text-secondary">👥 de {a.shared_by}</span>
      ) : null}
      {myTurn ? (
        <span className="inline-flex items-center gap-1 rounded bg-accent-pri/15 px-1.5 py-0.5 text-[10px] font-semibold text-accent-pri">
          <span className="h-1.5 w-1.5 rounded-full bg-accent-pri" aria-hidden="true" />
          🎲 sua vez
        </span>
      ) : null}
    </div>
  )
}

function FeaturedAdventure({ adventure: a, cover, session, menu }) {
  return (
    <Link
      to={`/play/${a.id}`}
      className={`group relative grid overflow-hidden rounded-3xl border border-subtle bg-elevated shadow-lg shadow-canvas/40 transition hover:border-accent-pri/60 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] ${focusRing}`}
    >
      <CoverArt key={cover} src={cover} seed={a.title} className="h-20 sm:h-full sm:min-h-56" />
      <div className="flex min-w-0 flex-col gap-3 p-5 sm:p-7">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">Última jogada · {fmtDate(a.updated_at)}</p>
            <h3 className="mt-1 font-prose text-2xl font-semibold leading-tight text-primary group-hover:text-accent-pri sm:text-3xl">
              {a.title}
              {session?.admin && a.owner ? (
                <span className="ml-2 align-middle text-[10px] font-normal uppercase text-muted">{a.owner}</span>
              ) : null}
            </h3>
          </div>
          {menu}
        </div>
        <AdventureBadges adventure={a} session={session} />
        <p className="line-clamp-4 whitespace-pre-wrap font-prose text-sm leading-relaxed text-secondary sm:text-base">
          {a.last_excerpt || a.description || 'Nenhum turno ainda — a história começa quando você entrar.'}
        </p>
        <div className="mt-auto flex flex-wrap items-center justify-between gap-3 pt-1">
          <span className="text-xs text-muted">{a.action_count ?? 0} ações</span>
          <span className="inline-flex min-h-11 items-center gap-2 rounded-full bg-accent-pri px-5 text-sm font-semibold text-canvas shadow transition group-hover:bg-accent-hov">
            <Play className="h-4 w-4" aria-hidden="true" />
            Continuar
          </span>
        </div>
      </div>
    </Link>
  )
}

function AdventureCard({ adventure: a, session, menu }) {
  return (
    <Link
      to={`/play/${a.id}`}
      className={`group flex h-full flex-col gap-2 rounded-2xl border border-subtle bg-elevated p-4 transition hover:-translate-y-0.5 hover:border-accent-pri/60 ${focusRing}`}
    >
      <div className="flex items-start justify-between gap-2">
        <h4 className="font-prose text-base font-semibold leading-snug text-primary group-hover:text-accent-pri">
          {a.title}
          {session?.admin && a.owner ? (
            <span className="ml-2 text-[10px] font-normal uppercase text-muted">{a.owner}</span>
          ) : null}
        </h4>
        {menu}
      </div>
      <AdventureBadges adventure={a} session={session} />
      <p className="line-clamp-3 flex-1 whitespace-pre-wrap font-prose text-sm text-secondary">
        {a.last_excerpt || a.excerpt || a.description || 'Nenhum turno ainda.'}
      </p>
      <div className="flex items-center justify-between text-xs text-muted">
        <span>{a.action_count ?? 0} ações</span>
        <span>{fmtDate(a.updated_at)}</span>
      </div>
    </Link>
  )
}

function WorldCard({ world: w, busy, onPlay }) {
  const facts = [
    w.starts ? `${w.starts} ${w.starts === 1 ? 'começo' : 'começos'}` : '',
    w.premade ? `${w.premade} ${w.premade === 1 ? 'personagem pronto' : 'personagens prontos'}` : '',
    w.modes ? `${w.modes} ${w.modes === 1 ? 'modo' : 'modos'}` : '',
  ].filter(Boolean)
  return (
    <article className="group flex h-full flex-col overflow-hidden rounded-2xl border border-subtle bg-elevated transition hover:-translate-y-0.5 hover:border-accent-pri/60 hover:shadow-lg hover:shadow-canvas/40">
      <button type="button" onClick={onPlay} disabled={busy} className={`flex flex-1 flex-col text-left disabled:opacity-60 ${focusRing}`}>
        <div className="relative">
          <CoverArt src={w.cover} seed={w.title} className="aspect-[16/9] w-full" />
          <div className="absolute left-3 top-3 flex flex-wrap gap-1.5">
            {w.hasWorld && (
              <span className="rounded-full bg-black/60 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-white">
                Mundo jogável
              </span>
            )}
            {w.kind === 'publication' && (
              <span className="rounded-full bg-black/60 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-white">
                Publicado
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-1 flex-col gap-2 p-4">
          <h3 className="font-prose text-lg font-semibold leading-snug text-primary group-hover:text-accent-pri">{w.title}</h3>
          {w.description && <p className="line-clamp-3 text-sm text-secondary">{w.description}</p>}
          {w.tags.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {w.tags.slice(0, 4).map((t) => (
                <span key={t} className="rounded-full bg-surface px-2 py-0.5 text-[10px] text-secondary">{t}</span>
              ))}
            </div>
          )}
          <div className="mt-auto flex items-center justify-between gap-2 pt-2">
            <span className="text-xs text-muted">
              {w.kind === 'publication'
                ? [w.owner && `por ${w.owner}`, w.likes ? `♥ ${w.likes}` : ''].filter(Boolean).join(' · ')
                : facts.join(' · ')}
            </span>
            <span className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-full border border-accent-pri/50 px-3 text-xs font-semibold text-accent-pri transition group-hover:bg-accent-pri group-hover:text-canvas">
              {busy ? 'Abrindo…' : 'Jogar'}
            </span>
          </div>
        </div>
      </button>
      {w.canManage && (
        <div className="flex justify-end border-t border-subtle px-3 py-1.5">
          <Link
            to={`/scenarios/${w.id}/edit`}
            aria-label={`Editar o mundo “${w.title}”`}
            className={`inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2 text-xs text-muted hover:bg-surface hover:text-primary ${focusRing}`}
          >
            <Edit2 className="h-3.5 w-3.5" aria-hidden="true" />
            Editar mundo
          </Link>
        </div>
      )}
    </article>
  )
}

function CreateTiles({ onBlank, blankBusy, onGenerate }) {
  const tile = `flex min-h-20 items-start gap-3 rounded-2xl border border-dashed border-subtle bg-surface/60 p-4 text-left transition hover:border-accent-pri/60 hover:bg-elevated ${focusRing}`
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      <Link to="/scenarios/new" className={tile}>
        <Plus className="mt-0.5 h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />
        <span>
          <span className="block text-sm font-semibold text-primary">Criar um mundo</span>
          <span className="block text-xs text-muted">Escreva cenário, começos e regras no editor.</span>
        </span>
      </Link>
      <button type="button" onClick={onGenerate} className={tile}>
        <Sparkles className="mt-0.5 h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />
        <span>
          <span className="block text-sm font-semibold text-primary">Gerar com IA</span>
          <span className="block text-xs text-muted">Descreva uma ideia e a IA rascunha o cenário.</span>
        </span>
      </button>
      <button type="button" onClick={onBlank} disabled={blankBusy} className={`${tile} disabled:opacity-50`}>
        <Feather className="mt-0.5 h-5 w-5 shrink-0 text-accent-pri" aria-hidden="true" />
        <span>
          <span className="block text-sm font-semibold text-primary">{blankBusy ? 'Criando…' : 'Aventura em branco'}</span>
          <span className="block text-xs text-muted">Sem cenário — você define a cena no primeiro turno.</span>
        </span>
      </button>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Começar a partir de um mundo da biblioteca: jornada em etapas (Modo → Começo →
// Personagem → Pronto) com a capa do mundo → POST /api/adventures → /play/:id.
function WorldStartModal({ scenario, cover, onClose }) {
  return (
    <WorldStartJourney
      kind="scenario"
      id={scenario.id}
      source={scenario}
      title={scenario.title || 'Sem título'}
      description={scenario.description || ''}
      cover={cover}
      onClose={onClose}
    />
  )
}

// ---------------------------------------------------------------------------
// Modal "Nova aventura": escolher um scenario existente (GET /api/scenarios)
// ou começar em branco → POST /api/adventures → navega p/ /play/:id.
function NewAdventureModal({ onClose, onDeleted, initialId, session, onScenariosChanged }) {
  const toast = useToast()
  const navigate = useNavigate()
  const { ask, bar } = useConfirm()
  const [scenarios, setScenarios] = useState(null)
  const [stories, setStories] = useState([])
  const [pendingDelete, setPendingDelete] = useState(null)
  const [deleting, setDeleting] = useState(false)
  const [selected, setSelected] = useState('blank') // 'blank' | scenario.id
  const [hero, setHero] = useState({})
  const [startId, setStartId] = useState('')
  const [creating, setCreating] = useState(false)

  useEffect(() => {
    api.listScenarios().then(rows => {
      setScenarios(rows)
      if (!initialId) return
      const scenario = rows.find(s => s.id === initialId)
      if (scenario) {
        setSelected(scenario.id)
        setStartId(storyStartsFromScenario(scenario)[0]?.id || '')
      } else toast('Cenário indisponível nesta biblioteca.')
    }).catch((e) => {
      toast(e.message)
      setScenarios([])
    })
    api.listAdventures().then(setStories).catch((e) => toast(e.message))
  }, [toast, initialId])

  const confirmDelete = async () => {
    if (!pendingDelete) return
    setDeleting(true)
    try {
      await api.deleteAdventure(pendingDelete.id)
      setStories((list) => list.filter((item) => item.id !== pendingDelete.id))
      onDeleted?.(pendingDelete)
      setPendingDelete(null)
    } catch (e) {
      toast(e.message)
    } finally {
      setDeleting(false)
    }
  }

  const selectScenario = (id) => {
    setHero({})
    setSelected(id)
    if (id === 'blank') {
      setStartId('')
      return
    }
    const scenario = (scenarios || []).find((item) => item.id === id)
    const starts = storyStartsFromScenario(scenario)
    setStartId(starts[0]?.id || '')
  }

  const start = async () => {
    setCreating(true)
    try {
      const payload = selected === 'blank'
        ? {}
        : { scenario_id: selected, ...hero, ...(startId ? { start_id: startId } : {}) }
      const adv = await api.createAdventure(payload)
      navigate(`/play/${adv.id}`)
    } catch (e) {
      toast(e.message)
      setCreating(false)
    }
  }

  // A linha inteira é um <label> selecionável — os ícones precisam impedir
  // o clique de marcar o radio.
  const editScenario = (e, s) => {
    e.preventDefault()
    e.stopPropagation()
    navigate(`/scenarios/${s.id}/edit`)
    onClose()
  }

  const deleteScenario = async (e, s) => {
    e.preventDefault()
    e.stopPropagation()
    if (!ask(`scenario-${s.id}`, `Apagar o cenário "${s.title}"? As aventuras que nasceram dele continuam.`)) return
    try {
      await api.deleteScenario(s.id)
      setScenarios((list) => list.filter((x) => x.id !== s.id))
      onScenariosChanged?.()
      if (selected === s.id) {
        setSelected('blank')
        setStartId('')
      }
      toast('Cenário apagado.', 'success')
    } catch (err) {
      toast(err.message)
    }
  }

  return (
    <Modal title="Nova aventura" onClose={onClose} wide>
      {bar}
      {scenarios === null ? (
        <p className="text-sm text-muted">Carregando cenários…</p>
      ) : (
        <div className="flex flex-col gap-2">
          {stories.length > 0 && (
            <div className="mb-2 rounded-lg border border-subtle p-3">
              <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">
                Apagar uma aventura existente
              </div>
              <ul className="max-h-40 space-y-1 overflow-y-auto">
                {stories.map((story) => (
                  <li key={story.id} className="flex items-center justify-between gap-2 rounded px-1 py-1">
                    <span className="truncate text-sm text-primary">{story.title}</span>
                    <button
                      type="button"
                      onClick={() => setPendingDelete(story)}
                      className="shrink-0 rounded px-2 py-1 text-xs text-danger-300 hover:bg-danger-950"
                    >
                      Apagar
                    </button>
                  </li>
                ))}
              </ul>
              {pendingDelete && (
                <div className="mt-2 rounded border border-danger-900 bg-danger-950/40 p-2 text-sm text-danger-100">
                  Mandar “{pendingDelete.title}” para a lixeira? Ela fica lá por 30 dias.
                  <div className="mt-2 flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setPendingDelete(null)}
                      className="rounded border border-subtle px-2 py-1 text-xs text-secondary"
                    >
                      Cancelar
                    </button>
                    <button
                      type="button"
                      onClick={confirmDelete}
                      disabled={deleting}
                      className="rounded bg-danger-700 px-2 py-1 text-xs font-semibold text-white disabled:opacity-50"
                    >
                      {deleting ? 'Apagando…' : 'Apagar'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
          <label
            className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 ${
              selected === 'blank' ? 'border-accent-pri bg-accent-950/30' : 'border-subtle hover:border-subtle'
            }`}
          >
            <input type="radio" name="scenario" checked={selected === 'blank'} onChange={() => selectScenario('blank')} className="mt-1 accent-accent-600" />
            <div>
              <div className="font-semibold text-primary">Aventura em branco</div>
              <div className="text-sm text-muted">Começa com a história vazia — você define a cena.</div>
            </div>
          </label>

          {scenarios.map((s) => {
            const starts = storyStartsFromScenario(s)
            return (
            <div key={s.id} className="flex flex-col gap-1">
            <label
              className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 ${
                selected === s.id ? 'border-accent-pri bg-accent-950/30' : 'border-subtle hover:border-subtle'
              }`}
            >
              <input type="radio" name="scenario" checked={selected === s.id} onChange={() => selectScenario(s.id)} className="mt-1 accent-accent-600" />
              <div className="min-w-0 flex-1">
                <div className="font-semibold text-primary">{s.title}</div>
                {s.description && <div className="line-clamp-2 text-sm text-muted">{s.description}</div>}
                {s.tags?.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {s.tags.map((t) => (
                      <span key={t} className="rounded-full bg-elevated px-2 py-0.5 text-[10px] text-secondary">
                        {t}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              {canManage(session, s.owner) && <div className="flex shrink-0 gap-1">
                <button
                  type="button"
                  title="Editar cenário"
                  aria-label={`Editar “${s.title}”`}
                  onClick={(e) => editScenario(e, s)}
                  className="rounded-lg border border-subtle px-2 py-1 text-sm text-secondary hover:bg-surface"
                >
                  ✎
                </button>
                <button
                  type="button"
                  title="Apagar cenário"
                  aria-label={`Apagar “${s.title}”`}
                  onClick={(e) => deleteScenario(e, s)}
                  className="rounded-lg border border-subtle px-2 py-1 text-sm text-secondary hover:bg-surface"
                >
                  🗑
                </button>
              </div>}
            </label>
            {selected === s.id && <StartingCharacter summary={s.world_summary} value={hero} onChange={setHero} />}
            {selected === s.id && starts.length > 0 && (
              <div className="ml-8 flex flex-col gap-1">
                {starts.map((startItem) => (
                  <label
                    key={startItem.id}
                    className={`flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 ${
                      startId === startItem.id ? 'border-accent-pri bg-accent-950/20' : 'border-subtle'
                    }`}
                  >
                    <input
                      type="radio"
                      name={`story-start-${s.id}`}
                      checked={startId === startItem.id}
                      onChange={() => setStartId(startItem.id)}
                      className="mt-1 accent-accent-600"
                    />
                    <span className="min-w-0">
                      <span className="block text-sm font-medium text-primary">
                        {startItem.title}
                        {starts[0]?.id === startItem.id ? ' · padrão' : ''}
                      </span>
                      <span className="line-clamp-2 text-xs text-muted">{startItem.text}</span>
                    </span>
                  </label>
                ))}
              </div>
            )}
            </div>
            )
          })}

          <div className="mt-3 flex items-center justify-between">
            <Link to="/scenarios/new" className="text-sm text-accent-pri hover:underline" onClick={onClose}>
              + Criar um novo cenário
            </Link>
            <button
              onClick={start}
              disabled={creating}
              className="rounded-lg bg-accent-pri px-5 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
            >
              {creating ? 'Criando…' : 'Começar aventura'}
            </button>
          </div>
        </div>
      )}
    </Modal>
  )
}

// ---------------------------------------------------------------------------
// Modal "Importar backup do AI Dungeon": upload do .zip (multipart) → ImportReport
// (actions/cards/memories importados + warnings) → botão p/ abrir a aventura.
function ImportModal({ onClose, onImported }) {
  const toast = useToast()
  const navigate = useNavigate()
  const fileRef = useRef(null)
  const [file, setFile] = useState(null)
  const [importing, setImporting] = useState(false)
  const [report, setReport] = useState(null)

  const doImport = async () => {
    if (!file) return
    setImporting(true)
    try {
      const r = await importAnyBackup(file)
      setReport(r)
      onImported?.()
    } catch (e) {
      toast(e.message)
    } finally {
      setImporting(false)
    }
  }

  return (
    <Modal title="Importar backup ou pacote" onClose={onClose}>
      {!report ? (
        <div className="flex flex-col gap-4">
          <p className="text-sm text-secondary">
            Escolha o <code className="text-secondary">.zip</code> exportado do AI Dungeon
            (<code className="text-secondary">metadata.json</code> +{' '}
            <code className="text-secondary">actions-*.json</code>) ou um pacote completo
            salvo aqui (<code className="text-secondary">.aidl.zip</code>, com estado do motor,
            memórias dos NPCs e mídias incluídas). Você verá o que foi restaurado antes de abrir a história.
          </p>
          <button
            onClick={() => fileRef.current?.click()}
            className="rounded-lg border border-dashed border-subtle p-6 text-center text-sm text-secondary hover:border-subtle"
          >
            {file ? (
              <span className="text-primary">
                📦 {file.name} <span className="text-muted">({(file.size / 1024).toFixed(0)} KB)</span>
              </span>
            ) : (
              'Clique para escolher o arquivo .zip'
            )}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <div className="flex justify-end gap-2">
            <button onClick={onClose} className="rounded-lg border border-subtle px-4 py-2 text-sm text-secondary hover:bg-surface">
              Cancelar
            </button>
            <button
              onClick={doImport}
              disabled={!file || importing}
              className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
            >
              {importing ? 'Importando…' : 'Importar'}
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {report.multi ? (
            // Backup multi-aventura: resumo agregado + lista de títulos importados.
            <>
              <div className="rounded-lg border border-accent-900 bg-accent-950/40 p-4">
                <h3 className="font-semibold text-accent-pri">
                  Importação concluída · {report.imported} {report.imported === 1 ? 'aventura' : 'aventuras'}
                </h3>
                <ul className="mt-2 max-h-48 space-y-1 overflow-y-auto">
                  {(report.results || []).map((r, i) => (
                    <li key={r.adventure_id ?? i} className="flex items-baseline justify-between gap-2 rounded bg-surface/60 px-2 py-1 text-sm">
                      <span className="truncate text-primary">{r.title}</span>
                      <span className="shrink-0 text-xs text-muted">{r.actions_imported ?? 0} ações</span>
                    </li>
                  ))}
                </ul>
              </div>

              {(() => {
                const warnings = (report.results || []).flatMap((r) =>
                  (r.warnings || []).map((w) => `${r.title}: ${w}`)
                )
                return warnings.length > 0 ? (
                  <div className="rounded-lg border border-warn-900 bg-warn-950/40 p-3">
                    <h4 className="mb-1 text-sm font-semibold text-warn-300">
                      Avisos ({warnings.length})
                    </h4>
                    <ul className="max-h-40 list-disc overflow-y-auto pl-5 text-xs text-warn-200/80">
                      {warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                ) : null
              })()}

              <div className="flex justify-end">
                <button
                  onClick={onClose}
                  className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov"
                >
                  Concluir
                </button>
              </div>
            </>
          ) : (
            <SingleImportReport summary={importSummary(report)} onClose={onClose} navigate={navigate} />
          )}
        </div>
      )}
    </Modal>
  )
}

// Resumo de uma aventura importada (ZIP do AI Dungeon ou pacote nativo).
function SingleImportReport({ summary, onClose, navigate }) {
  if (!summary) return null
  return (
    <>
      <div className="rounded-lg border border-accent-900 bg-accent-950/40 p-4">
        <h3 className="font-semibold text-accent-pri">Importação concluída — “{summary.title}”</h3>
        <ul className="mt-2 grid grid-cols-2 gap-2 text-center text-sm sm:grid-cols-4">
          {summary.stats.map(([label, value]) => (
            <li key={label} className="rounded bg-surface/60 p-2">
              <div className="text-xl font-bold text-primary">{value}</div>
              <div className="text-xs text-muted">{label}</div>
            </li>
          ))}
        </ul>
      </div>

      {summary.warnings.length > 0 && (
        <div className="rounded-lg border border-warn-900 bg-warn-950/40 p-3">
          <h4 className="mb-1 text-sm font-semibold text-warn-300">
            Avisos ({summary.warnings.length})
          </h4>
          <ul className="max-h-40 list-disc overflow-y-auto pl-5 text-xs text-warn-200/80">
            {summary.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex justify-end gap-2">
        <button onClick={onClose} className="rounded-lg border border-subtle px-4 py-2 text-sm text-secondary hover:bg-surface">
          Fechar
        </button>
        <button
          onClick={() => navigate(`/play/${summary.adventureId}`)}
          className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov"
        >
          ▶ Abrir aventura
        </button>
      </div>
    </>
  )
}

// ---------------------------------------------------------------------------
// Menu ⋯ do card de aventura (Rename / Export .zip / Delete). O card inteiro é
// um <Link> para /play/:id, então TODO clique aqui dentro precisa de
// preventDefault + stopPropagation para não navegar. Fecha ao clicar fora
// (mousedown no document) ou no Esc.
function AdventureMenu({ adventure, open, onToggle, onClose, onRename, onDelete, onDuplicated, toast }) {
  const rootRef = useRef(null)
  const [busy, setBusy] = useState('')

  useEffect(() => {
    if (!open) return
    const onDocMouseDown = (e) => {
      if (!rootRef.current?.contains(e.target)) onClose()
    }
    const onKey = (e) => {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('mousedown', onDocMouseDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDocMouseDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open, onClose])

  // Impede a navegação do <Link> pai em qualquer clique do menu.
  const guard = (e) => {
    e.preventDefault()
    e.stopPropagation()
  }

  const exportZip = async () => {
    onClose()
    try {
      const blob = await api.downloadExport(adventure.id)
      downloadBlob(blob, `${slugify(adventure.title)}.zip`)
    } catch (e) {
      toast(e.message)
    }
  }

  // Pacote completo: estado do motor, memórias de NPC, imagens, referências e vozes.
  const savePackage = async () => {
    onClose()
    setBusy('package')
    try {
      const blob = await downloadPackage(adventure.id)
      downloadBlob(blob, `${slugify(adventure.title)}.aidl.zip`)
    } catch (e) {
      toast(e.message)
    } finally {
      setBusy('')
    }
  }

  // Ramo independente: a cópia tem ids, arquivos e estado próprios.
  const duplicate = async () => {
    onClose()
    setBusy('duplicate')
    try {
      const copy = await duplicateAdventure(adventure.id)
      toast(`Cópia criada: “${copy.title}”`)
      onDuplicated?.(copy)
    } catch (e) {
      toast(e.message)
    } finally {
      setBusy('')
    }
  }

  const itemCls =
    'block w-full px-3 py-2 text-left text-sm text-secondary hover:bg-surface hover:text-primary'

  return (
    <div ref={rootRef} className="relative" onClick={guard}>
      <button
        onClick={onToggle}
        aria-label={`Gerir “${adventure.title}”`}
        title="Gerir aventura"
        className="rounded-lg p-1.5 text-muted hover:bg-elevated hover:text-primary transition"
      >
        <MoreVertical className="w-4 h-4" />
      </button>
      {open && (
        <div className="absolute right-0 top-full z-30 mt-1 w-56 overflow-hidden rounded-xl border border-subtle bg-surface py-1 shadow-xl">
          <button
            className="flex items-center gap-2 w-full px-3 py-2 text-left text-xs text-secondary hover:bg-elevated hover:text-primary transition"
            onClick={() => {
              onClose()
              onRename()
            }}
          >
            <Edit2 className="w-3.5 h-3.5" />
            <span>Renomear</span>
          </button>
          <button
            className="flex items-center gap-2 w-full px-3 py-2 text-left text-xs text-secondary hover:bg-elevated hover:text-primary transition"
            onClick={exportZip}
          >
            <Download className="w-3.5 h-3.5" />
            <span>Exportar .zip (AI Dungeon)</span>
          </button>
          <button
            className="flex items-center gap-2 w-full px-3 py-2 text-left text-xs text-secondary hover:bg-elevated hover:text-primary transition disabled:opacity-50"
            onClick={savePackage}
            disabled={!!busy}
            title="Estado do motor, memórias dos NPCs, imagens, referências e vozes"
          >
            <Package className="w-3.5 h-3.5" />
            <span>Salvar pacote completo</span>
          </button>
          <button
            className="flex items-center gap-2 w-full px-3 py-2 text-left text-xs text-secondary hover:bg-elevated hover:text-primary transition disabled:opacity-50"
            onClick={duplicate}
            disabled={!!busy}
          >
            <Copy className="w-3.5 h-3.5" />
            <span>Duplicar</span>
          </button>
          <button
            className="flex items-center gap-2 w-full px-3 py-2 text-left text-xs text-danger-400 hover:bg-danger-950/40 hover:text-danger-300 transition"
            onClick={() => {
              onClose()
              onDelete()
            }}
          >
            <Trash2 className="w-3.5 h-3.5" />
            <span>Apagar</span>
          </button>
        </div>
      )}

    </div>
  )
}

// ---------------------------------------------------------------------------
// Modal "Renomear aventura": edita título (+ descrição opcional) → PATCH
// /api/adventures/:id → atualiza a lista local com a resposta.
function RenameModal({ adventure, onClose, onRenamed }) {
  const toast = useToast()
  const [title, setTitle] = useState(adventure.title || '')
  const [description, setDescription] = useState(adventure.description || '')
  const [saving, setSaving] = useState(false)

  const save = async () => {
    if (!title.trim()) return
    setSaving(true)
    try {
      const updated = await api.updateAdventure(adventure.id, {
        title: title.trim(),
        description: description.trim(),
      })
      onRenamed(updated)
      onClose()
    } catch (e) {
      toast(e.message)
      setSaving(false)
    }
  }

  return (
    <Modal title="Renomear aventura" onClose={onClose}>
      <div className="flex flex-col gap-4">
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium text-secondary">Título</span>
          <input
            autoFocus
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') save()
            }}
            className="rounded-lg border border-subtle bg-surface px-3 py-2 text-sm text-primary outline-none focus:border-accent-pri"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium text-secondary">
            Descrição <span className="text-muted">(opcional)</span>
          </span>
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            className="resize-y rounded-lg border border-subtle bg-surface px-3 py-2 text-sm text-primary outline-none focus:border-accent-pri"
          />
        </label>
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-lg border border-subtle px-4 py-2 text-sm text-secondary hover:bg-surface">
            Cancelar
          </button>
          <button
            onClick={save}
            disabled={saving || !title.trim()}
            className="rounded-lg bg-accent-pri px-4 py-2 text-sm font-semibold text-canvas hover:bg-accent-hov disabled:opacity-50"
          >
            {saving ? 'Salvando…' : 'Salvar'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

// ---------------------------------------------------------------------------
// Modal de confirmação de apagar: mostra o título e avisa que a aventura vai
// para a lixeira por 30 dias → DELETE /api/adventures/:id → sai da lista local.
function DeleteModal({ adventure, onClose, onDeleted }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)

  const confirm = async () => {
    setBusy(true)
    try {
      await api.deleteAdventure(adventure.id)
      onDeleted()
      onClose()
    } catch (e) {
      toast(e.message)
      setBusy(false)
    }
  }

  return (
    <Modal title="Apagar aventura" onClose={onClose}>
      <div className="flex flex-col gap-4">
        <p className="text-sm text-secondary">
          Apagar <span className="font-semibold text-primary">“{adventure.title}”</span>?
        </p>
        <p className="rounded-lg border border-warn-800 bg-warn-950/40 p-3 text-sm text-warn-200">
          A aventura vai para a lixeira com a história, as fichas e as memórias. Você pode restaurar
          por 30 dias; depois disso ela é apagada de vez.
        </p>
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-lg border border-subtle px-4 py-2 text-sm text-secondary hover:bg-surface">
            Cancelar
          </button>
          <button
            onClick={confirm}
            disabled={busy}
            className="rounded-lg bg-danger-700 px-4 py-2 text-sm font-semibold text-white hover:bg-danger-600 disabled:opacity-50"
          >
            {busy ? 'Apagando…' : 'Mover para a lixeira'}
          </button>
        </div>
      </div>
    </Modal>
  )
}
