import {
  BarChart3,
  Bot,
  Columns2,
  FileCode2,
  FileText,
  GitCompare,
  Globe,
  Layers,
  ListChecks,
  Save,
  Settings,
  Sparkles,
  X,
} from 'lucide-react';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

const TAB_ICON = {
  welcome: Sparkles,
  file: FileCode2,
  diff: GitCompare,
  preview: Globe,
  requirements: ListChecks,
  brief: FileText,
  agents: Bot,
  artifact: Layers,
  evaluation: BarChart3,
  settings: Settings,
};

export default function EditorTabs() {
  const wb = useWorkbenchStore();
  const activeTab = wb.openTabs.find((t) => t.id === wb.activeTabId);

  const isTabDirty = (tab) => {
    if (tab.type !== 'file') return false;
    const key = `${tab.buildId}::${tab.filePath}`;
    const buf = wb.unsavedBuffers[key];
    return Boolean(buf && buf.draft !== buf.original);
  };

  const activeDirty = activeTab ? isTabDirty(activeTab) : false;

  return (
    <div className="flex h-[35px] shrink-0 items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-bg)] select-none">
      <div className="flex min-w-0 flex-1 items-center overflow-x-auto">
        {wb.openTabs.map((tab) => {
          const active = tab.id === wb.activeTabId;
          const dirty = isTabDirty(tab);
          const Icon = TAB_ICON[tab.type] || FileCode2;
          return (
            <div
              key={tab.id}
              onClick={() => wb.activateEditorTab(tab.id)}
              className={`group flex h-[35px] max-w-[200px] shrink-0 cursor-pointer items-center gap-1.5 border-r border-[var(--bm-border)] px-3 text-[12px] ${
                active
                  ? 'border-t border-t-[var(--bm-accent)] bg-[var(--bm-editor)] text-[var(--bm-text-bright)]'
                  : 'border-t border-t-transparent bg-[var(--bm-bg)] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]'
              }`}
            >
              <Icon className="h-3.5 w-3.5 shrink-0 text-[var(--bm-text-muted)]" />
              <span className="truncate">{tab.title}</span>
              {dirty && (
                <span
                  title="Unsaved changes"
                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--bm-accent)]"
                />
              )}
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  wb.closeEditorTab(tab.id);
                }}
                className="ml-1 rounded p-0.5 text-[var(--bm-text-muted)] opacity-60 hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text)] hover:opacity-100"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          );
        })}
      </div>

      {/* Right Editor Actions */}
      <div className="flex shrink-0 items-center gap-1 px-2">
        {activeTab?.type === 'file' && activeDirty && (
          <button
            type="button"
            onClick={() => wb.saveFile(activeTab.buildId, activeTab.filePath)}
            title="Save File (Ctrl+S)"
            className="inline-flex items-center gap-1 rounded bg-[var(--bm-accent)] px-2 py-1 text-[11px] font-medium text-white hover:opacity-90"
          >
            <Save className="h-3 w-3" />
            Save
          </button>
        )}
        <button
          type="button"
          onClick={() => wb.toggleSplitPreview()}
          title="Toggle Split Browser Preview"
          className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] ${
            wb.splitPreviewOpen
              ? 'bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
              : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text)]'
          }`}
        >
          <Columns2 className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Split Preview</span>
        </button>
      </div>
    </div>
  );
}
