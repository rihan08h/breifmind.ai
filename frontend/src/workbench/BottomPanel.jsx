import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Cpu,
  Download,
  Maximize2,
  Minimize2,
  Plus,
  RefreshCw,
  ScrollText,
  Terminal,
  Trash2,
  X,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import {
  deleteTerminalSessionRemote,
  getAgentProjectZipUrl,
  listTerminalSessionsRemote,
  probeMcpServersRemote,
} from '../services/api';

const BuildTerminal = lazy(() => import('../components/BuildTerminal'));

const TABS = [
  { id: 'problems', label: 'PROBLEMS', icon: AlertTriangle },
  { id: 'output', label: 'OUTPUT', icon: ScrollText },
  { id: 'terminal', label: 'TERMINAL', icon: Terminal },
  { id: 'mcp', label: 'MCP ACTIVITY', icon: Cpu },
];

export default function BottomPanel({ hidden = false }) {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const currentUserId = useAppStore((s) => s.currentUser?.id || null);
  const intelligenceByProject = useAppStore((s) => s.intelligenceByProject);
  const capabilities = useAppStore((s) => s.capabilities);
  const loadCapabilities = useAppStore((s) => s.loadCapabilities);

  const wb = useWorkbenchStore();
  const [maximized, setMaximized] = useState(false);
  const [probingMcp, setProbingMcp] = useState(false);
  const [terminals, setTerminals] = useState([]);
  const [activeTermId, setActiveTermId] = useState(null);
  const [nextTermNum, setNextTermNum] = useState(2);
  const [userClosedAllByBuild, setUserClosedAllByBuild] = useState({});
  const [hydratedBuilds, setHydratedBuilds] = useState({});
  const serverSessionMapRef = useRef({});
  const prevUserRef = useRef(currentUserId);
  const prevNonceRef = useRef(wb.terminalSessionNonce);

  // Clicking "Terminal -> New Terminal Session" in TopMenuBar adds ONE new tab
  // without remounting or disconnecting existing live tabs.
  useEffect(() => {
    if (wb.terminalSessionNonce !== prevNonceRef.current) {
      prevNonceRef.current = wb.terminalSessionNonce;
      if (wb.activeBuildId) {
        const num = nextTermNum;
        setNextTermNum((n) => n + 1);
        const terminal = {
          id: `${wb.activeBuildId}:${num}`,
          name: `bash ${num}`,
          buildId: wb.activeBuildId,
          forceNew: true,
        };
        setUserClosedAllByBuild((prev) => ({ ...prev, [wb.activeBuildId]: false }));
        setTerminals((prev) => [...prev, terminal]);
        setActiveTermId(terminal.id);
      }
    }
  }, [wb.terminalSessionNonce, wb.activeBuildId, nextTermNum]);

  // Isolate and clear terminal tabs on account switch or logout
  useEffect(() => {
    if (prevUserRef.current !== currentUserId) {
      prevUserRef.current = currentUserId;
      serverSessionMapRef.current = {};
      setTerminals([]);
      setActiveTermId(null);
      setUserClosedAllByBuild({});
      setHydratedBuilds({});
    }
  }, [currentUserId]);

  // Restore existing server sessions first, and ONLY auto-allocate a terminal when
  // the user opens the terminal panel on a workspace that actually has generated files
  // (lazy E2B allocation: empty projects, greetings, and clarification never spawn VMs).
  useEffect(() => {
    const buildId = wb.activeBuildId;
    if (!buildId || hidden || wb.activeBottomTab !== 'terminal') return;
    if (userClosedAllByBuild[buildId]) return;

    let cancelled = false;
    (async () => {
      let existingServerSessions = [];
      if (!hydratedBuilds[buildId]) {
        try {
          const data = await listTerminalSessionsRemote(buildId);
          existingServerSessions = Array.isArray(data?.sessions) ? data.sessions : [];
        } catch {
          existingServerSessions = [];
        }
        if (cancelled) return;
        setHydratedBuilds((prev) => ({ ...prev, [buildId]: true }));
      }

      setTerminals((current) => {
        const buildTerms = current.filter((term) => term.buildId === buildId);
        if (buildTerms.length > 0) {
          setActiveTermId((prev) =>
            buildTerms.some((t) => t.id === prev) ? prev : buildTerms[0].id
          );
          return current;
        }
        if (existingServerSessions.length > 0) {
          const restored = existingServerSessions.map((sess, idx) => {
            const tabId = `${buildId}:s-${sess.session_id.slice(-8)}`;
            serverSessionMapRef.current[tabId] = sess.session_id;
            return {
              id: tabId,
              name: `bash ${idx + 1}`,
              buildId,
              initialSessionId: sess.session_id,
              forceNew: false,
            };
          });
          setActiveTermId(restored[0].id);
          return [...current, ...restored];
        }
        // Lazy guard: do not auto-create an E2B VM for an empty workspace before code exists.
        if (wb.buildFiles.length === 0) {
          return current;
        }
        const id = `${buildId}:1`;
        setActiveTermId(id);
        return [...current, { id, name: 'bash 1', buildId, forceNew: false }];
      });
    })();

    return () => {
      cancelled = true;
    };
  }, [
    wb.activeBuildId,
    wb.activeBottomTab,
    wb.buildFiles.length,
    hidden,
    userClosedAllByBuild,
    hydratedBuilds,
  ]);

  // If the IDE triggers a Run command while all tabs were closed, open one tab automatically.
  useEffect(() => {
    const buildId = wb.activeBuildId;
    if (!buildId || !wb.pendingTerminalCommand?.command) return;
    setUserClosedAllByBuild((prev) => ({ ...prev, [buildId]: false }));
    setTerminals((current) => {
      if (current.some((term) => term.buildId === buildId)) return current;
      const id = `${buildId}:${nextTermNum}`;
      setNextTermNum((n) => n + 1);
      setActiveTermId(id);
      return [...current, { id, name: `bash ${nextTermNum}`, buildId }];
    });
  }, [wb.pendingTerminalCommand, wb.activeBuildId, nextTermNum]);

  const handleSessionBound = useCallback((tabId, serverSessionId) => {
    serverSessionMapRef.current[tabId] = serverSessionId;
  }, []);

  const handleAddTerminal = () => {
    const buildId = wb.activeBuildId;
    if (!buildId) return;
    const hasExisting = terminals.some((term) => term.buildId === buildId);
    const num = nextTermNum;
    setNextTermNum((n) => n + 1);
    const terminal = {
      id: `${buildId}:${num}`,
      name: `bash ${num}`,
      buildId,
      forceNew: hasExisting,
    };
    setUserClosedAllByBuild((prev) => ({ ...prev, [buildId]: false }));
    setTerminals((prev) => [...prev, terminal]);
    setActiveTermId(terminal.id);
    wb.setActiveBottomTab('terminal');
  };

  const handleCloseTerminal = (id) => {
    const closing = terminals.find((term) => term.id === id);
    if (!closing) return;

    // Explicitly terminate the backend persistent session when the user clicks Kill
    const serverSessionId = serverSessionMapRef.current[id] || closing.initialSessionId;
    if (serverSessionId) {
      delete serverSessionMapRef.current[id];
      deleteTerminalSessionRemote(closing.buildId, serverSessionId).catch(() => null);
    }
    try {
      sessionStorage.removeItem(`briefmind_term_sid_${closing.buildId}_${id}`);
    } catch {
      // ignore storage error
    }

    const remaining = terminals.filter((term) => term.id !== id);
    const sameBuild = remaining.filter((term) => term.buildId === closing.buildId);
    setTerminals(remaining);
    if (sameBuild.length === 0) {
      // Closing the last tab never spawns an unwanted replacement sandbox/VM.
      setUserClosedAllByBuild((prev) => ({ ...prev, [closing.buildId]: true }));
      if (activeTermId === id) setActiveTermId(null);
      return;
    }
    if (activeTermId === id) {
      setActiveTermId(sameBuild[sameBuild.length - 1].id);
    }
  };

  const intel = activeProjectId ? intelligenceByProject[activeProjectId] : null;
  const blockers = intel?.validation_gate?.blocking_reasons || [];
  const cycles = intel?.graph?.cycles || [];
  const problemCount = blockers.length + cycles.length;
  const mcpServers = capabilities?.mcp_servers || [];
  const currentTerminals = terminals.filter((term) => term.buildId === wb.activeBuildId);
  const visibleActiveTermId = currentTerminals.some((term) => term.id === activeTermId)
    ? activeTermId
    : currentTerminals[0]?.id || null;

  const handleProbeMcp = async () => {
    setProbingMcp(true);
    try {
      await probeMcpServersRemote(true);
      await loadCapabilities();
    } finally {
      setProbingMcp(false);
    }
  };

  return (
    <section
      style={{ height: maximized ? '55%' : `${wb.terminalHeight}px` }}
      className={`${
        hidden ? 'hidden' : 'flex'
      } shrink-0 flex-col border-t border-[var(--bm-border)] bg-[var(--bm-terminal)] text-[13.5px]`}
    >
      {/* Panel Header */}
      <div className="flex h-[38px] shrink-0 items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-3.5">
        <div className="flex h-full items-center gap-5">
          {TABS.filter((t) => t.id !== 'mcp' || wb.developerMode).map(({ id, label }) => {
            const active = wb.activeBottomTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => wb.setActiveBottomTab(id)}
                className={`flex h-full items-center gap-2 border-b-2 text-[12px] font-semibold tracking-[0.07em] transition-colors ${
                  active
                    ? 'border-[var(--bm-accent)] text-[var(--bm-text-bright)]'
                    : 'border-transparent text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)]'
                }`}
              >
                {label}
                {id === 'problems' && problemCount > 0 && (
                  <span className="rounded-full bg-[var(--bm-hover)] px-1.5 py-0.5 font-mono text-[11px] leading-none text-amber-400">
                    {problemCount}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-1.5">
          {wb.activeBottomTab === 'terminal' && wb.activeBuildId && (
            <>
              <button
                type="button"
                onClick={() => wb.setManageTerminalsOpen(true)}
                title="Manage active and detached terminal sessions across workspaces"
                className="flex items-center gap-1.5 rounded-[6px] px-2 py-1 text-[12px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
              >
                <span className="hidden sm:inline">Manage Sessions</span>
              </button>
              <button
                type="button"
                onClick={handleAddTerminal}
                title="New Terminal"
                className="flex items-center gap-1.5 rounded-[6px] px-2 py-1 text-[12.5px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
              >
                <Plus className="h-4 w-4" />
                <span className="hidden sm:inline">New Terminal</span>
              </button>
            </>
          )}
          {wb.activeBottomTab === 'output' && wb.activeBuildId && (
            <a
              href={getAgentProjectZipUrl(wb.activeBuildId)}
              className="flex items-center gap-1.5 rounded-[6px] px-2.5 py-1 text-[12.5px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <Download className="h-3.5 w-3.5" />
              ZIP
            </a>
          )}
          {wb.activeBottomTab === 'mcp' && (
            <button
              type="button"
              disabled={probingMcp}
              onClick={handleProbeMcp}
              className="flex items-center gap-1.5 rounded-[6px] px-2.5 py-1 text-[12.5px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${probingMcp ? 'animate-spin' : ''}`} />
              Probe MCP
            </button>
          )}
          <button
            type="button"
            onClick={() => setMaximized((v) => !v)}
            title={maximized ? 'Restore height' : 'Maximize panel'}
            className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            {maximized ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={() => wb.toggleTerminal()}
            title="Hide panel (keeps live shells running)"
            className="rounded-[6px] p-1.5 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Terminals stay mounted via stable tab IDs so hiding/switching never kills live PTYs */}
      <div
        className={`min-h-0 flex-1 ${
          wb.activeBottomTab === 'terminal' ? 'flex' : 'hidden'
        }`}
      >
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
          {/* Mount ONLY current build's terminals: hiding the bottom panel preserves live PTYs,
              while switching projects detaches previous project sockets cleanly without accumulating active VMs. */}
          {currentTerminals.map((term) => {
            const isActive = term.id === visibleActiveTermId;
            return (
              <div
                key={term.id}
                className={isActive ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}
              >
                <Suspense fallback={<span role="status">Opening terminal…</span>}>
                  <BuildTerminal
                    buildId={term.buildId}
                    tabId={term.id}
                    initialSessionId={term.initialSessionId || null}
                    forceNew={Boolean(term.forceNew)}
                    fullHeight
                    isActive={isActive}
                    isVisible={!hidden && wb.activeBottomTab === 'terminal'}
                    onSessionBound={handleSessionBound}
                  />
                </Suspense>
              </div>
            );
          })}
          {!wb.activeBuildId && (
            <div className="flex flex-1 items-center justify-center p-5 text-[13.5px] text-[var(--bm-text-muted)]">
              Select or create a project to initialize a scoped workspace terminal.
            </div>
          )}
          {wb.activeBuildId && currentTerminals.length === 0 && (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-5 text-[13.5px] text-[var(--bm-text-muted)]">
              <span>No active terminal sessions in this workspace.</span>
              <button
                type="button"
                onClick={handleAddTerminal}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--bm-accent)] px-3.5 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--bm-accent-hover)]"
              >
                <Plus className="h-4 w-4" />
                Open Terminal
              </button>
            </div>
          )}
        </div>

        {wb.activeBuildId && currentTerminals.length > 0 && (
          <aside className="flex w-40 shrink-0 flex-col border-l border-[var(--bm-border)] bg-[var(--bm-sidebar)] p-1.5 text-[13px]">
            {currentTerminals.map((term) => {
              const active = term.id === visibleActiveTermId;
              return (
                <div
                  key={term.id}
                  onClick={() => setActiveTermId(term.id)}
                  className={`group flex cursor-pointer items-center justify-between rounded-[6px] px-2.5 py-1.5 transition-colors ${
                    active
                      ? 'bg-[var(--bm-active-row)] font-medium text-[var(--bm-text-bright)]'
                      : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
                  }`}
                >
                  <span className="flex items-center gap-2 truncate">
                    <Terminal className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">{term.name}</span>
                  </span>
                  <button
                    type="button"
                    title="Kill terminal session"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleCloseTerminal(term.id);
                    }}
                    className="hidden rounded p-0.5 text-[var(--bm-text-muted)] hover:text-rose-400 group-hover:inline-flex"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              );
            })}
          </aside>
        )}
      </div>

      {/* Output & Pipeline Logs */}
      {wb.activeBottomTab === 'output' && (
        <div className="min-h-0 flex-1 overflow-y-auto p-3.5 font-mono text-[13px] leading-relaxed text-[var(--bm-text-secondary)] space-y-1.5">
          {wb.pipelineEvents.length === 0 && !(wb.runtimeStatus?.logs?.length > 0) ? (
            <div className="text-[var(--bm-text-muted)]">
              No pipeline or runtime output recorded yet.
            </div>
          ) : (
            <>
              {wb.pipelineEvents.map((ev, i) => (
                <div key={`ev-${i}`} className="flex gap-2">
                  <span className="text-[var(--bm-accent)]">[{ev.type || 'event'}]</span>
                  <span className="text-[var(--bm-text)]">
                    {ev.message || JSON.stringify(ev)}
                  </span>
                </div>
              ))}
              {(wb.runtimeStatus?.logs || []).map((line, i) => (
                <div key={`log-${i}`} className="whitespace-pre-wrap text-[var(--bm-text)]">
                  {line}
                </div>
              ))}
            </>
          )}
        </div>
      )}

      {/* Problems */}
      {wb.activeBottomTab === 'problems' && (
        <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-2">
          {problemCount === 0 ? (
            <div className="px-1 text-[13.5px] text-[var(--bm-text-muted)]">
              No readiness blockers or requirement graph cycles detected.
            </div>
          ) : (
            <>
              {blockers.map((reason, idx) => (
                <div
                  key={`b-${idx}`}
                  className="flex items-start gap-2.5 rounded-lg border border-amber-500/25 bg-amber-500/8 px-3 py-2 text-[13px] text-amber-300"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{reason}</span>
                </div>
              ))}
              {cycles.map((cycle, idx) => (
                <div
                  key={`c-${idx}`}
                  className="flex items-start gap-2.5 rounded-lg border border-rose-500/25 bg-rose-500/8 px-3 py-2 text-[13px] text-rose-300"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>Requirement dependency cycle: {cycle.join(' → ')}</span>
                </div>
              ))}
            </>
          )}
        </div>
      )}

      {/* MCP Activity */}
      {wb.activeBottomTab === 'mcp' && (
        <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-2.5">
          {mcpServers.length === 0 ? (
            <div className="text-[13.5px] text-[var(--bm-text-muted)]">
              No MCP server probes recorded yet. Click Probe MCP to inspect live tool manifests.
            </div>
          ) : (
            mcpServers.map((srv) => (
              <div
                key={srv.name}
                className="rounded-lg border border-[var(--bm-border)] bg-[var(--bm-panel)] px-3.5 py-2.5"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[13px] font-semibold text-[var(--bm-text-bright)]">
                    {srv.name}
                  </span>
                  <span
                    className={`font-mono text-[11.5px] font-semibold uppercase ${
                      srv.status === 'connected' ? 'text-emerald-400' : 'text-amber-400'
                    }`}
                  >
                    {srv.status}
                  </span>
                </div>
                {srv.tools?.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {srv.tools.map((tool) => (
                      <span
                        key={tool}
                        className="rounded-md bg-[var(--bm-editor)] px-2 py-0.5 font-mono text-[11.5px] text-[var(--bm-text-secondary)]"
                      >
                        {tool}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </section>
  );
}
