import Editor from '@monaco-editor/react';
import { Folder, FolderPlus, Globe, Play, Terminal } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import { startBuildProcessRemote } from '../services/api';
import PreviewView from '../features/PreviewView';
import VerificationReportView from '../features/VerificationReportView';

function guessLanguage(path = '') {
  const base = path.split('/').pop()?.toLowerCase() || '';
  if (base === 'dockerfile') return 'dockerfile';
  const ext = base.includes('.') ? base.split('.').pop() : '';
  const map = {
    js: 'javascript',
    jsx: 'javascript',
    mjs: 'javascript',
    cjs: 'javascript',
    ts: 'typescript',
    tsx: 'typescript',
    py: 'python',
    json: 'json',
    css: 'css',
    scss: 'scss',
    less: 'less',
    html: 'html',
    htm: 'html',
    xml: 'xml',
    svg: 'xml',
    md: 'markdown',
    yml: 'yaml',
    yaml: 'yaml',
    sh: 'shell',
    bash: 'shell',
    sql: 'sql',
    java: 'java',
    c: 'c',
    cpp: 'cpp',
    h: 'cpp',
    go: 'go',
    rs: 'rust',
    php: 'php',
    rb: 'ruby',
  };
  return map[ext] || 'plaintext';
}

function handleMonacoWillMount(monaco) {
  monaco.editor.defineTheme('antigravity-dark', {
    base: 'vs-dark',
    inherit: true,
    rules: [
      { token: 'comment', foreground: '6f788b', fontStyle: 'italic' },
      { token: 'keyword', foreground: '8da8ff' },
      { token: 'string', foreground: '7ee2b8' },
      { token: 'number', foreground: 'f5b971' },
      { token: 'type', foreground: '67d5ec' },
    ],
    colors: {
      'editor.background': '#1a1b20',
      'editor.foreground': '#d6dae4',
      'editor.lineHighlightBackground': '#22252e',
      'editor.selectionBackground': '#5b93ff36',
      'editorLineNumber.foreground': '#52596a',
      'editorLineNumber.activeForeground': '#b8c0d4',
      'editorCursor.foreground': '#6b9bff',
      'editorIndentGuide.background1': '#262933',
      'editorIndentGuide.activeBackground1': '#3b4254',
      'editorGutter.background': '#1a1b20',
    },
  });
}

