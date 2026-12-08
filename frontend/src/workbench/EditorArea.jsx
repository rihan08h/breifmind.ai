import Editor from '@monaco-editor/react';
import { FolderPlus, Globe, Play, Terminal } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import { startBuildProcessRemote } from '../services/api';
import PreviewView from '../features/PreviewView';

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

function WelcomeView({ onCreateProject, onSwitchProject }) {
  const projects = useAppStore((s) => s.projects);
  const wb = useWorkbenchStore();

  return (
    <div className="flex h-full flex-col items-center justify-center overflow-y-auto bg-[var(--bm-editor)] p-6 text-[var(--bm-text)]">
      <div className="w-full max-w-lg space-y-6">
        <div className="space-y-1">
          <h1 className="text-lg font-semibold tracking-tight text-[var(--bm-text-bright)]">
            BriefMind
          </h1>
          <p className="text-[12.5px] text-[var(--bm-text-secondary)]">
            Describe an application in the chat on the right to design, build, and preview it
            automatically.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-2 text-[12px] sm:grid-cols-3">
          <button
            type="button"
            onClick={onCreateProject}
            className="flex items-center gap-2 rounded border border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-2.5 text-left hover:border-[var(--bm-accent)] hover:bg-[var(--bm-hover)]"
          >
            <FolderPlus className="h-4 w-4 shrink-0 text-[var(--bm-accent)]" />
            <span className="font-medium text-[var(--bm-text-bright)]">New Project</span>
          </button>

          <button
            type="button"
            onClick={() => wb.openPreview(wb.activeBuildId)}
            className="flex items-center gap-2 rounded border border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-2.5 text-left hover:border-[var(--bm-accent)] hover:bg-[var(--bm-hover)]"
          >
            <Globe className="h-4 w-4 shrink-0 text-[var(--bm-accent)]" />
            <span className="font-medium text-[var(--bm-text-bright)]">Live Preview</span>
          </button>

          <button
            type="button"
            onClick={() => wb.setActiveBottomTab('terminal')}
            className="flex items-center gap-2 rounded border border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-2.5 text-left hover:border-[var(--bm-accent)] hover:bg-[var(--bm-hover)]"
          >
            <Terminal className="h-4 w-4 shrink-0 text-[var(--bm-accent)]" />
            <span className="font-medium text-[var(--bm-text-bright)]">Terminal</span>
          </button>
        </div>

        {projects.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-[10.5px] font-semibold uppercase tracking-wider text-[var(--bm-text-muted)]">
              Recent Projects
            </div>
            <div className="divide-y divide-[var(--bm-border)] rounded border border-[var(--bm-border)] bg-[var(--bm-panel)]">
              {projects.slice(0, 6).map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => onSwitchProject(p.id)}
                  className="flex w-full items-center justify-between px-3 py-2 text-left text-[12px] text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]"
                >
                  <span className="truncate font-medium">{p.title}</span>
                  <span className="text-[11px] text-[var(--bm-text-muted)]">{p.domain}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function DiffView({ tab }) {
  const lines = (tab.diffText || '').split('\n');
  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bm-editor)]">
      <div className="flex items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-3 py-1.5 font-mono text-[11.5px]">
        <span className="text-[var(--bm-text-bright)]">{tab.filePath}</span>
        <span className="uppercase text-[var(--bm-text-muted)]">{tab.changeStatus}</span>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-3 font-mono text-[11.5px] leading-relaxed">
        {lines.map((line, i) => {
          const cls = line.startsWith('+')
            ? 'bg-emerald-500/10 text-emerald-400'
            : line.startsWith('-')
              ? 'bg-rose-500/10 text-rose-400'
              : line.startsWith('@@')
                ? 'text-[var(--bm-accent)]'
                : 'text-[var(--bm-text-secondary)]';
          return (
            <div key={i} className={`whitespace-pre px-2 ${cls}`}>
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
          <div className="flex h-[26px] shrink-0 items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-editor)] px-3 text-[11.5px] text-[var(--bm-text-secondary)]">
            <div className="flex min-w-0 items-center gap-1 truncate">
              {activeTab.filePath.split('/').map((seg, idx, arr) => (
                <span key={idx} className="flex items-center gap-1">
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
            <div className="flex shrink-0 items-center gap-2">
              {canRun && (
                <button
                  type="button"
                  onClick={handleRunFile}
                  title={lang === 'html' ? 'Preview HTML' : `Run ${activeTab.filePath}`}
                  className="inline-flex items-center gap-1 rounded bg-emerald-600/90 px-2 py-0.5 text-[10.5px] font-medium text-white hover:bg-emerald-500"
                >
                  <Play className="h-2.5 w-2.5" />
                  {lang === 'html' ? 'Preview' : 'Run'}
                </button>
              )}
              <span className="font-mono text-[10.5px] text-[var(--bm-text-muted)]">
                {lang}
              </span>
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <Editor
              key={`${activeTab.buildId}::${activeTab.filePath}`}
              height="100%"
              theme={wb.theme === 'dark' ? 'vs-dark' : 'light'}
              language={lang}
              path={activeTab.filePath}
              value={value}
              onChange={(val) =>
                wb.updateFileDraft(activeTab.buildId, activeTab.filePath, val ?? '')
              }
              options={{
                fontSize: 13,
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
    if (activeTab.type === 'preview') return <PreviewView buildId={activeTab.buildId} />;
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
