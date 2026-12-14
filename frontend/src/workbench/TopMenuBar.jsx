import { useEffect, useRef, useState } from 'react';
import {
  ChevronDown,
  Code2,
  LogIn,
  LogOut,
  Moon,
  PanelBottom,
  PanelLeft,
  PanelRight,
  Search,
  Settings,
  Sparkles,
  Sun,
} from 'lucide-react';
import {
  getAgentProjectZipUrl,
  getPdfExportUrl,
  getVerificationReportExportUrl,
  restartBuildProcessRemote,
  startBuildProcessRemote,
  stopBuildProcessRemote,
} from '../services/api';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

function AntigravityBrandIcon() {
  return (
    <svg viewBox="0 0 24 24" className="h-[20px] w-[20px] shrink-0" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="ag-brand-grad" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#6B9BFF" />
          <stop offset="52%" stopColor="#8E8BFF" />
          <stop offset="100%" stopColor="#5CD8EC" />
        </linearGradient>
      </defs>
      <path
        d="M12 3.2L4.2 19.6C3.9 20.2 4.5 20.8 5.1 20.5L11.2 17.5C11.7 17.25 12.3 17.25 12.8 17.5L18.9 20.5C19.5 20.8 20.1 20.2 19.8 19.6L12 3.2Z"
        stroke="url(#ag-brand-grad)"
        strokeWidth="2.1"
        strokeLinejoin="round"
        fill="url(#ag-brand-grad)"
        fillOpacity="0.16"
      />
      <circle cx="12" cy="11.5" r="2" fill="url(#ag-brand-grad)" />
    </svg>
  );
}

