import { lazy, Suspense } from 'react'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import AuthGate from './components/AuthGate.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import AskDialogHost from './components/AskDialogHost.jsx'
import GlobalSearch from './components/GlobalSearch.jsx'
import OfflineBanner from './components/OfflineBanner.jsx'
import MaintenanceBanner from './components/MaintenanceBanner.jsx'
import { ShellBell } from './components/NotificationBell.jsx'
import SceneShareHost from './components/SceneShareHost.jsx'
import { ToastProvider } from './components/Toast.jsx'
import { ThemeProvider } from './themeContext.jsx'
import Login from './pages/Login.jsx'

const Home = lazy(() => import('./pages/Home.jsx'))
const Play = lazy(() => import('./pages/Play.jsx'))
const ScenarioEditor = lazy(() => import('./pages/ScenarioEditor.jsx'))
const Settings = lazy(() => import('./pages/Settings.jsx'))
const Users = lazy(() => import('./pages/Users.jsx'))
const Catalog = lazy(() => import('./pages/Catalog.jsx'))
const VoyageWorlds = lazy(() => import('./pages/VoyageWorlds.jsx'))
const Mods = lazy(() => import('./pages/Mods.jsx'))
const Rulesets = lazy(() => import('./pages/Rulesets.jsx'))
const VisualNovel = lazy(() => import('./pages/VisualNovel.jsx'))
const JoinTable = lazy(() => import('./pages/JoinTable.jsx'))
const Profile = lazy(() => import('./pages/Profile.jsx'))
const SharedScene = lazy(() => import('./pages/SharedScene.jsx'))
const Gallery = lazy(() => import('./pages/Gallery.jsx'))

const routeFallback = (
  <div className="flex h-full items-center justify-center text-sm text-secondary">Carregando…</div>
)

// `bell`: onde ficam os avisos nesta tela. "float" (padrão) põe o sino da
// moldura no canto de cima; "menu" deixa só a caixa, aberta pelo menu da
// partida; "own" é a tela que já tem o sino no próprio cabeçalho; "none" é a
// tela sem login.
function Page({ children, bell = 'float' }) {
  // GlobalSearch: paleta de busca (Ctrl+K) disponível em toda página autenticada.
  return (
    <ErrorBoundary>
      <Suspense fallback={routeFallback}>{children}</Suspense>
      <GlobalSearch />
      {(bell === 'float' || bell === 'menu') && <ShellBell mode={bell} />}
    </ErrorBoundary>
  )
}

export default function App() {
  return (
    <ThemeProvider>
      <ToastProvider>
        <div className="flex h-full flex-col">
          <OfflineBanner />
          <MaintenanceBanner />
          <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="absolute inset-0">
              <BrowserRouter>
                <Routes>
                  <Route path="/login" element={<Login />} />
                  <Route path="/" element={<AuthGate><Page bell="own"><Home /></Page></AuthGate>} />
                  <Route path="/play/:id" element={<AuthGate><Page bell="menu"><Play /></Page></AuthGate>} />
                  <Route path="/adventures/:id/novel" element={<AuthGate><Page bell="none"><VisualNovel /></Page></AuthGate>} />
                  <Route path="/entrar" element={<AuthGate><Page><JoinTable /></Page></AuthGate>} />
                  <Route path="/entrar/:code" element={<AuthGate><Page><JoinTable /></Page></AuthGate>} />
                  <Route path="/galeria" element={<AuthGate><Page><Gallery /></Page></AuthGate>} />
                  <Route path="/catalog" element={<AuthGate><Page bell="own"><Catalog /></Page></AuthGate>} />
                  <Route path="/u/:name" element={<AuthGate><Page bell="own"><Profile /></Page></AuthGate>} />
                  <Route path="/c/:token" element={<Page bell="none"><SharedScene /></Page>} />
                  <Route path="/catalog/voyage" element={<AuthGate><Page><VoyageWorlds /></Page></AuthGate>} />
                  <Route path="/catalog/mods" element={<AuthGate><Page><Mods /></Page></AuthGate>} />
                  <Route path="/settings" element={<AuthGate><Page bell="own"><Settings /></Page></AuthGate>} />
                  <Route path="/users" element={<AuthGate><Page><Users /></Page></AuthGate>} />
                  <Route path="/rulesets" element={<AuthGate><Page><Rulesets /></Page></AuthGate>} />
                  <Route path="/scenarios/new" element={<AuthGate><Page><ScenarioEditor /></Page></AuthGate>} />
                  <Route path="/scenarios/:id/edit" element={<AuthGate><Page><ScenarioEditor /></Page></AuthGate>} />
                  <Route path="*" element={<AuthGate><Page bell="own"><Home /></Page></AuthGate>} />
                </Routes>
              </BrowserRouter>
              <SceneShareHost />
              <AskDialogHost />
            </div>
          </div>
        </div>
      </ToastProvider>
    </ThemeProvider>
  )
}
