import { useMemo, useState } from 'react';
import { Command } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

export default function CommandPalette({ onSwitchProject }) {
  const projects = useAppStore((s) => s.projects);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const activeProject = projects.find((p) => p.id === activeProjectId) || null;

  const wb = useWorkbenchStore();
  const [query, setQuery] = useState('');

  const commands = useMemo(() => {
    const base = [
      {
        id: 'new-project',
        label: 'File: New Project',
        hint: 'Start from idea',
        run: () => wb.setNewProjectModalOpen(true),
      },
      {
        id: 'open-preview',
        label: 'View: Open Browser Preview',
        hint: wb.activeBuildId || 'Workspace',
        disabled: !wb.activeBuildId,
        run: () => wb.openPreview(wb.activeBuildId),
      },
      {
        id: 'open-settings',
        label: 'Preferences: Open IDE Settings',
        hint: 'Theme, Font Size, Backend',
        run: () => wb.openSettings(),
      },
      {
        id: 'toggle-explorer',
        label: 'Layout: Toggle Left Explorer',
        hint: 'Sidebar',
        run: () => wb.toggleExplorer(),
      },
      {
        id: 'toggle-agent',
        label: 'Layout: Toggle Right Agent Panel',
        hint: 'Agent',
        run: () => wb.toggleAgentPanel(),
      },
      {
        id: 'toggle-terminal',
        label: 'Layout: Toggle Bottom Terminal',
        hint: 'Ctrl+`',
        run: () => wb.toggleTerminal(),
      },
      {
        id: 'toggle-theme',
        label: `Appearance: Switch to ${wb.theme === 'dark' ? 'Light' : 'Dark'} Theme`,
        hint: 'Theme',
        run: () => wb.toggleTheme(),
      },
      ...wb.buildFiles.map((f) => ({
        id: `file:${f}`,
        label: `File: ${f}`,
        hint: 'Open in Editor',
        run: () => wb.openFile(wb.activeBuildId, f),
      })),
      ...projects.map((p) => ({
        id: `proj:${p.id}`,
        label: `Project: Switch to ${p.title}`,
        hint: `${p.stage} · ${p.clarity_score}%`,
        run: () => onSwitchProject(p.id),
      })),
    ];

    const q = query.trim().toLowerCase();
    return q
      ? base.filter(
          (c) =>
            c.label.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q)
        )
      : base;
  }, [activeProject, onSwitchProject, projects, query, wb]);

  if (!wb.commandPaletteOpen) return null;

  return (
    <div
      onClick={() => wb.setCommandPaletteOpen(false)}
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 px-4 pt-20 backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl overflow-hidden rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] shadow-2xl"
      >
        <div className="flex items-center gap-2.5 border-b border-[var(--bm-border)] px-4 py-3">
          <Command className="h-4 w-4 text-[var(--bm-accent)]" />
          <input
            autoFocus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Run a command, open a file, or switch projects..."
            className="flex-1 bg-transparent text-[14.5px] text-[var(--bm-text-bright)] placeholder-[var(--bm-text-muted)] focus:outline-none"
          />
          <kbd className="rounded border border-[var(--bm-border)] bg-[var(--bm-panel)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--bm-text-muted)]">
            ESC
          </kbd>
        </div>
        <div className="max-h-96 overflow-y-auto p-1.5">
          {commands.length === 0 ? (
            <div className="px-3 py-4 text-center text-[13.5px] text-[var(--bm-text-muted)]">
              No matching commands found.
            </div>
          ) : (
            commands.map((cmd) => (
              <button
                key={cmd.id}
                type="button"
                disabled={cmd.disabled}
                onClick={() => {
                  wb.setCommandPaletteOpen(false);
                  setQuery('');
                  cmd.run();
                }}
                className="flex w-full items-center justify-between rounded-[8px] px-3 py-2 text-left text-[13.5px] text-[var(--bm-text)] transition-colors hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)] disabled:opacity-40"
              >
                <span className="truncate">{cmd.label}</span>
                <span className="ml-4 shrink-0 rounded bg-[var(--bm-panel)] px-2 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-muted)]">
                  {cmd.hint}
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
