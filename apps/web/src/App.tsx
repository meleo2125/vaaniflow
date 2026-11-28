import { Navigate, Route, Routes } from 'react-router-dom'
import Erp from './routes/Erp'
import Rep from './routes/Rep'
import Trace from './routes/Trace'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/rep" replace />} />
      <Route path="/rep" element={<Rep />} />
      <Route path="/trace" element={<Trace />} />
      <Route path="/erp" element={<Erp />} />
    </Routes>
  )
}
