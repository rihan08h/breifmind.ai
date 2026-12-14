import { useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import {
  cleanupUserTerminalSessionsRemote,
  createBuildTerminalAccessRemote,
  getBuildTerminalWsUrl,
  getLocalClientId,
  syncTerminalWorkspaceRemote,
} from '../services/api';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

const HEARTBEAT_MS = 20000;
const PONG_TIMEOUT_MS = 12000;
const RECONNECT_DELAYS_MS = [1000, 2000, 4000, 8000];
const TERMINAL_STOP_CLOSE_CODES = new Set([1008, 4000, 4401, 4403, 4429]);

function terminalSessionStorageKey(buildId, tabId) {
  return `briefmind_term_sid_${buildId}_${tabId || 'default'}`;
}

function readStoredSessionId(buildId, tabId) {
  try {
    return sessionStorage.getItem(terminalSessionStorageKey(buildId, tabId)) || null;
  } catch {
    return null;
  }
}

function writeStoredSessionId(buildId, tabId, sessionId) {
  try {
    const key = terminalSessionStorageKey(buildId, tabId);
    if (sessionId) {
      sessionStorage.setItem(key, sessionId);
    } else {
      sessionStorage.removeItem(key);
    }
  } catch {
    // Ignore sessionStorage errors
  }
}

function describeCloseReason(code, reason) {
  if (reason) return `${reason} (code ${code})`;
  switch (code) {
    case 1000:
      return 'Session closed normally (1000).';
    case 1006:
      return 'Connection dropped unexpectedly (1006 — network, proxy idle timeout, or backend restart).';
    case 1008:
      return 'Terminal runtime blocked by isolation policy (1008).';
    case 1011:
      return 'Backend terminal runtime encountered an internal error (1011).';
    case 4000:
      return 'Session attached from another window or tab (4000).';
    case 4401:
      return 'Terminal authentication ticket expired or invalid (4401).';
    case 4403:
      return 'Access denied for this workspace or origin (4403).';
    case 4429:
      return 'Active terminal session quota reached (4429).';
    default:
      return `Connection closed (code ${code}).`;
  }
}

export default function BuildTerminal({
  buildId,
  tabId,
  initialSessionId = null,
  forceNew = false,
  fullHeight = false,
  isActive = true,
  isVisible = true,
  onSessionBound = null,
}) {
  const containerRef = useRef(null);
  const termRef = useRef(null);
  const fitRef = useRef(null);
  const wsRef = useRef(null);
  const sessionIdRef = useRef(initialSessionId || readStoredSessionId(buildId, tabId));
  const forceNewRef = useRef(Boolean(forceNew && !initialSessionId && !readStoredSessionId(buildId, tabId)));
  const lastSeqRef = useRef(0);
  const isReadyRef = useRef(false);
  const intentionalCloseRef = useRef(false);
  const reconnectAttemptRef = useRef(0);
  const reconnectTimerRef = useRef(null);
  const heartbeatTimerRef = useRef(null);
  const pongTimerRef = useRef(null);

  const [status, setStatus] = useState('connecting');
  const [runtimeKind, setRuntimeKind] = useState('');
  const [statusDetail, setStatusDetail] = useState('');
  const [quotaInfo, setQuotaInfo] = useState(null);
  const [sessionUsage, setSessionUsage] = useState(null);
  const [cleaningUp, setCleaningUp] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [manualNonce, setManualNonce] = useState(0);

  const pendingTerminalCommand = useWorkbenchStore((s) => s.pendingTerminalCommand);
  const clearPendingTerminalCommand = useWorkbenchStore(
    (s) => s.clearPendingTerminalCommand
  );
  const setManageTerminalsOpen = useWorkbenchStore((s) => s.setManageTerminalsOpen);
  const editorFontSize = useWorkbenchStore((s) => s.editorFontSize || 14);
  const theme = useWorkbenchStore((s) => s.theme);

  const sendJson = (payload) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  };

  const sendResize = () => {
    const term = termRef.current;
    if (term && isReadyRef.current && term.cols && term.rows) {
      sendJson({ type: 'resize', cols: term.cols, rows: term.rows });
    }
  };

  const safeFit = () => {
    try {
      if (fitRef.current && containerRef.current && containerRef.current.offsetWidth > 0) {
        fitRef.current.fit();
        sendResize();
      }
    } catch {
      // Ignore fit during hidden/unmount transitions
    }
  };

  useEffect(() => {
    if (termRef.current) {
      termRef.current.options.fontSize = editorFontSize;
      termRef.current.options.theme =
        theme === 'light'
          ? {
              background: '#FFFFFF',
              foreground: '#1F2430',
              cursor: '#2563EB',
              green: '#15803D',
              cyan: '#2563EB',
              red: '#DC2626',
            }
          : {
              background: '#141519',
              foreground: '#D6DAE4',
              cursor: '#6B9BFF',
              green: '#4ADE80',
              cyan: '#5B93FF',
              red: '#F87171',
            };
    }
  }, [editorFontSize, theme]);

  // Refit & focus cleanly whenever the panel is unhidden or this tab becomes active
  useEffect(() => {
    if (isActive && isVisible) {
      requestAnimationFrame(() => {
        safeFit();
        termRef.current?.focus();
      });
    }
  }, [isActive, isVisible]);

  useEffect(() => {
    if (!buildId || !containerRef.current) return undefined;

    intentionalCloseRef.current = false;
    isReadyRef.current = false;
    setStatus('connecting');
    setStatusDetail('');
    setQuotaInfo(null);
    if (!sessionIdRef.current) {
      sessionIdRef.current = initialSessionId || readStoredSessionId(buildId, tabId);
    }

    const isLight = useWorkbenchStore.getState().theme === 'light';
    const term = new Terminal({
      cursorBlink: true,
      convertEol: true,
      scrollback: 3000,
      fontSize: useWorkbenchStore.getState().editorFontSize || 14,
      lineHeight: 1.35,
      fontFamily: "'JetBrains Mono', 'Cascadia Code', Consolas, ui-monospace, monospace",
      theme: isLight
        ? {
            background: '#FFFFFF',
            foreground: '#1F2430',
            cursor: '#2563EB',
            green: '#15803D',
            cyan: '#2563EB',
            red: '#DC2626',
          }
        : {
            background: '#141519',
            foreground: '#D6DAE4',
            cursor: '#6B9BFF',
            green: '#4ADE80',
            cyan: '#5B93FF',
            red: '#F87171',
          },
    });
    termRef.current = term;
    const fitAddon = new FitAddon();
    fitRef.current = fitAddon;
    term.loadAddon(fitAddon);
    term.open(containerRef.current);

    requestAnimationFrame(() => {
      safeFit();
      if (isActive && isVisible) term.focus();
    });

    const resizeObserver = new ResizeObserver(safeFit);
    resizeObserver.observe(containerRef.current);

    const clearTimers = () => {
      if (reconnectTimerRef.current) {
        window.clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      if (heartbeatTimerRef.current) {
        window.clearInterval(heartbeatTimerRef.current);
        heartbeatTimerRef.current = null;
      }
      if (pongTimerRef.current) {
        window.clearTimeout(pongTimerRef.current);
        pongTimerRef.current = null;
      }
    };

    let disposed = false;

    const scheduleReconnect = (reasonText) => {
      if (disposed || intentionalCloseRef.current) return;
      const idx = Math.min(reconnectAttemptRef.current, RECONNECT_DELAYS_MS.length - 1);
      const baseDelay = RECONNECT_DELAYS_MS[idx];
      const jitter = Math.floor(Math.random() * 350);
      reconnectAttemptRef.current += 1;
      setStatus('reconnecting');
      setStatusDetail(`${reasonText} Retrying in ${Math.round((baseDelay + jitter) / 1000)}s...`);
      reconnectTimerRef.current = window.setTimeout(() => {
        if (!disposed && !intentionalCloseRef.current) {
          void connect();
        }
      }, baseDelay + jitter);
    };

    const startHeartbeat = () => {
      if (heartbeatTimerRef.current) window.clearInterval(heartbeatTimerRef.current);
      heartbeatTimerRef.current = window.setInterval(() => {
        if (disposed || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
        sendJson({ type: 'ping', ts: Date.now() });
        if (pongTimerRef.current) window.clearTimeout(pongTimerRef.current);
        pongTimerRef.current = window.setTimeout(() => {
          // Missed pong: force clean close so auto-reconnect reattaches with a fresh ticket
          try {
            wsRef.current?.close(4008, 'Heartbeat timeout');
          } catch {
            // Ignore close errors
          }
        }, PONG_TIMEOUT_MS);
      }, HEARTBEAT_MS);
    };

    const connect = async () => {
      if (disposed || intentionalCloseRef.current) return;
      clearTimers();
      isReadyRef.current = false;
      setStatus(reconnectAttemptRef.current > 0 ? 'reconnecting' : 'connecting');

      let ticket = null;
      try {
        const res = await createBuildTerminalAccessRemote(buildId);
        ticket = res?.ticket || '';
      } catch (error) {
        if (disposed) return;
        const httpStatus = error?.response?.status;
        const detail = error?.response?.data?.detail || error.message;
        if (httpStatus === 401 || httpStatus === 403 || httpStatus === 404) {
          setStatus('error');
          setStatusDetail(detail);
          term.writeln(`\r\n\x1b[31m[Terminal access denied (${httpStatus}): ${detail}]\x1b[0m`);
          return;
        }
        scheduleReconnect(`Ticket request failed (${detail}).`);
        return;
      }

      if (disposed || intentionalCloseRef.current) return;
      const wsUrl = getBuildTerminalWsUrl(buildId, null, { protocol: 'v2' });
      let ws;
      try {
        ws = new WebSocket(wsUrl);
      } catch (err) {
        scheduleReconnect(`WebSocket init error: ${err.message}.`);
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed) {
          ws.close(1000, 'Component unmounted');
          return;
        }
        setStatus('authenticating');
        safeFit();
        ws.send(
          JSON.stringify({
            type: 'auth',
            ticket: ticket || '',
            client_id: getLocalClientId() || undefined,
            session_id: sessionIdRef.current || undefined,
            force_new: Boolean(forceNewRef.current && !sessionIdRef.current),
            last_seq: lastSeqRef.current || 0,
            cols: term.cols || 120,
            rows: term.rows || 28,
          })
        );
      };

      ws.onmessage = (event) => {
        if (disposed || typeof event.data !== 'string') return;
        let msg;
        try {
          msg = JSON.parse(event.data);
        } catch {
          term.write(event.data);
          return;
        }

        switch (msg.type) {
          case 'ready': {
            reconnectAttemptRef.current = 0;
            isReadyRef.current = true;
            forceNewRef.current = false;
            sessionIdRef.current = msg.session_id || sessionIdRef.current;
            if (sessionIdRef.current) {
              writeStoredSessionId(buildId, tabId, sessionIdRef.current);
            }
            if (typeof msg.seq === 'number' && !msg.reattached) {
              lastSeqRef.current = 0; // The initial replay includes the first shell prompt.
            }
            if (typeof msg.active_count === 'number' && typeof msg.max_sessions === 'number') {
              setSessionUsage({ active: msg.active_count, max: msg.max_sessions });
            }
            setQuotaInfo(null);
            setRuntimeKind(msg.runtime_kind || '');
            setStatus('ready');
            setStatusDetail('');
            if (onSessionBound && sessionIdRef.current) {
              onSessionBound(tabId, sessionIdRef.current);
            }
            if (msg.banner && !msg.reattached) {
              term.write(msg.banner);
            } else if (msg.reattached) {
              term.writeln(
                `\r\n\x1b[36m[Reconnected to live shell ${String(msg.session_id || '').slice(0, 11)}]\x1b[0m`
              );
            }
            startHeartbeat();
            safeFit();
            if (isActive && isVisible) term.focus();
            break;
          }
          case 'replay': {
            const chunks = Array.isArray(msg.chunks) ? msg.chunks : [];
            for (const chunk of chunks) {
              if (typeof chunk.seq === 'number' && chunk.seq > lastSeqRef.current) {
                lastSeqRef.current = chunk.seq;
                if (chunk.data) term.write(chunk.data);
              }
            }
            break;
          }
          case 'output': {
            if (typeof msg.seq === 'number') {
              if (msg.seq <= lastSeqRef.current) break;
              lastSeqRef.current = msg.seq;
            }
            if (msg.data) term.write(msg.data);
            break;
          }
          case 'pong': {
            if (pongTimerRef.current) {
              window.clearTimeout(pongTimerRef.current);
              pongTimerRef.current = null;
            }
            break;
          }
          case 'expired': {
            sessionIdRef.current = null;
            writeStoredSessionId(buildId, tabId, null);
            lastSeqRef.current = 0;
            term.writeln(`\r\n\x1b[33m[${msg.message || 'Previous terminal process ended.'}]\x1b[0m`);
            break;
          }
          case 'synced': {
            term.writeln(
              `\r\n\x1b[90m[Workspace synced · rev ${msg.revision_hash || 'ok'}]\x1b[0m`
            );
            break;
          }
          case 'superseded': {
            intentionalCloseRef.current = true;
            setStatus('closed');
            setStatusDetail(msg.reason || 'Attached in another tab.');
            term.writeln(`\r\n\x1b[33m[${msg.reason || 'Attached in another tab.'}]\x1b[0m`);
            break;
          }
          case 'exit': {
            isReadyRef.current = false;
            sessionIdRef.current = null;
            writeStoredSessionId(buildId, tabId, null);
            lastSeqRef.current = 0;
            intentionalCloseRef.current = true;
            setStatus('closed');
            setStatusDetail(`Shell exited (${msg.code ?? 0}).`);
            term.writeln(`\r\n\x1b[90m[Shell process exited (${msg.code ?? 0}). Click New/Restart to open a fresh shell.]\x1b[0m`);
            break;
          }
          case 'error': {
            setStatusDetail(msg.message || 'Terminal error');
            if (msg.code === 4429) {
              setQuotaInfo({
                active_count: msg.active_count ?? 6,
                max_sessions: msg.max_sessions ?? 6,
                detached_count: msg.detached_count ?? 0,
                message: msg.message || 'Active terminal session limit reached.',
              });
              setSessionUsage({
                active: msg.active_count ?? 6,
                max: msg.max_sessions ?? 6,
              });
            }
            term.writeln(`\r\n\x1b[31m[Terminal error: ${msg.message || 'unknown'}]\x1b[0m`);
            break;
          }
          default:
            break;
        }
      };

      ws.onerror = () => {
        // Real diagnostics come from onclose(code, reason); avoid misleading generic errors.
      };

      ws.onclose = (event) => {
        if (wsRef.current === ws) {
          wsRef.current = null;
        }
        clearTimers();
        isReadyRef.current = false;
        if (disposed || intentionalCloseRef.current) return;

        const desc = describeCloseReason(event.code, event.reason);
        if (TERMINAL_STOP_CLOSE_CODES.has(event.code)) {
          setStatus('error');
          setStatusDetail(desc);
          if (event.code === 4429) {
            setQuotaInfo((prev) => prev || {
              active_count: 6,
              max_sessions: 6,
              detached_count: 0,
              message: desc,
            });
          }
          term.writeln(`\r\n\x1b[31m[${desc}]\x1b[0m`);
          return;
        }
        scheduleReconnect(desc);
      };
    };

    void connect();

    const dataDisposable = term.onData((data) => {
      if (isReadyRef.current) {
        sendJson({ type: 'input', data });
      }
    });

    const onOnline = () => {
      if (!disposed && !isReadyRef.current && !intentionalCloseRef.current) {
        reconnectAttemptRef.current = 0;
        void connect();
      }
    };

    window.addEventListener('resize', safeFit);
    window.addEventListener('online', onOnline);

    return () => {
      disposed = true;
      intentionalCloseRef.current = true;
      clearTimers();
      window.removeEventListener('resize', safeFit);
      window.removeEventListener('online', onOnline);
      resizeObserver.disconnect();
      dataDisposable.dispose();
      try {
        wsRef.current?.close(1000, 'Terminal unmounted');
      } catch {
        // Ignore close errors
      }
      wsRef.current = null;
      term.dispose();
      termRef.current = null;
      fitRef.current = null;
    };
  }, [buildId, manualNonce]);

  // Execute explicit IDE Run commands ONLY when this exact tab is active and ready.
  // Never re-send an ambiguous command after a disconnect.
  useEffect(() => {
    if (!isActive || !isVisible || !pendingTerminalCommand?.command) return;
    if (status === 'ready' && isReadyRef.current) {
      const cmd = pendingTerminalCommand.command;
      clearPendingTerminalCommand();
      sendJson({ type: 'input', data: `${cmd}\r` });
      termRef.current?.focus();
    }
  }, [isActive, isVisible, pendingTerminalCommand, status, clearPendingTerminalCommand]);

  const handleSyncFiles = async (e) => {
    e.stopPropagation();
    if (!buildId || syncing) return;
    setSyncing(true);
    try {
      if (isReadyRef.current) {
        sendJson({ type: 'sync' });
      } else {
        await syncTerminalWorkspaceRemote(buildId);
      }
    } finally {
      setSyncing(false);
    }
  };

  const handleRestartOrReconnect = (e) => {
    e.stopPropagation();
    reconnectAttemptRef.current = 0;
    setQuotaInfo(null);
    if (status === 'closed' || status === 'error') {
      sessionIdRef.current = null;
      writeStoredSessionId(buildId, tabId, null);
      lastSeqRef.current = 0;
    }
    setManualNonce((n) => n + 1);
  };

  const handleCleanupDetachedAndRetry = async (e) => {
    e.stopPropagation();
    if (cleaningUp) return;
    setCleaningUp(true);
    try {
      await cleanupUserTerminalSessionsRemote(true);
      setQuotaInfo(null);
      reconnectAttemptRef.current = 0;
      setManualNonce((n) => n + 1);
    } finally {
      setCleaningUp(false);
    }
  };

  const badgeClass =
    status === 'ready'
      ? 'bg-emerald-500/20 text-emerald-400'
      : status === 'reconnecting' || status === 'connecting' || status === 'authenticating'
        ? 'bg-amber-500/20 text-amber-300'
        : status === 'error'
          ? 'bg-rose-500/20 text-rose-400'
          : 'bg-[var(--bm-hover)] text-[var(--bm-text-secondary)]';

  return (
    <div
      onClick={() => termRef.current?.focus()}
      className={`flex flex-col bg-[var(--bm-terminal)] ${
        fullHeight ? 'min-h-0 flex-1' : 'h-60 border-t border-[var(--bm-border)]'
      }`}
    >
      <div className="flex h-[32px] shrink-0 items-center justify-between gap-2 border-b border-[var(--bm-border)] px-3.5 text-[12px] text-[var(--bm-text-muted)]">
        <div className="flex min-w-0 items-center gap-2 truncate">
          <span className="truncate font-mono">
            shell · {buildId}
            {runtimeKind ? ` (${runtimeKind})` : ''}
          </span>
          {statusDetail && (
            <span className="truncate text-[11px] text-amber-300/90" title={statusDetail}>
              — {statusDetail}
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {sessionUsage && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setManageTerminalsOpen(true);
              }}
              className="rounded-md border border-[var(--bm-border)] bg-[var(--bm-panel)] px-2 py-0.5 font-mono text-[11px] text-[var(--bm-text-secondary)] hover:border-[var(--bm-accent)] hover:text-[var(--bm-text-bright)]"
              title="Manage active and detached terminal sessions"
            >
              {sessionUsage.active}/{sessionUsage.max} sessions
            </button>
          )}
          <button
            type="button"
            disabled={syncing}
            onClick={handleSyncFiles}
            className="rounded-md bg-[var(--bm-hover)] px-2 py-0.5 text-[11px] font-medium text-[var(--bm-text-secondary)] hover:bg-[var(--bm-border-strong)] hover:text-[var(--bm-text-bright)] disabled:opacity-40"
            title="Sync files between Editor/Explorer and active terminal sandbox"
          >
            {syncing ? 'Syncing…' : 'Sync'}
          </button>
          <button
            type="button"
            onClick={handleRestartOrReconnect}
            className="rounded-md bg-[var(--bm-hover)] px-2 py-0.5 text-[11px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-border-strong)]"
            title="Reconnect to live shell or start fresh if exited"
          >
            {status === 'ready' ? 'Reconnect' : 'Retry'}
          </button>
          <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${badgeClass}`}>
            {status}
          </span>
        </div>
      </div>
      {quotaInfo && (
        <div
          onClick={(e) => e.stopPropagation()}
          className="flex flex-wrap items-center justify-between gap-2 border-b border-rose-500/30 bg-rose-500/10 px-3.5 py-2 text-[12px] text-rose-200"
        >
          <div className="min-w-0">
            <span className="font-semibold text-rose-300">
              Terminal limit reached ({quotaInfo.active_count}/{quotaInfo.max_sessions} active
              {quotaInfo.detached_count > 0 ? `, ${quotaInfo.detached_count} detached` : ''})
            </span>
            <span className="ml-2 text-rose-200/85">
              Auto-retry paused. Close unused terminals or clean up detached sessions to continue.
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => setManageTerminalsOpen(true)}
              className="rounded-md bg-rose-500/25 px-2.5 py-1 text-[11.5px] font-semibold text-white hover:bg-rose-500/40"
            >
              Manage Terminals
            </button>
            <button
              type="button"
              disabled={cleaningUp}
              onClick={handleCleanupDetachedAndRetry}
              className="rounded-md border border-amber-400/40 bg-amber-500/15 px-2.5 py-1 text-[11.5px] font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
            >
              {cleaningUp ? 'Cleaning…' : 'Clean Unused & Retry'}
            </button>
          </div>
        </div>
      )}
      <div ref={containerRef} className="min-h-0 flex-1 overflow-hidden p-2.5" />
    </div>
  );
}
