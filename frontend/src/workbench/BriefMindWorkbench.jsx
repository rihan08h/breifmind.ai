import { useCallback, useEffect, useState } from 'react';
import { Loader2, X } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import TopMenuBar from './TopMenuBar';
import ActivityBar from './ActivityBar';
import Sidebar from './Sidebar';
import EditorTabs from './EditorTabs';
import EditorArea from './EditorArea';
import BottomPanel from './BottomPanel';
import AgentPanel from './AgentPanel';
import StatusBar from './StatusBar';
import CommandPalette from './CommandPalette';

function AuthModal({ onClose }) {
  const loginUser = useAppStore((s) => s.loginUser);
  const registerUser = useAppStore((s) => s.registerUser);
  const syncProjectsFromBackend = useAppStore((s) => s.syncProjectsFromBackend);
  const [mode, setMode] = useState('login');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      if (mode === 'login') {
        await loginUser({ email: email.trim(), password });
      } else {
        await registerUser({ name: name.trim(), email: email.trim(), password });
      }
      useWorkbenchStore.getState().setAuthModalOpen(false);
      onClose?.();
      // Sync user projects in background after closing auth overlay so UI never stalls or blanks
      syncProjectsFromBackend().catch(() => null);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      setError(
        typeof detail === 'string'
          ? detail
          : Array.isArray(detail)
            ? detail.map((d) => d.msg || String(d)).join('; ')
            : err.message || 'Authentication failed.'
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-sm rounded border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 text-[12px] text-[var(--bm-text)] shadow-xl">
        <div className="mb-3 flex items-center justify-between">
          <span className="font-semibold">
            {mode === 'login' ? 'Sign In to BriefMind' : 'Create BriefMind Account'}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        {error && (
          <div className="mb-2 rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-300">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-2.5">
          {mode === 'register' && (
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Full name"
              className="w-full rounded border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 outline-none"
            />
          )}
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Email address"
            className="w-full rounded border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 outline-none"
          />
          <input
            type="password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Password"
            className="w-full rounded border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 outline-none"
          />
          <button
            type="submit"
            disabled={busy}
            className="flex w-full items-center justify-center gap-1.5 rounded bg-[var(--bm-accent)] py-1.5 font-medium text-white hover:opacity-90 disabled:opacity-40"
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {mode === 'login' ? 'Sign In' : 'Register'}
          </button>
        </form>

        <button
          type="button"
          onClick={() => setMode((m) => (m === 'login' ? 'register' : 'login'))}
          className="mt-3 w-full text-center text-[11px] text-[var(--bm-accent)] hover:underline"
        >
          {mode === 'login'
            ? 'Need an account? Register'
            : 'Already have an account? Sign in'}
        </button>
      </div>
    </div>
  );
}

function NewProjectModal({ onClose, onCreated }) {
  const createEmptyProject = useAppStore((s) => s.createEmptyProject);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    setError('');
    try {
      const created = await createEmptyProject(name.trim());
      await onCreated(created);
      onClose();
    } catch (err) {
      setError(err?.response?.data?.detail || err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-md rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-4 text-[12px] text-[var(--bm-text)] shadow-2xl">
        <div className="mb-3 flex items-center justify-between">
          <span className="font-semibold text-[var(--bm-text-bright)]">New Project</span>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        {error && (
          <div className="mb-2 rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-300">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-3">
          <div className="space-y-1">
            <label className="block text-[11px] font-medium text-[var(--bm-text-secondary)]">
              Project / Folder Name
            </label>
            <input
              type="text"
              autoFocus
              required
              disabled={busy}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. my-calculator"
              className="w-full rounded border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12.5px] text-[var(--bm-text-bright)] outline-none focus:border-[var(--bm-accent)]"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-[var(--bm-border)] px-3 py-1.5 text-[11.5px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy || !name.trim()}
              className="inline-flex items-center gap-1.5 rounded bg-[var(--bm-accent)] px-3.5 py-1.5 text-[11.5px] font-medium text-white hover:opacity-90 disabled:opacity-40"
            >
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Create Project
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

function SettingsModal({ onClose }) {
  const apiBaseUrl = useAppStore((s) => s.apiBaseUrl);
  const setApiBaseUrl = useAppStore((s) => s.setApiBaseUrl);
  const currentUser = useAppStore((s) => s.currentUser);
  const logoutUser = useAppStore((s) => s.logoutUser);
  const wb = useWorkbenchStore();
  const [urlDraft, setUrlDraft] = useState(apiBaseUrl);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-md rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-4 text-[12px] text-[var(--bm-text)] shadow-2xl space-y-4">
        <div className="flex items-center justify-between border-b border-[var(--bm-border)] pb-2.5">
          <span className="font-semibold text-[var(--bm-text-bright)]">Settings</span>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <div className="font-medium text-[var(--bm-text-bright)]">Theme</div>
              <div className="text-[11px] text-[var(--bm-text-muted)]">Dark or Light IDE</div>
            </div>
            <div className="flex gap-1">
              {['dark', 'light'].map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => wb.setTheme(m)}
                  className={`rounded border px-2.5 py-1 text-[11px] capitalize ${
                    wb.theme === m
                      ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                      : 'border-[var(--bm-border)] hover:bg-[var(--bm-hover)]'
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-1.5 border-t border-[var(--bm-border)] pt-3">
            <label className="block text-[11px] font-medium text-[var(--bm-text-secondary)]">
              Backend API URL
            </label>
            <div className="flex gap-1.5">
              <input
                type="text"
                value={urlDraft}
                onChange={(e) => setUrlDraft(e.target.value)}
                className="flex-1 rounded border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2 py-1 font-mono text-[11.5px] text-[var(--bm-text-bright)] outline-none"
              />
              <button
                type="button"
                onClick={() => setApiBaseUrl(urlDraft)}
                className="rounded bg-[var(--bm-accent)] px-2.5 py-1 text-[11px] font-medium text-white"
              >
                Save
              </button>
            </div>
          </div>

          <div className="flex items-center justify-between border-t border-[var(--bm-border)] pt-3">
            <div>
              <div className="font-medium text-[var(--bm-text-bright)]">
                Advanced Developer Controls
              </div>
              <div className="text-[11px] text-[var(--bm-text-muted)]">
                Show MCP activity and internal tool traces
              </div>
            </div>
            <button
              type="button"
              onClick={() => wb.toggleDeveloperMode()}
              className={`rounded border px-2.5 py-1 text-[11px] font-medium ${
                wb.developerMode
                  ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                  : 'border-[var(--bm-border)] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
              }`}
            >
              {wb.developerMode ? 'On' : 'Off'}
            </button>
          </div>

          <div className="flex items-center justify-between border-t border-[var(--bm-border)] pt-3">
            <span className="text-[11.5px] text-[var(--bm-text-secondary)]">
              {currentUser ? currentUser.email : 'Local workspace session'}
            </span>
            {currentUser ? (
              <button
                type="button"
                onClick={async () => {
                  await logoutUser();
                  useWorkbenchStore.getState().resetUserWorkspace();
                }}
                className="rounded border border-rose-500/40 px-2.5 py-1 text-[11px] text-rose-300"
              >
                Sign Out
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  wb.setAuthModalOpen(true);
                }}
                className="rounded border border-[var(--bm-border-strong)] px-2.5 py-1 text-[11px] text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]"
              >
                Sign In
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export default function BriefMindWorkbench() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const currentUser = useAppStore((s) => s.currentUser);
  const authRequired = useAppStore((s) => s.authRequired);
  const syncProjectsFromBackend = useAppStore((s) => s.syncProjectsFromBackend);
  const loadCapabilities = useAppStore((s) => s.loadCapabilities);
  const loadAgentStatus = useAppStore((s) => s.loadAgentStatus);
  const loadCurrentUser = useAppStore((s) => s.loadCurrentUser);
  const loadAuthConfig = useAppStore((s) => s.loadAuthConfig);
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const loadProjectIntelligence = useAppStore((s) => s.loadProjectIntelligence);
  const loadProjectAgentMessages = useAppStore((s) => s.loadProjectAgentMessages);
  const expireAuthSession = useAppStore((s) => s.expireAuthSession);

  const wb = useWorkbenchStore();

  const handleSwitchProject = useCallback(
    async (projectId) => {
      if (!projectId) return;
      setActiveProjectId(projectId);
      const proj = useAppStore.getState().projects.find((p) => p.id === projectId);
      await Promise.all([
        loadProjectIntelligence(projectId),
        loadProjectAgentMessages(projectId),
        useWorkbenchStore
          .getState()
          .ensureWorkspaceForProject(projectId, proj?.title || null)
          .catch(() => null),
      ]);
    },
    [setActiveProjectId, loadProjectIntelligence, loadProjectAgentMessages]
  );

  // Initial bootstrap + legacy URL compatibility (normalizes to `/`)
  useEffect(() => {
    let cancelled = false;
    (async () => {
      await Promise.allSettled([
        loadAuthConfig(),
        loadCurrentUser(),
        loadCapabilities(),
        loadAgentStatus(),
      ]);
      if (cancelled) return;

      const initialState = useAppStore.getState();
      if (!initialState.authRequired || initialState.currentUser) {
        await syncProjectsFromBackend().catch(() => null);
      }

      const state = useAppStore.getState();
      const firstId = state.activeProjectId || state.projects[0]?.id || null;
      if (firstId) {
        await handleSwitchProject(firstId);
      }

      // Normalize any legacy URL path to `/`
      if (window.location.pathname !== '/' || window.location.search) {
        window.history.replaceState({}, '', '/');
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [
    loadCurrentUser,
    loadAuthConfig,
    loadCapabilities,
    loadAgentStatus,
    syncProjectsFromBackend,
    handleSwitchProject,
  ]);

  // Whenever a user signs in or signs up, close any auth modal and hydrate their workspace cleanly
  useEffect(() => {
    if (!currentUser?.id) return;
    let cancelled = false;
    useWorkbenchStore.getState().setAuthModalOpen(false);
    (async () => {
      await Promise.allSettled([
        loadCapabilities(),
        loadAgentStatus(),
        syncProjectsFromBackend(),
      ]);
      if (cancelled) return;
      const st = useAppStore.getState();
      const firstId = st.activeProjectId || st.projects[0]?.id || null;
      if (firstId) {
        await handleSwitchProject(firstId);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [
    currentUser?.id,
    loadCapabilities,
    loadAgentStatus,
    syncProjectsFromBackend,
    handleSwitchProject,
  ]);

  useEffect(() => {
    const expireSession = () => {
      expireAuthSession();
      useWorkbenchStore.getState().resetUserWorkspace();
    };
    window.addEventListener('briefmind-session-expired', expireSession);
    return () => window.removeEventListener('briefmind-session-expired', expireSession);
  }, [expireAuthSession]);

  // Global IDE keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && (e.key.toLowerCase() === 'k' || (e.shiftKey && e.key.toLowerCase() === 'p'))) {
        e.preventDefault();
        useWorkbenchStore
          .getState()
          .setCommandPaletteOpen(!useWorkbenchStore.getState().commandPaletteOpen);
      } else if (mod && e.key.toLowerCase() === 's') {
        const s = useWorkbenchStore.getState();
        const activeTab = s.openTabs.find((t) => t.id === s.activeTabId);
        if (activeTab?.type === 'file') {
          e.preventDefault();
          s.saveFile(activeTab.buildId, activeTab.filePath);
        }
      } else if (mod && e.key === '`') {
        e.preventDefault();
        useWorkbenchStore.getState().toggleTerminal();
      } else if (e.key === 'Escape') {
        useWorkbenchStore.getState().setCommandPaletteOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  // Drag resize helpers
  const startResize = (direction) => (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const startY = e.clientY;
    const initialSidebar = wb.sidebarWidth;
    const initialAgent = wb.agentPanelWidth;
    const initialTerminal = wb.terminalHeight;

    const onMove = (ev) => {
      if (direction === 'sidebar') {
        wb.setSidebarWidth(initialSidebar + (ev.clientX - startX));
      } else if (direction === 'agent') {
        wb.setAgentPanelWidth(initialAgent - (ev.clientX - startX));
      } else if (direction === 'terminal') {
        wb.setTerminalHeight(initialTerminal - (ev.clientY - startY));
      }
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  if (authRequired && !currentUser) {
    return (
      <div
        data-theme={wb.theme}
        className="flex h-screen w-screen items-center justify-center bg-[var(--bm-bg)] text-[var(--bm-text)]"
      >
        <AuthModal onClose={() => wb.setAuthModalOpen(false)} />
      </div>
    );
  }

  return (
    <div
      data-theme={wb.theme}
      className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--bm-bg)] text-[var(--bm-text)]"
    >
      {/* Top Application Menu Bar */}
      <TopMenuBar onSwitchProject={handleSwitchProject} />

      {/* Main Workbench Body */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left Activity Bar */}
        <ActivityBar />

        {/* Left Contextual Explorer */}
        {wb.explorerVisible && (
          <>
            <Sidebar />
            <div
              onMouseDown={startResize('sidebar')}
              title="Resize explorer"
              className="w-1 shrink-0 cursor-col-resize bg-transparent hover:bg-[var(--bm-accent)]/50"
            />
          </>
        )}

        {/* Center Editor + Bottom Terminal Column */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <EditorTabs />
          <EditorArea
            onCreateProject={() => wb.setNewProjectModalOpen(true)}
            onSwitchProject={handleSwitchProject}
          />
          {wb.terminalVisible && (
            <>
              <div
                onMouseDown={startResize('terminal')}
                title="Resize terminal panel"
                className="h-1 shrink-0 cursor-row-resize bg-transparent hover:bg-[var(--bm-accent)]/50"
              />
              <BottomPanel />
            </>
          )}
        </div>

        {/* Right Persistent Agent Panel */}
        {wb.agentPanelVisible && (
          <>
            <div
              onMouseDown={startResize('agent')}
              title="Resize agent panel"
              className="w-1 shrink-0 cursor-col-resize bg-transparent hover:bg-[var(--bm-accent)]/50"
            />
            <AgentPanel
              key={activeProjectId || 'briefmind-no-project'}
              onSwitchProject={handleSwitchProject}
            />
          </>
        )}
      </div>

      {/* Bottom Status Bar */}
      <StatusBar />

      {/* Overlays */}
      {wb.commandPaletteOpen && (
        <CommandPalette onSwitchProject={handleSwitchProject} />
      )}
      {wb.authModalOpen && (
        <AuthModal onClose={() => wb.setAuthModalOpen(false)} />
      )}
      {wb.settingsModalOpen && (
        <SettingsModal onClose={() => wb.setSettingsModalOpen(false)} />
      )}
      {wb.newProjectModalOpen && (
        <NewProjectModal
          onClose={() => wb.setNewProjectModalOpen(false)}
          onCreated={async (created) => {
            await handleSwitchProject(created.id);
          }}
        />
      )}
    </div>
  );
}