export default function TopMenuBar({ onSwitchProject }) {
  const projects = useAppStore((s) => s.projects);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const currentUser = useAppStore((s) => s.currentUser);
  const logoutUser = useAppStore((s) => s.logoutUser);

  const wb = useWorkbenchStore();
  const [openMenu, setOpenMenu] = useState(null);
  const menuBarRef = useRef(null);

  const activeProject = projects.find((p) => p.id === activeProjectId) || null;
  const activeTab = wb.openTabs.find((t) => t.id === wb.activeTabId) || null;
  const isFileTab = activeTab?.type === 'file';
  const hasBuild = Boolean(wb.activeBuildId);
  const hasFiles = wb.buildFiles.length > 0;
  const running = Boolean(wb.runtimeStatus?.running);

  useEffect(() => {
    const close = (e) => {
      if (menuBarRef.current && !menuBarRef.current.contains(e.target)) {
        setOpenMenu(null);
      }
    };
    window.addEventListener('mousedown', close);
    return () => window.removeEventListener('mousedown', close);
  }, []);

  const runRuntime = async (action) => {
    if (!wb.activeBuildId) return;
    setOpenMenu(null);
    try {
      const next =
        action === 'start'
          ? await startBuildProcessRemote(wb.activeBuildId)
          : action === 'restart'
            ? await restartBuildProcessRemote(wb.activeBuildId)
            : await stopBuildProcessRemote(wb.activeBuildId);
      wb.setRuntimeStatus(next);
      if (next.running) wb.openPreview(wb.activeBuildId);
    } catch (err) {
      wb.setActiveBottomTab('output');
      wb.setPipelineState({
        pipelineEvents: [
          ...wb.pipelineEvents,
          {
            type: 'runtime_error',
            message: err?.response?.data?.detail || err.message,
          },
        ],
      });
    }
  };

  const menus = {
    File: [
      { label: 'New Project...', shortcut: 'Ctrl+N', run: () => wb.setNewProjectModalOpen(true) },
      {
        label: 'Save Active File',
        shortcut: 'Ctrl+S',
        disabled: !isFileTab,
        run: () => wb.saveFile(activeTab.buildId, activeTab.filePath),
      },
      { label: 'Save All Files', run: () => wb.saveAllFiles() },
      { type: 'sep' },
      {
        label: 'Export Engineering Brief (PDF)',
        disabled: !activeProject,
        run: () => window.open(getPdfExportUrl(activeProject.id), '_blank'),
      },
      {
        label: 'Export Verification Report (MD)',
        disabled: !activeProject,
        run: () =>
          window.open(
            getVerificationReportExportUrl(activeProject.id, 'markdown', wb.activeBuildId),
            '_blank'
          ),
      },
      {
        label: 'Download Workspace ZIP',
        disabled: !hasBuild || !hasFiles,
        run: () => window.open(getAgentProjectZipUrl(wb.activeBuildId), '_blank'),
      },
    ],
    Edit: [
      { label: 'Undo', shortcut: 'Ctrl+Z', run: () => document.execCommand('undo') },
      { label: 'Redo', shortcut: 'Ctrl+Y', run: () => document.execCommand('redo') },
      { type: 'sep' },
      { label: 'Cut', shortcut: 'Ctrl+X', run: () => document.execCommand('cut') },
      { label: 'Copy', shortcut: 'Ctrl+C', run: () => document.execCommand('copy') },
      { label: 'Paste', shortcut: 'Ctrl+V', run: () => document.execCommand('paste') },
      { type: 'sep' },
      {
        label: 'Find in Workspace',
        shortcut: 'Ctrl+Shift+F',
        run: () => wb.openSidebar('search'),
      },
      {
        label: 'Review Changes',
        run: () => wb.openSidebar('changes'),
      },
    ],
    View: [
      {
        label: 'Command Palette...',
        shortcut: 'Ctrl+K',
        run: () => wb.setCommandPaletteOpen(true),
      },
      { type: 'sep' },
      { label: 'Toggle Primary Side Bar', run: () => wb.toggleExplorer() },
      { label: 'Toggle Bottom Panel', shortcut: 'Ctrl+`', run: () => wb.toggleTerminal() },
      { label: 'Toggle Agent Panel', run: () => wb.toggleAgentPanel() },
      { label: 'Toggle Split Preview', run: () => wb.toggleSplitPreview() },
      { type: 'sep' },
      {
        label: 'Engineering Verification Report',
        disabled: !activeProject,
        run: () => wb.openVerificationReport(activeProject.id, activeProject.title),
      },
      {
        label: wb.uiMode === 'product' ? 'Switch to Developer Mode' : 'Switch to Product Mode',
        run: () => wb.toggleUiMode(),
      },
    ],
    Run: [
      {
        label: 'Start Preview Server',
        disabled: !hasBuild || running,
        run: () => runRuntime('start'),
      },
      {
        label: 'Restart Preview Server',
        disabled: !hasBuild || !running,
        run: () => runRuntime('restart'),
      },
      {
        label: 'Stop Preview Server',
        disabled: !hasBuild || !running,
        run: () => runRuntime('stop'),
      },
      { type: 'sep' },
      {
        label: 'Open Browser Preview',
        disabled: !hasBuild,
        run: () => wb.openPreview(wb.activeBuildId),
      },
      {
        label: 'New Browser Preview Tab',
        disabled: !hasBuild,
        run: () => wb.openPreview(wb.activeBuildId, { createNew: true }),
      },
    ],
    Terminal: [
      {
        label: 'New Terminal Session',
        disabled: !hasBuild,
        run: () => {
          wb.setActiveBottomTab('terminal');
          wb.bumpTerminalSession();
        },
      },
      { label: 'Show Terminal', shortcut: 'Ctrl+`', run: () => wb.setActiveBottomTab('terminal') },
      { label: 'Show Output Logs', run: () => wb.setActiveBottomTab('output') },
      { label: 'Show Problems', run: () => wb.setActiveBottomTab('problems') },
      { type: 'sep' },
      {
        label: 'Manage Terminal Sessions...',
        run: () => wb.setManageTerminalsOpen(true),
      },
    ],
  };

  const userInitial = (currentUser?.name || currentUser?.email || 'U')
    .trim()
    .charAt(0)
    .toUpperCase();

  return (
    <header
      ref={menuBarRef}
      className="relative z-30 flex h-[42px] shrink-0 select-none items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-titlebar)] px-2.5 text-[13.5px] text-[var(--bm-text)]"
    >
      {/* Left: Antigravity-style Brand Icon + Native IDE Menus */}
      <div className="flex items-center gap-0.5">
        <div
          className="mr-2 flex items-center gap-2 px-1.5 font-semibold tracking-tight text-[var(--bm-text-bright)]"
          title="BriefMind AI — Antigravity IDE Workbench"
        >
          <AntigravityBrandIcon />
        </div>

        {Object.entries(menus).map(([label, items]) => (
          <div key={label} className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu((cur) => (cur === label ? null : label))}
              onMouseEnter={() => {
                if (openMenu && openMenu !== label) setOpenMenu(label);
              }}
              className={`rounded-[6px] px-2.5 py-1.5 text-[13.5px] leading-none transition-colors ${
                openMenu === label
                  ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
                  : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
              }`}
            >
              {label}
            </button>

            {openMenu === label && (
              <div className="absolute left-0 top-full mt-1 min-w-[265px] rounded-[10px] border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] p-1.5 shadow-2xl">
                {items.map((item, idx) =>
                  item.type === 'sep' ? (
                    <div key={idx} className="my-1.5 h-px bg-[var(--bm-border)]" />
                  ) : (
                    <button
                      key={item.label}
                      type="button"
                      disabled={item.disabled}
                      onClick={() => {
                        setOpenMenu(null);
                        item.run?.();
                      }}
                      className="flex w-full items-center justify-between rounded-[6px] px-3 py-1.5 text-left text-[13.5px] text-[var(--bm-text-bright)] hover:bg-[var(--bm-accent)] hover:text-white disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-[var(--bm-text-bright)]"
                    >
                      <span>{item.label}</span>
                      {item.shortcut && (
                        <span className="ml-5 font-mono text-[11.5px] opacity-70">
                          {item.shortcut}
                        </span>
                      )}
                    </button>
                  )
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Center: Antigravity Centered Command / Search Pill */}
      <div className="hidden flex-1 items-center justify-center px-4 md:flex">
        <button
          type="button"
          onClick={() => wb.setCommandPaletteOpen(true)}
          className="flex h-[30px] w-full max-w-[460px] items-center justify-center gap-2.5 rounded-[8px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] px-3.5 text-[13px] text-[var(--bm-text-secondary)] transition-colors hover:border-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
        >
          <Search className="h-4 w-4 shrink-0 text-[var(--bm-text-muted)]" />
          <span className="truncate">
            {activeProject ? `${activeProject.title} — BriefMind` : 'Search commands & files...'}
          </span>
          <span className="ml-auto rounded-[4px] border border-[var(--bm-border)] bg-[var(--bm-panel)] px-1.5 py-0.5 font-mono text-[11px] leading-none text-[var(--bm-text-muted)]">
            Ctrl+K
          </span>
        </button>
      </div>

      {/* Right: Workspace Switcher + 3 Layout Toggles + Theme/Settings/Account */}
      <div className="flex items-center gap-1.5">
        {projects.length > 0 && (
          <div className="relative flex items-center">
            <select
              value={activeProjectId || ''}
              onChange={(e) => onSwitchProject(e.target.value)}
              title="Switch active project"
              className="h-[30px] max-w-[190px] appearance-none truncate rounded-[7px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] pl-2.5 pr-7 text-[13px] font-medium text-[var(--bm-text-bright)] outline-none transition-colors hover:border-[var(--bm-text-muted)]"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-2 h-3.5 w-3.5 text-[var(--bm-text-muted)]" />
          </div>
        )}

        <button
          type="button"
          onClick={() => wb.toggleUiMode()}
          title={
            wb.uiMode === 'product'
              ? 'Switch to Antigravity Developer Mode (files, Monaco editor, terminal)'
              : 'Switch to Guided Product Mode (Describe → Clarify → Approve → Generate → Verify → Preview)'
          }
          className={`flex h-[30px] items-center gap-1.5 rounded-[7px] border px-2.5 text-[12px] font-medium transition-colors ${
            wb.uiMode === 'product'
              ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
              : 'border-[var(--bm-border-strong)] bg-[var(--bm-composer)] text-[var(--bm-text-secondary)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          {wb.uiMode === 'product' ? (
            <>
              <Code2 className="h-3.5 w-3.5" />
              <span className="hidden lg:inline">Dev Mode</span>
            </>
          ) : (
            <>
              <Sparkles className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
              <span className="hidden lg:inline">Product Mode</span>
            </>
          )}
        </button>

        <div className="mx-0.5 h-4 w-px bg-[var(--bm-border)]" />

        {/* Exact 3 Antigravity Layout Toggles */}
        <button
          type="button"
          onClick={() => wb.toggleExplorer()}
          title="Toggle Primary Side Bar"
          className={`flex h-[30px] w-[30px] items-center justify-center rounded-[6px] transition-colors ${
            wb.explorerVisible
              ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <PanelLeft className="h-[17px] w-[17px]" strokeWidth={1.7} />
        </button>
        <button
          type="button"
          onClick={() => wb.toggleTerminal()}
          title="Toggle Bottom Panel (Ctrl+`)"
          className={`flex h-[30px] w-[30px] items-center justify-center rounded-[6px] transition-colors ${
            wb.terminalVisible
              ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <PanelBottom className="h-[17px] w-[17px]" strokeWidth={1.7} />
        </button>
        <button
          type="button"
          onClick={() => wb.toggleAgentPanel()}
          title="Toggle Agent Side Panel"
          className={`flex h-[30px] w-[30px] items-center justify-center rounded-[6px] transition-colors ${
            wb.agentPanelVisible
              ? 'bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
              : 'text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <PanelRight className="h-[17px] w-[17px]" strokeWidth={1.7} />
        </button>

        <div className="mx-0.5 h-4 w-px bg-[var(--bm-border)]" />

        <button
          type="button"
          onClick={() => wb.toggleTheme()}
          title={`Switch to ${wb.theme === 'dark' ? 'Light' : 'Dark'} Theme`}
          className="flex h-[30px] w-[30px] items-center justify-center rounded-[6px] text-[var(--bm-text-secondary)] transition-colors hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
        >
          {wb.theme === 'dark' ? (
            <Sun className="h-4 w-4" />
          ) : (
            <Moon className="h-4 w-4" />
          )}
        </button>

        <button
          type="button"
          onClick={() => wb.openSettings()}
          title="IDE Settings"
          className="flex h-[30px] w-[30px] items-center justify-center rounded-[6px] text-[var(--bm-text-secondary)] transition-colors hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
        >
          <Settings className="h-4 w-4" />
        </button>

        {currentUser && currentUser.id?.startsWith('usr-guest-') ? (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => wb.setAuthModalOpen(true)}
              title="Guest session active — click to sign in or create a permanent account"
              className="flex h-[30px] items-center gap-1.5 rounded-[7px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] px-2.5 text-[12.5px] font-medium text-[var(--bm-text-bright)] transition-colors hover:bg-[var(--bm-hover)]"
            >
              <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10.5px] font-semibold uppercase tracking-wide text-amber-300">
                Guest
              </span>
              <span className="hidden sm:inline">Sign In</span>
            </button>
            <button
              type="button"
              onClick={async () => {
                await logoutUser();
                useWorkbenchStore.getState().resetUserWorkspace();
              }}
              title="End guest session"
              className="flex h-[30px] w-[30px] items-center justify-center rounded-[7px] border border-[var(--bm-border)] bg-[var(--bm-composer)] text-[var(--bm-text-muted)] transition-colors hover:border-[var(--bm-border-strong)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : currentUser ? (
          <button
            type="button"
            onClick={async () => {
              await logoutUser();
              useWorkbenchStore.getState().resetUserWorkspace();
            }}
            title={`Signed in as ${currentUser.email} (click to sign out)`}
            className="flex h-[30px] items-center gap-1.5 rounded-[7px] border border-[var(--bm-border)] bg-[var(--bm-composer)] px-2 text-[12.5px] font-medium text-[var(--bm-text-bright)] transition-colors hover:border-[var(--bm-border-strong)] hover:bg-[var(--bm-hover)]"
          >
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[var(--bm-accent)] text-[11px] font-bold text-white">
              {userInitial}
            </span>
            <LogOut className="h-3.5 w-3.5 text-[var(--bm-text-muted)]" />
          </button>
        ) : (
          <button
            type="button"
            onClick={() => wb.setAuthModalOpen(true)}
            title="Sign in"
            className="flex h-[30px] items-center gap-1.5 rounded-[7px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] px-2.5 text-[12.5px] font-medium text-[var(--bm-text-bright)] transition-colors hover:bg-[var(--bm-hover)]"
          >
            <LogIn className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Sign In</span>
          </button>
        )}
      </div>
    </header>
  );
}
