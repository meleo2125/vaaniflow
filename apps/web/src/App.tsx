import { lazy, Suspense, useEffect } from 'react'
import { Link, NavLink, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { useI18n } from './i18n'
import Rep from './routes/Rep'
const Erp = lazy(() => import('./routes/Erp'))
const Trace = lazy(() => import('./routes/Trace'))

const icon = { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const

/** VaaniFlow's own frame: a rail on a desktop, a slim bar on a phone. The ERP has a separate frame. */
function VaaniFlowShell() {
  const { t } = useI18n()
  const { pathname } = useLocation()
  useEffect(() => {
    document.title = `${pathname.startsWith('/trace') ? t('nav.trace') : t('nav.rep')} · VaaniFlow`
  }, [pathname, t])
  return (
    <div className="vf">
      <a className="skip" href="#main">Skip to content</a>
      <header className="vf-rail">
        <NavLink className="vf-brand" to="/rep" aria-label="VaaniFlow, field sales">
          <img src="/logo-mark.svg" alt="" width="40" height="40" />
        </NavLink>
        <nav className="vf-nav" aria-label="VaaniFlow">
          <NavLink to="/rep">
            <svg {...icon}><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
            <span>{t('nav.rep')}</span>
          </NavLink>
          <NavLink to="/trace">
            <svg {...icon}><path d="M4 6h16M4 12h10M4 18h13" /></svg>
            <span>{t('nav.trace')}</span>
          </NavLink>
        </nav>
        <Link className="vf-erp" to="/erp" title="Open DistroOS, the ERP VaaniFlow writes to">
          <img src="/distroos-mark.svg" alt="" width="24" height="24" />
          <span>{t('nav.erp')}</span>
        </Link>
      </header>
      <main className="vf-main" id="main"><Outlet /></main>
    </div>
  )
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/rep" replace />} />
      <Route element={<VaaniFlowShell />}>
        <Route path="/rep" element={<Rep />} />
        <Route path="/trace" element={
          <Suspense fallback={<p className="panel notice" role="status">Loading trace…</p>}>
            <Trace />
          </Suspense>
        } />
      </Route>
      <Route path="/erp" element={
        <Suspense fallback={<p className="notice" role="status">Loading DistroOS…</p>}>
          <Erp />
        </Suspense>
      } />
      <Route path="*" element={<Navigate to="/rep" replace />} />
    </Routes>
  )
}
