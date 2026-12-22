import {Suspense, lazy} from 'react'
import {Link, Route, Routes} from 'react-router-dom'
import {AuthGate} from './auth/AuthGate'
import {AppShell} from './components/AppShell'
import {Spinner} from './components/ui'
import {ProjectsPage} from './pages/ProjectsPage'
import {CreateProjectPage} from './pages/CreateProjectPage'
import {WorkspacePage, IndexPage} from './pages/WorkspacePage'
import {AnalysisHistoryPage} from './pages/AnalysisHistoryPage'

const GraphPage = lazy(() => import('./pages/GraphPage').then(module => ({default: module.GraphPage})))

export default function App() {
  return <AuthGate><Routes>
    <Route path="/" element={<AppShell><ProjectsPage /></AppShell>} />
    <Route path="/projects/new" element={<AppShell><ProjectsPage /><CreateProjectPage /></AppShell>} />
    <Route path="/projects/:projectId" element={<WorkspacePage />}>
      <Route path="history" element={<AnalysisHistoryPage />} />
      <Route path="index" element={<IndexPage />} />
      <Route path="graph" element={<Suspense fallback={<Spinner label="正在加载代码图谱…" />}><GraphPage /></Suspense>} />
    </Route>
    <Route path="*" element={<AppShell><p>页面不存在。 <Link className="textlink" to="/">返回项目列表</Link></p></AppShell>} />
  </Routes></AuthGate>
}
