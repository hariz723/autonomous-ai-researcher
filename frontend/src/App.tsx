import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { ProtectedRoute } from './components/ProtectedRoute';
import { LoginRegisterPage } from './pages/LoginRegisterPage';
import { DashboardPage } from './pages/DashboardPage';
import { NewResearchPage } from './pages/NewResearchPage';
import { ExecutionMonitorPage } from './pages/ExecutionMonitorPage';
import { AgentTimelinePage } from './pages/AgentTimelinePage';
import { DocumentLibraryPage } from './pages/DocumentLibraryPage';
import { ReportViewerPage } from './pages/ReportViewerPage';
import { ApprovalDashboardPage } from './pages/ApprovalDashboardPage';
import { HistoryPage } from './pages/HistoryPage';
import { SettingsPage } from './pages/SettingsPage';

function ProtectedPage({ children }: { children: React.ReactNode }) {
  return (
    <ProtectedRoute>
      <AppShell>{children}</AppShell>
    </ProtectedRoute>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginRegisterPage />} />
      <Route path="/" element={<Navigate to="/dashboard" replace />} />
      <Route
        path="/dashboard"
        element={
          <ProtectedPage>
            <DashboardPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/runs/new"
        element={
          <ProtectedPage>
            <NewResearchPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/research/new"
        element={
          <ProtectedPage>
            <NewResearchPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/runs/:sessionId"
        element={
          <ProtectedPage>
            <ExecutionMonitorPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/runs/:sessionId/timeline"
        element={
          <ProtectedPage>
            <AgentTimelinePage />
          </ProtectedPage>
        }
      />
      <Route
        path="/documents"
        element={
          <ProtectedPage>
            <DocumentLibraryPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/reports/:reportId"
        element={
          <ProtectedPage>
            <ReportViewerPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/approvals"
        element={
          <ProtectedPage>
            <ApprovalDashboardPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/history"
        element={
          <ProtectedPage>
            <HistoryPage />
          </ProtectedPage>
        }
      />
      <Route
        path="/settings"
        element={
          <ProtectedPage>
            <SettingsPage />
          </ProtectedPage>
        }
      />
      <Route path="*" element={<Navigate to="/dashboard" replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}

export default App;
