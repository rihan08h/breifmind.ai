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
        label: 'Preferences: Open Settings',
        hint: 'Theme, Backend, Developer',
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
        hint: 'Panel',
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
        hint: 'Open in Monaco',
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
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 pt-16"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl overflow-hidden rounded-md border border-[var(--bm-border)] bg-[var(--bm-sidebar)] shadow-2xl"
      >
        <div className="flex items-center gap-2 border-b border-[var(--bm-border)] px-3 py-2">
          <Command className="h-3.5 w-3.5 text-[var(--bm-text-muted)]" />
          <input
            autoFocus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Run a workbench command, open a file, or switch projects..."
            className="flex-1 bg-transparent text-xs text-[var(--bm-text)] placeholder-[var(--bm-text-muted)] focus:outline-none"
          />
        </div>
        <div className="max-h-80 overflow-y-auto p-1">
          {commands.map((cmd) => (
            <button
              key={cmd.id}
              type="button"
              disabled={cmd.disabled}
              onClick={() => {
                wb.setCommandPaletteOpen(false);
                setQuery('');
                cmd.run();
              }}
              className="flex w-full items-center justify-between rounded px-2.5 py-1.5 text-left text-xs text-[var(--bm-text)] hover:bg-[var(--bm-hover)] disabled:opacity-40"
            >
              <span className="truncate">{cmd.label}</span>
              <span className="ml-3 shrink-0 font-mono text-[10px] text-[var(--bm-text-muted)]">
                {cmd.hint}
              </span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
