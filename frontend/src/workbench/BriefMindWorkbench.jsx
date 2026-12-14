import { useCallback, useEffect, useState } from 'react';
import { Loader2, X } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import AuthScreen from './AuthScreen';
import TopMenuBar from './TopMenuBar';
import ActivityBar from './ActivityBar';
import Sidebar from './Sidebar';
import EditorTabs from './EditorTabs';
import EditorArea from './EditorArea';
import BottomPanel from './BottomPanel';
import AgentPanel from './AgentPanel';
import StatusBar from './StatusBar';
import CommandPalette from './CommandPalette';
import ProductModeView from './ProductModeView';
import ManageTerminalsModal from '../components/ManageTerminalsModal';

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
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-5 text-[14px] text-[var(--bm-text)] shadow-2xl"
      >
        <div className="mb-4 flex items-center justify-between">
          <span className="text-[15px] font-semibold text-[var(--bm-text-bright)]">
            New Workspace Project
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {error && (
          <div className="mb-3 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[13px] text-rose-300">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label className="block text-[13px] font-medium text-[var(--bm-text-secondary)]">
              Project / Folder Name
            </label>
            <input
              type="text"
              autoFocus
              required
              disabled={busy}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. my-saas-dashboard"
              className="w-full rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-3 py-2 text-[14px] text-[var(--bm-text-bright)] outline-none transition-colors focus:border-[var(--bm-accent)]"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-[var(--bm-border)] px-3.5 py-2 text-[13px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy || !name.trim()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--bm-accent)] px-4 py-2 text-[13px] font-medium text-white hover:bg-[var(--bm-accent-hover)] disabled:opacity-40"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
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
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-5 text-[14px] text-[var(--bm-text)] shadow-2xl space-y-5"
      >
        <div className="flex items-center justify-between border-b border-[var(--bm-border)] pb-3">
          <span className="text-[16px] font-semibold text-[var(--bm-text-bright)]">
            IDE Settings
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <div>
              <div className="text-[14px] font-medium text-[var(--bm-text-bright)]">
                Appearance Theme
              </div>
              <div className="text-[12.5px] text-[var(--bm-text-muted)]">
                Switch between Antigravity Dark and Light themes
              </div>
            </div>
            <div className="flex gap-1.5">
              {['dark', 'light'].map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => wb.setTheme(m)}
                  className={`rounded-lg border px-3 py-1.5 text-[13px] font-medium capitalize transition-colors ${
                    wb.theme === m
                      ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                      : 'border-[var(--bm-border)] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center justify-between gap-4 border-t border-[var(--bm-border)] pt-4">
            <div>
              <div className="text-[14px] font-medium text-[var(--bm-text-bright)]">
                Editor &amp; Terminal Font Size
              </div>
              <div className="text-[12.5px] text-[var(--bm-text-muted)]">
                Adjust code legibility across editor tabs and shell
              </div>
            </div>
            <div className="flex gap-1">
              {[13, 14, 15, 16].map((sz) => (
                <button
                  key={sz}
                  type="button"
                  onClick={() => wb.setEditorFontSize(sz)}
                  className={`rounded-lg border px-2.5 py-1.5 font-mono text-[12.5px] font-medium transition-colors ${
                    (wb.editorFontSize || 14) === sz
                      ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                      : 'border-[var(--bm-border)] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
                  }`}
                >
                  {sz}px
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-2 border-t border-[var(--bm-border)] pt-4">
            <label className="block text-[13px] font-medium text-[var(--bm-text-secondary)]">
              Backend API URL
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={urlDraft}
                onChange={(e) => setUrlDraft(e.target.value)}
                className="flex-1 rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-3 py-2 font-mono text-[13px] text-[var(--bm-text-bright)] outline-none focus:border-[var(--bm-accent)]"
              />
              <button
                type="button"
                onClick={() => setApiBaseUrl(urlDraft)}
                className="rounded-lg bg-[var(--bm-accent)] px-3.5 py-2 text-[13px] font-medium text-white hover:bg-[var(--bm-accent-hover)]"
              >
                Save
              </button>
            </div>
          </div>

          <div className="flex items-center justify-between gap-4 border-t border-[var(--bm-border)] pt-4">
            <div>
              <div className="text-[14px] font-medium text-[var(--bm-text-bright)]">
                Advanced Developer Controls
              </div>
              <div className="text-[12.5px] text-[var(--bm-text-muted)]">
                Show MCP activity tab and internal agent tool traces
              </div>
            </div>
            <button
              type="button"
              onClick={() => wb.toggleDeveloperMode()}
              className={`rounded-lg border px-3 py-1.5 text-[13px] font-medium transition-colors ${
                wb.developerMode
                  ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                  : 'border-[var(--bm-border)] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
              }`}
            >
              {wb.developerMode ? 'Enabled' : 'Disabled'}
            </button>
          </div>

          <div className="flex items-center justify-between border-t border-[var(--bm-border)] pt-4">
            <span className="truncate text-[13.5px] text-[var(--bm-text-secondary)]">
              {currentUser ? currentUser.email : 'Local workspace session'}
            </span>
            {currentUser ? (
              <button
                type="button"
                onClick={async () => {
                  onClose();
                  await logoutUser();
                  useWorkbenchStore.getState().resetUserWorkspace();
                }}
                className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3.5 py-1.5 text-[13px] font-medium text-rose-400 hover:bg-rose-500/20"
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
                className="rounded-lg border border-[var(--bm-border-strong)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]"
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
  const [bottomPanelInitialized, setBottomPanelInitialized] = useState(
    () => Boolean(useWorkbenchStore.getState().terminalVisible)
  );

  useEffect(() => {
    if (wb.terminalVisible && !bottomPanelInitialized) {
      setBottomPanelInitialized(true);
    }
  }, [wb.terminalVisible, bottomPanelInitialized]);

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
    return <AuthScreen isModal={false} />;
  }

  return (
    <div
      data-theme={wb.theme}
      className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--bm-bg)] text-[14px] text-[var(--bm-text)]"
    >
      {/* Top Application Menu Bar */}
      <TopMenuBar onSwitchProject={handleSwitchProject} />

      {/* Main Workbench Body: Product Mode or Antigravity Developer Mode */}
      {wb.uiMode === 'product' ? (
        <ProductModeView onSwitchProject={handleSwitchProject} />
      ) : (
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
                className="w-[3px] shrink-0 cursor-col-resize bg-transparent transition-colors hover:bg-[var(--bm-accent)]/60"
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
            {bottomPanelInitialized && (
              <>
                <div
                  onMouseDown={startResize('terminal')}
                  title="Resize terminal panel"
                  className={`h-[3px] shrink-0 cursor-row-resize bg-transparent transition-colors hover:bg-[var(--bm-accent)]/60 ${
                    wb.terminalVisible ? '' : 'hidden'
                  }`}
                />
                <BottomPanel hidden={!wb.terminalVisible} />
              </>
            )}
          </div>

          {/* Right Persistent Antigravity Agent Panel */}
          {wb.agentPanelVisible && (
            <>
              <div
                onMouseDown={startResize('agent')}
                title="Resize agent panel"
                className="w-[3px] shrink-0 cursor-col-resize bg-transparent transition-colors hover:bg-[var(--bm-accent)]/60"
              />
              <AgentPanel
                key={activeProjectId || 'briefmind-no-project'}
                onSwitchProject={handleSwitchProject}
              />
            </>
          )}
        </div>
      )}

      {/* Bottom Status Bar */}
      <StatusBar />

      {/* Overlays */}
      {wb.commandPaletteOpen && (
        <CommandPalette onSwitchProject={handleSwitchProject} />
      )}
      {wb.manageTerminalsOpen && (
        <ManageTerminalsModal
          onClose={() => wb.setManageTerminalsOpen(false)}
          onReconnectSession={async (sess) => {
            const build = useWorkbenchStore
              .getState()
              .builds.find((b) => b.id === sess.build_id);
            if (build?.linked_project_id) {
              await handleSwitchProject(build.linked_project_id);
            } else if (sess.build_id) {
              await useWorkbenchStore.getState().loadBuild(sess.build_id);
            }
            useWorkbenchStore.getState().setUiMode('developer');
            useWorkbenchStore.getState().setActiveBottomTab('terminal');
          }}
        />
      )}
      {wb.authModalOpen && (
        <AuthScreen
          isModal
          onClose={() => wb.setAuthModalOpen(false)}
        />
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
