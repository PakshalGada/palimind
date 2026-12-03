import { StrictMode, Suspense, lazy } from 'react'
import { createRoot } from 'react-dom/client'
import { AppProvider } from './AppContext'
import { ConfirmProvider } from './app/ConfirmDialog'
import ErrorBoundary from './app/ErrorBoundary'
import App from './App'
// Cascade order matters: Tailwind/shadcn defaults first, then Palimind's
// tokens and component layers so the design system always wins.
import '@fontsource-variable/geist';
import './index.css'
import './App.css'
import './app/activity/activity.css'

const ActivityPlayground = lazy(() => import('./app/activity/playground/Playground'))
const ComputerUsePanel = lazy(() => import('./features/desktop/ComputerUsePanel'))
const ScreenRegionOverlay = lazy(() => import('./features/desktop/ScreenRegionOverlay'))
const GhostCursorOverlay = lazy(() => import('./features/desktop/GhostCursorOverlay'))
// Palimind is dark-only. Remove preferences written by older dual-theme
// builds so an old `light` value cannot leak into anything that still reads it.
try {
  localStorage.removeItem('palimind:theme')
  localStorage.removeItem('theme')
} catch {
  // Storage can be unavailable in private mode; the fixed dark palette still applies.
}

const playground = import.meta.env.DEV && window.location.hash.startsWith('#/activity')
const secondaryWindow = new URLSearchParams(window.location.search).get('window')

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AppProvider>
      <ConfirmProvider>
        <ErrorBoundary>
          {playground ? (
            <Suspense fallback={null}>
              <ActivityPlayground />
            </Suspense>
          ) : secondaryWindow === 'computer-use' ? (
            <Suspense fallback={null}>
              <ComputerUsePanel />
            </Suspense>
          ) : secondaryWindow === 'region-overlay' ? (
            <Suspense fallback={null}>
              <ScreenRegionOverlay />
            </Suspense>
          ) : secondaryWindow === 'cursor-ghost' ? (
            <Suspense fallback={null}>
              <GhostCursorOverlay />
            </Suspense>
          ) : (
            <App />
          )}
        </ErrorBoundary>
      </ConfirmProvider>
    </AppProvider>
  </StrictMode>,
)
