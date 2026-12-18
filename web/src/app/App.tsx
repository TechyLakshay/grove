import { useEffect } from 'react';
import { Route, Routes, useNavigate } from 'react-router-dom';
import { setUnauthorizedHandler } from '../api/client';
import { ActivityPage } from '../pages/activity/ActivityPage';
import { ApprovalsPage } from '../pages/approvals/ApprovalsPage';
import { ChatPage } from '../pages/chat/ChatPage';
import { ConnectorsPage } from '../pages/connectors/ConnectorsPage';
import { CustomizePage } from '../pages/customize/CustomizePage';
import { HomePage } from '../pages/home/HomePage';
import { LoginPage } from '../pages/login/LoginPage';
import { MemoriesPage } from '../pages/memories/MemoriesPage';
import { NotFoundPage } from '../pages/NotFoundPage';
import { SchedulesPage } from '../pages/schedules/SchedulesPage';
import { SettingsPage } from '../pages/settings/SettingsPage';
import { TodosPage } from '../pages/todos/TodosPage';
import { AppShell } from './AppShell';
import { AppDataProvider } from './appData';
import { RequireAuth, type LoginState } from './RequireAuth';

/** All of Grove's routes. Everything except /login needs a signed-in session. */
export function App() {
  useSignOutRedirect();
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireAuth />}>
        <Route
          path="/customize"
          element={
            <AppDataProvider>
              <CustomizePage />
            </AppDataProvider>
          }
        />
        <Route element={<AppShell />}>
          <Route index element={<HomePage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/chat/:conversationId" element={<ChatPage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/todos" element={<TodosPage />} />
          <Route path="/schedules" element={<SchedulesPage />} />
          <Route path="/activity" element={<ActivityPage />} />
          <Route path="/memories" element={<MemoriesPage />} />
          <Route path="/connectors" element={<ConnectorsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Route>
    </Routes>
  );
}

/** When any call answers 401, go to /login and remember where the owner was. */
function useSignOutRedirect() {
  const navigate = useNavigate();
  useEffect(() => {
    setUnauthorizedHandler(() => {
      const { pathname, search } = window.location;
      if (pathname === '/login') return;
      const state: LoginState = { from: `${pathname}${search}` };
      navigate('/login', { replace: true, state });
    });
    return () => setUnauthorizedHandler(() => {});
  }, [navigate]);
}
