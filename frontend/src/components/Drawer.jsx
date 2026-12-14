import { Suspense, lazy, useState } from 'react'
import { useDialog } from '../hooks/useDialog.js'
import CardsTab from './drawer/CardsTab.jsx'
import NpcsTab from './drawer/NpcsTab.jsx'
import MemoryTab from './drawer/MemoryTab.jsx'
import ConfigTab from './drawer/ConfigTab.jsx'
import DetailsTab from './drawer/DetailsTab.jsx'
import ConsistencyTab from './drawer/ConsistencyTab.jsx'
import SimTab from './drawer/SimTab.jsx'
import {
  BookOpen,
  Users,
  Brain,
  Sliders,
  Sparkles,
  Settings,
  Info,
  X,
  ChevronRight,
  ShieldCheck,
  ScrollText,
  MoreHorizontal,
} from 'lucide-react'

// Retratos 2D, carregados sob demanda.
const AvatarsTab = lazy(() => import('./drawer/AvatarsTab.jsx'))

// As cinco primeiras ficam sempre à vista; as `extra` aparecem em "Mais".
export const INSPECTOR_TABS = [
  { id: 'cards', label: 'Fichas', icon: BookOpen },
  { id: 'npcs', label: 'NPCs', icon: Users },
  { id: 'sim', label: 'Diário', icon: ScrollText },
  { id: 'memory', label: 'Memória', icon: Brain },
  { id: 'controls', label: 'Controles', icon: Sliders },
  { id: 'avatars', label: 'Avatares', icon: Sparkles, extra: true },
  { id: 'consistency', label: 'Checagem', icon: ShieldCheck, extra: true },
  { id: 'details', label: 'Detalhes', icon: Info, extra: true },
  { id: 'config', label: 'Configurações', icon: Settings, extra: true },
]

export function InspectorPane({
  adventure,
  currentUser,
  onAdventureChange,
  tab,
  setTab,
  onClose,
  isDocked = false,
  controlsComponent = null,
  simVersion = 0,
}) {
  const [showExtra, setShowExtra] = useState(false)
  return (
    <aside
      className={`flex h-full min-w-0 max-w-full flex-col bg-surface border-subtle ${
        isDocked
          ? 'w-full border-l'
          : 'h-full w-full border-l shadow-2xl pb-safe sm:w-[min(24rem,calc(100%-1rem))]'
      }`}
    >
      {/* Inspector Header with Tab Navigation */}
      <div className="flex items-start justify-between gap-1 border-b border-subtle bg-surface/90 px-2 py-1.5 pt-[max(0.5rem,env(safe-area-inset-top))] sm:gap-1.5 sm:px-3 sm:py-2">
        <div className="flex min-w-0 flex-1 flex-wrap gap-1" role="tablist" aria-label="Painel da aventura">
          {INSPECTOR_TABS.filter((t) => !t.extra || showExtra || t.id === tab).map((t) => {
            const Icon = t.icon
            const active = tab === t.id
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(t.id)}
                className={`inline-flex min-h-9 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium transition ${
                  active
                    ? 'bg-accent-pri/15 text-accent-pri'
                    : 'text-secondary hover:bg-elevated hover:text-primary'
                }`}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{t.label}</span>
              </button>
            )
          })}
          <button
            type="button"
            onClick={() => setShowExtra((v) => !v)}
            aria-expanded={showExtra}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium text-muted transition hover:bg-elevated hover:text-primary"
          >
            <MoreHorizontal className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{showExtra ? 'Menos' : 'Mais'}</span>
          </button>
        </div>

        {onClose && (
          <button
            onClick={onClose}
            type="button"
            className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-secondary hover:bg-elevated hover:text-primary transition"
            aria-label="Fechar painel"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        )}
      </div>

      {/* Tab Content Body */}
      <div className="min-w-0 flex-1 overflow-x-hidden overflow-y-auto p-3 text-primary sm:p-4">
        {tab === 'cards' && <CardsTab adventure={adventure} />}
        {tab === 'npcs' && <NpcsTab key={`${adventure.id}:${currentUser}`} adventure={adventure} currentUser={currentUser} />}
        {tab === 'memory' && <MemoryTab adventure={adventure} />}
        {tab === 'controls' && (
          <div>
            {controlsComponent ? (
              controlsComponent
            ) : (
              <p className="text-xs text-muted text-center py-8">
                Nenhum controle dinâmico gerado para esta aventura ainda.
              </p>
            )}
          </div>
        )}
        {tab === 'avatars' && (
          <Suspense fallback={<p className="py-8 text-center text-xs text-muted">Carregando retratos…</p>}>
            <AvatarsTab adventure={adventure} />
          </Suspense>
        )}
        {tab === 'consistency' && <ConsistencyTab adventure={adventure} />}
        {tab === 'config' && <ConfigTab adventure={adventure} />}
        {tab === 'details' && <DetailsTab adventure={adventure} onAdventureChange={onAdventureChange} />}
        {tab === 'sim' && (
          <SimTab adventure={adventure} onAdventureChange={onAdventureChange} version={simVersion} />
        )}
      </div>
    </aside>
  )
}

// Slide-over modal Drawer for mobile / narrow viewports
export default function Drawer({
  open,
  onClose,
  adventure,
  currentUser,
  onAdventureChange,
  tab,
  setTab,
  controlsComponent,
  simVersion = 0,
}) {
  const [internalTab, setInternalTab] = useState('cards')
  const activeTab = tab || internalTab
  const handleTabChange = setTab || setInternalTab
  const dialogRef = useDialog(Boolean(open), onClose)

  if (!open) return null

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-label="Painel da aventura"
      tabIndex={-1}
      className="fixed inset-0 z-40 flex justify-end bg-black/60 backdrop-blur-sm animate-fade-in"
      onPointerDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <InspectorPane
        adventure={adventure}
        currentUser={currentUser}
        onAdventureChange={onAdventureChange}
        tab={activeTab}
        setTab={handleTabChange}
        onClose={onClose}
        isDocked={false}
        controlsComponent={controlsComponent}
        simVersion={simVersion}
      />
    </div>
  )
}
