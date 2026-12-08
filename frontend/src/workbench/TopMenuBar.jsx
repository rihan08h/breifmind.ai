import { useEffect, useRef, useState } from 'react';
import {
  Bot,
  ChevronDown,
  LogIn,
  LogOut,
  Moon,
  PanelBottom,
  PanelLeft,
  PanelRight,
  Search,
  Settings,
  Sun,
} from 'lucide-react';
import {
  getAgentProjectZipUrl,
  getPdfExportUrl,
  restartBuildProcessRemote,
  startBuildProcessRemote,
  stopBuildProcessRemote,
} from '../services/api';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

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
        label: 'Download Workspace ZIP',
        disabled: !hasBuild || !hasFiles,
        run: () => window.open(getAgentProjectZipUrl(wb.activeBuildId), '_blank'),
      },
    ],
    Edit: [
      {
        label: 'Undo',
        shortcut: 'Ctrl+Z',
        run: () => document.execCommand('undo'),
      },
      {
        label: 'Redo',
        shortcut: 'Ctrl+Y',
        run: () => document.execCommand('redo'),
      },
      { type: 'sep' },
      {
        label: 'Cut',
        shortcut: 'Ctrl+X',
        run: () => document.execCommand('cut'),
      },
      {
        label: 'Copy',
        shortcut: 'Ctrl+C',
        run: () => document.execCommand('copy'),
      },
      {
        label: 'Paste',
        shortcut: 'Ctrl+V',
        run: () => document.execCommand('paste'),
      },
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
      { label: 'Toggle Left Sidebar', run: () => wb.toggleExplorer() },
      { label: 'Toggle Bottom Terminal', shortcut: 'Ctrl+`', run: () => wb.toggleTerminal() },
      { label: 'Toggle Right Chat Panel', run: () => wb.toggleAgentPanel() },
      { label: 'Toggle Split Preview', run: () => wb.toggleSplitPreview() },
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
    ],
  };

  return (
    <header
      ref={menuBarRef}
      className="relative z-30 flex h-[35px] shrink-0 select-none items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-titlebar)] px-2 text-[12px] text-[var(--bm-text)]"
    >
      {/* Left: Brand Mark + Native IDE Menus */}
      <div className="flex items-center gap-0.5">
        <div
          className="mr-1.5 flex items-center gap-1.5 px-1.5 font-semibold tracking-tight text-[var(--bm-text-bright)]"
          title="BriefMind AI Workbench"
        >
          <span className="flex h-[18px] w-[18px] items-center justify-center rounded-[4px] bg-[var(--bm-accent)] text-[10px] font-bold text-white">
            B
          </span>
        </div>

        {Object.entries(menus).map(([label, items]) => (
          <div key={label} className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu((cur) => (cur === label ? null : label))}
              onMouseEnter={() => {
                if (openMenu && openMenu !== label) setOpenMenu(label);
              }}
              className={`rounded-[4px] px-2 py-1 text-[12px] leading-none transition-colors ${
                openMenu === label
                  ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
                  : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
              }`}
            >
              {label}
            </button>

            {openMenu === label && (
              <div className="absolute left-0 top-full mt-0.5 min-w-[230px] rounded-[6px] border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] py-1 shadow-2xl">
                {items.map((item, idx) =>
                  item.type === 'sep' ? (
                    <div key={idx} className="my-1 h-px bg-[var(--bm-border)]" />
                  ) : (
                    <button
                      key={item.label}
                      type="button"
                      disabled={item.disabled}
                      onClick={() => {
                        setOpenMenu(null);
                        item.run?.();
                      }}
                      className="flex w-full items-center justify-between px-3 py-1.5 text-left text-[12px] text-[var(--bm-text-bright)] hover:bg-[var(--bm-accent)] hover:text-white disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-[var(--bm-text-bright)]"
                    >
                      <span>{item.label}</span>
                      {item.shortcut && (
                        <span className="ml-4 font-mono text-[10.5px] opacity-65">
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
          className="flex h-[24px] w-full max-w-[420px] items-center justify-center gap-2 rounded-[6px] border border-[var(--bm-border-strong)] bg-[var(--bm-composer)] px-3 text-[11.5px] text-[var(--bm-text-secondary)] hover:border-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]"
        >
          <Search className="h-3.5 w-3.5 shrink-0 text-[var(--bm-text-muted)]" />
          <span className="truncate">
            {activeProject ? `${activeProject.title} — BriefMind` : 'Search BriefMind...'}
          </span>
          <span className="ml-auto font-mono text-[10px] text-[var(--bm-text-muted)]">
            Ctrl+K
          </span>
        </button>
      </div>

      {/* Right: Project Selector + Exact 3 Layout Toggles + Theme/Account */}
      <div className="flex items-center gap-1">
        {projects.length > 0 && (
          <div className="relative flex items-center">
            <select
              value={activeProjectId || ''}
              onChange={(e) => onSwitchProject(e.target.value)}
              title="Switch active project"
              className="h-[24px] max-w-[165px] appearance-none truncate rounded-[4px] border border-[var(--bm-border)] bg-[var(--bm-composer)] pl-2 pr-6 text-[11.5px] text-[var(--bm-text-bright)] outline-none hover:border-[var(--bm-border-strong)]"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-1.5 h-3 w-3 text-[var(--bm-text-muted)]" />
          </div>
        )}

        <div className="mx-1 h-3.5 w-px bg-[var(--bm-border)]" />

        {/* Exact 3 Antigravity / VS Code Layout Toggle Buttons */}
        <button
          type="button"
          onClick={() => wb.toggleExplorer()}
          title="Toggle Primary Side Bar"
          className={`flex h-[24px] w-[24px] items-center justify-center rounded-[4px] ${
            wb.explorerVisible
              ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <PanelLeft className="h-[15px] w-[15px]" strokeWidth={1.7} />
        </button>
        <button
          type="button"
          onClick={() => wb.toggleTerminal()}
          title="Toggle Bottom Panel (Ctrl+`)"
          className={`flex h-[24px] w-[24px] items-center justify-center rounded-[4px] ${
            wb.terminalVisible
              ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <PanelBottom className="h-[15px] w-[15px]" strokeWidth={1.7} />
        </button>
        <button
          type="button"
          onClick={() => wb.toggleAgentPanel()}
          title="Toggle Agent Side Panel"
          className={`flex h-[24px] w-[24px] items-center justify-center rounded-[4px] ${
            wb.agentPanelVisible
              ? 'bg-[var(--bm-hover)] text-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
          }`}
        >
          <PanelRight className="h-[15px] w-[15px]" strokeWidth={1.7} />
        </button>

        <div className="mx-1 h-3.5 w-px bg-[var(--bm-border)]" />

        <button
          type="button"
          onClick={() => wb.toggleTheme()}
          title={`Switch to ${wb.theme === 'dark' ? 'Light' : 'Dark'} Theme`}
          className="flex h-[24px] w-[24px] items-center justify-center rounded-[4px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
        >
          {wb.theme === 'dark' ? (
            <Sun className="h-3.5 w-3.5" />
          ) : (
            <Moon className="h-3.5 w-3.5" />
          )}
        </button>

        <button
          type="button"
          onClick={() => wb.openSettings()}
          title="Settings"
          className="flex h-[24px] w-[24px] items-center justify-center rounded-[4px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
        >
          <Settings className="h-3.5 w-3.5" />
        </button>

        {currentUser ? (
          <button
            type="button"
            onClick={logoutUser}
            title={`Signed in as ${currentUser.email} (click to sign out)`}
            className="flex h-[24px] items-center gap-1 rounded-[4px] px-1.5 text-[11px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <LogOut className="h-3.5 w-3.5" />
          </button>
        ) : (
          <button
            type="button"
            onClick={() => wb.setAuthModalOpen(true)}
            title="Sign in"
            className="flex h-[24px] items-center gap-1 rounded-[4px] px-1.5 text-[11px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <LogIn className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </header>
  );
}
