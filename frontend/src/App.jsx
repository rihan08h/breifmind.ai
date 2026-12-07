import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import AppShell from './components/AppShell';
import WorkspacePage from './pages/WorkspacePage';
import ProjectsPage from './pages/ProjectsPage';
import BriefEditorPage from './pages/BriefEditorPage';
import RequirementsPage from './pages/RequirementsPage';
import SettingsPage from './pages/SettingsPage';
import CodeBuilderPage from './pages/CodeBuilderPage';
import EvaluationPage from './pages/EvaluationPage';

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="/" element={<WorkspacePage />} />
          <Route path="/build" element={<CodeBuilderPage />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/brief" element={<BriefEditorPage />} />
          <Route path="/brief/:id" element={<BriefEditorPage />} />
          <Route path="/requirements" element={<RequirementsPage />} />
          <Route path="/evaluation" element={<EvaluationPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
