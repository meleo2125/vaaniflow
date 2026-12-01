import { lazy, Suspense } from 'react'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import Rep from './routes/Rep'
const Erp = lazy(() => import('./routes/Erp'))
const Trace = lazy(() => import('./routes/Trace'))

export default function App() {
  return (
    <>
      <header className="site-header">
        <div className="header-inner">
          <NavLink className="wordmark" to="/rep">
            <span className="wordmark-icon" aria-hidden="true">V</span>
            VaaniFlow
          </NavLink>
          <nav className="site-nav" aria-label="Main navigation">
            <NavLink to="/rep">Rep</NavLink>
            <NavLink to="/trace">Trace</NavLink>
            <NavLink to="/erp">DistroOS</NavLink>
          </nav>
        </div>
      </header>
      <main className="page">
        <Routes>
          <Route path="/" element={<Navigate to="/rep" replace />} />
          <Route path="/rep" element={<Rep />} />
          <Route path="/trace" element={
            <Suspense fallback={<p className="panel notice" role="status">Loading Trace…</p>}>
              <Trace />
            </Suspense>
          } />
          <Route path="/erp" element={
            <Suspense fallback={<p className="panel notice" role="status">Loading Orders…</p>}>
              <Erp />
            </Suspense>
          } />
          <Route path="*" element={<Navigate to="/rep" replace />} />
        </Routes>
      </main>
    </>
  )
}