function WelcomeView({ onCreateProject, onSwitchProject }) {
  const projects = useAppStore((s) => s.projects);
  const wb = useWorkbenchStore();

  return (
    <div className="flex h-full flex-col items-center justify-center overflow-y-auto bg-[var(--bm-editor)] px-8 py-10 text-[var(--bm-text)]">
      <div className="w-full max-w-[620px] space-y-8">
        {/* Antigravity Welcome Hero */}
        <div className="space-y-2.5">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-[var(--bm-border-strong)] bg-[var(--bm-elevated)] shadow-sm">
              <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" aria-hidden="true">
                <defs>
                  <linearGradient id="ag-welcome-grad" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#6B9BFF" />
                    <stop offset="52%" stopColor="#8E8BFF" />
                    <stop offset="100%" stopColor="#5CD8EC" />
                  </linearGradient>
                </defs>
                <path
                  d="M12 3.2L4.2 19.6C3.9 20.2 4.5 20.8 5.1 20.5L11.2 17.5C11.7 17.25 12.3 17.25 12.8 17.5L18.9 20.5C19.5 20.8 20.1 20.2 19.8 19.6L12 3.2Z"
                  stroke="url(#ag-welcome-grad)"
                  strokeWidth="2.1"
                  strokeLinejoin="round"
                  fill="url(#ag-welcome-grad)"
                  fillOpacity="0.18"
                />
                <circle cx="12" cy="11.5" r="2" fill="url(#ag-welcome-grad)" />
              </svg>
            </div>
            <div>
              <h1 className="text-[26px] font-semibold tracking-tight text-[var(--bm-text-bright)]">
                BriefMind IDE
              </h1>
              <p className="text-[14px] text-[var(--bm-text-secondary)]">
                Agent-first workspace to plan, build, inspect, and preview software.
              </p>
            </div>
          </div>
        </div>

        {/* Quick Action Cards */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <button
            type="button"
            onClick={onCreateProject}
            className="group flex flex-col gap-2 rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 text-left transition-all hover:border-[var(--bm-accent)] hover:bg-[var(--bm-hover)]"
          >
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]">
              <FolderPlus className="h-[19px] w-[19px]" />
            </div>
            <div>
              <div className="text-[14.5px] font-semibold text-[var(--bm-text-bright)]">
                New Project
              </div>
              <div className="mt-0.5 text-[12.5px] text-[var(--bm-text-secondary)]">
                Create an empty workspace
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() => wb.openPreview(wb.activeBuildId)}
            className="group flex flex-col gap-2 rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 text-left transition-all hover:border-[var(--bm-accent)] hover:bg-[var(--bm-hover)]"
          >
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]">
              <Globe className="h-[19px] w-[19px]" />
            </div>
            <div>
              <div className="text-[14.5px] font-semibold text-[var(--bm-text-bright)]">
                Live Preview
              </div>
              <div className="mt-0.5 text-[12.5px] text-[var(--bm-text-secondary)]">
                Inspect running app
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() => wb.setActiveBottomTab('terminal')}
            className="group flex flex-col gap-2 rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)] p-4 text-left transition-all hover:border-[var(--bm-accent)] hover:bg-[var(--bm-hover)]"
          >
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]">
              <Terminal className="h-[19px] w-[19px]" />
            </div>
            <div>
              <div className="text-[14.5px] font-semibold text-[var(--bm-text-bright)]">
                Terminal
              </div>
              <div className="mt-0.5 text-[12.5px] text-[var(--bm-text-secondary)]">
                Open workspace shell
              </div>
            </div>
          </button>
        </div>

        {/* Recent Workspaces */}
        {projects.length > 0 && (
          <div className="space-y-2.5">
            <div className="text-[12px] font-semibold uppercase tracking-[0.09em] text-[var(--bm-text-muted)]">
              Recent Workspaces
            </div>
            <div className="divide-y divide-[var(--bm-border)] overflow-hidden rounded-xl border border-[var(--bm-border)] bg-[var(--bm-panel)]">
              {projects.slice(0, 6).map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => onSwitchProject(p.id)}
                  className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left text-[14px] text-[var(--bm-text-bright)] transition-colors hover:bg-[var(--bm-hover)]"
                >
                  <span className="flex min-w-0 items-center gap-2.5">
                    <Folder className="h-4 w-4 shrink-0 text-[var(--bm-accent)]" />
                    <span className="truncate font-medium">{p.title}</span>
                  </span>
                  {p.domain && (
                    <span className="shrink-0 rounded-md border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2 py-0.5 text-[12px] text-[var(--bm-text-secondary)]">
                      {p.domain}
                    </span>
                  )}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Keyboard Shortcuts Footer */}
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-[var(--bm-border)] pt-4 text-[12.5px] text-[var(--bm-text-muted)]">
          <span className="flex items-center gap-1.5">
            <kbd className="rounded border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-1.5 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
              Ctrl+K
            </kbd>
            Command Palette
          </span>
          <span className="flex items-center gap-1.5">
            <kbd className="rounded border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-1.5 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
              Ctrl+S
            </kbd>
            Save File
          </span>
          <span className="flex items-center gap-1.5">
            <kbd className="rounded border border-[var(--bm-border-strong)] bg-[var(--bm-panel)] px-1.5 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-secondary)]">
              Ctrl+`
            </kbd>
            Toggle Terminal
          </span>
        </div>
      </div>
    </div>
  );
}

function DiffView({ tab }) {
  const lines = (tab.diffText || '').split('\n');
  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)]">
      <div className="flex h-[34px] items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-4 font-mono text-[13px]">
        <span className="font-medium text-[var(--bm-text-bright)]">{tab.filePath}</span>
        <span className="rounded bg-[var(--bm-hover)] px-2 py-0.5 text-[11.5px] font-semibold uppercase text-[var(--bm-text-secondary)]">
          {tab.changeStatus}
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-4 font-mono text-[13px] leading-6">
        {lines.map((line, i) => {
          const cls = line.startsWith('+')
            ? 'bg-emerald-500/12 text-emerald-300'
            : line.startsWith('-')
              ? 'bg-rose-500/12 text-rose-300'
              : line.startsWith('@@')
                ? 'text-[var(--bm-accent)] font-semibold'
                : 'text-[var(--bm-text-secondary)]';
          return (
            <div key={i} className={`whitespace-pre px-2.5 ${cls}`}>
              {line || ' '}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function EditorArea({ onCreateProject, onSwitchProject }) {
  const wb = useWorkbenchStore();
  const activeTab = wb.openTabs.find((t) => t.id === wb.activeTabId) || wb.openTabs[0];
  const fontSize = wb.editorFontSize || 14;

  const renderPrimaryTab = () => {
    if (!activeTab || activeTab.type === 'welcome') {
      return (
        <WelcomeView
          onCreateProject={onCreateProject}
          onSwitchProject={onSwitchProject}
        />
      );
    }

    if (activeTab.type === 'file') {
      const key = `${activeTab.buildId}::${activeTab.filePath}`;
      const buf = wb.unsavedBuffers[key];
      const value = buf ? buf.draft : '';
      const lang = guessLanguage(activeTab.filePath);
      const canRun = ['python', 'javascript', 'shell', 'html'].includes(lang);

      const handleRunFile = async () => {
        await wb.saveFile(activeTab.buildId, activeTab.filePath);
        if (lang === 'html') {
          try {
            const st = await startBuildProcessRemote(activeTab.buildId);
            wb.setRuntimeStatus(st);
          } catch {
            // PreviewView will display honest status
          }
          wb.openPreview(activeTab.buildId);
        } else if (lang === 'python') {
          wb.runTerminalCommand(`python3 "${activeTab.filePath}"`);
        } else if (lang === 'javascript') {
          wb.runTerminalCommand(`node "${activeTab.filePath}"`);
        } else if (lang === 'shell') {
          wb.runTerminalCommand(`sh "${activeTab.filePath}"`);
        }
      };

      return (
        <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)]">
          {/* Breadcrumb Bar */}
          <div className="flex h-[32px] shrink-0 items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-editor)] px-4 text-[13px] text-[var(--bm-text-secondary)]">
            <div className="flex min-w-0 items-center gap-1.5 truncate">
              {activeTab.filePath.split('/').map((seg, idx, arr) => (
                <span key={idx} className="flex items-center gap-1.5">
                  {idx > 0 && <span className="text-[var(--bm-text-muted)]">›</span>}
                  <span
                    className={
                      idx === arr.length - 1
                        ? 'font-medium text-[var(--bm-text-bright)]'
                        : 'text-[var(--bm-text-secondary)]'
                    }
                  >
                    {seg}
                  </span>
                </span>
              ))}
            </div>
            <div className="flex shrink-0 items-center gap-2.5">
              {canRun && (
                <button
                  type="button"
                  onClick={handleRunFile}
                  title={lang === 'html' ? 'Preview HTML' : `Run ${activeTab.filePath}`}
                  className="inline-flex items-center gap-1.5 rounded-[6px] bg-emerald-600/90 px-2.5 py-1 text-[12px] font-medium text-white hover:bg-emerald-500"
                >
                  <Play className="h-3 w-3" />
                  {lang === 'html' ? 'Preview' : 'Run'}
                </button>
              )}
              <span className="rounded bg-[var(--bm-panel)] px-2 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-muted)]">
                {lang}
              </span>
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <Editor
              key={`${activeTab.buildId}::${activeTab.filePath}`}
              height="100%"
              beforeMount={handleMonacoWillMount}
              theme={wb.theme === 'dark' ? 'antigravity-dark' : 'light'}
              language={lang}
              path={activeTab.filePath}
              value={value}
              onChange={(val) =>
                wb.updateFileDraft(activeTab.buildId, activeTab.filePath, val ?? '')
              }
              options={{
                fontSize,
                lineHeight: Math.round(fontSize * 1.62),
                fontFamily: "'JetBrains Mono', 'Cascadia Code', Consolas, monospace",
                fontLigatures: true,
                padding: { top: 14, bottom: 14 },
                smoothScrolling: true,
                renderLineHighlight: 'all',
                tabSize: lang === 'python' ? 4 : 2,
                insertSpaces: true,
                minimap: { enabled: false },
                scrollBeyondLastLine: false,
                wordWrap: 'on',
                automaticLayout: true,
                autoClosingBrackets: 'always',
                autoClosingQuotes: 'always',
                bracketPairColorization: { enabled: true },
                formatOnPaste: true,
                quickSuggestions: true,
                suggestOnTriggerCharacters: true,
              }}
            />
          </div>
        </div>
      );
    }

    if (activeTab.type === 'diff') return <DiffView tab={activeTab} />;
    if (activeTab.type === 'verification') {
      return <VerificationReportView key={activeTab.id} projectId={activeTab.projectId} />;
    }
    if (activeTab.type === 'preview') {
      return (
        <PreviewView
          key={activeTab.id}
          buildId={activeTab.buildId}
          tabId={activeTab.id}
          initialUrl={activeTab.initialUrl || ''}
        />
      );
    }
    return (
      <WelcomeView
        onCreateProject={onCreateProject}
        onSwitchProject={onSwitchProject}
      />
    );
  };

  return (
    <div className="flex min-h-0 flex-1 overflow-hidden">
      <div className="min-h-0 min-w-0 flex-1 overflow-hidden">{renderPrimaryTab()}</div>
      {wb.splitPreviewOpen && activeTab?.type !== 'preview' && (
        <div className="w-[45%] shrink-0 overflow-hidden border-l border-[var(--bm-border)]">
          <PreviewView buildId={wb.activeBuildId} />
        </div>
      )}
    </div>
  );
}
