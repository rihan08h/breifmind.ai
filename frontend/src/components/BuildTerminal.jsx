import { useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import {
  createBuildTerminalAccessRemote,
  getBuildTerminalWsUrl,
} from '../services/api';
import { useWorkbenchStore } from '../store/useWorkbenchStore';

export default function BuildTerminal({ buildId, fullHeight = false, isActive = true }) {
  const containerRef = useRef(null);
  const termRef = useRef(null);
  const wsRef = useRef(null);
  const [status, setStatus] = useState('connecting');
  const [sessionKey, setSessionKey] = useState(0);
  const pendingTerminalCommand = useWorkbenchStore((s) => s.pendingTerminalCommand);
  const clearPendingTerminalCommand = useWorkbenchStore(
    (s) => s.clearPendingTerminalCommand
  );

  useEffect(() => {
    if (!buildId || !containerRef.current) return undefined;

    setStatus('connecting');
    const term = new Terminal({
      cursorBlink: true,
      convertEol: true,
      fontSize: 13,
      fontFamily: 'Consolas, "Cascadia Code", ui-monospace, SFMono-Regular, Menlo, monospace',
      theme: {
        background: '#181818',
        foreground: '#CCCCCC',
        cursor: '#E8EAED',
        green: '#4ADE80',
        cyan: '#4F8FF7',
        red: '#F87171',
      },
    });
    termRef.current = term;
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(containerRef.current);

    const safeFit = () => {
      try {
        fitAddon.fit();
      } catch {
        // Ignore fit during hidden/unmount transitions
      }
    };
    requestAnimationFrame(() => {
      safeFit();
      term.focus();
    });

    const resizeObserver = new ResizeObserver(safeFit);
    resizeObserver.observe(containerRef.current);

    let ws = null;
    let cancelled = false;
    const connect = async () => {
      try {
        const { ticket } = await createBuildTerminalAccessRemote(buildId);
        if (cancelled) return;
        ws = new WebSocket(getBuildTerminalWsUrl(buildId, ticket));
        wsRef.current = ws;
        ws.onopen = () => {
          setStatus('connected');
          safeFit();
          term.focus();
        };
        ws.onmessage = (event) => {
          if (typeof event.data === 'string') {
            term.write(event.data);
          }
        };
        ws.onerror = () => {
          setStatus('error');
          term.writeln('\r\n\x1b[31m[WebSocket error — verify backend connectivity]\x1b[0m');
        };
        ws.onclose = () => {
          setStatus('closed');
        };
      } catch (error) {
        setStatus('error');
        term.writeln(`\r\n\x1b[31m[Terminal access failed: ${error?.response?.data?.detail || error.message}]\x1b[0m`);
      }
    };
    void connect();

    const dataDisposable = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(data);
      }
    });

    window.addEventListener('resize', safeFit);

    return () => {
      window.removeEventListener('resize', safeFit);
      resizeObserver.disconnect();
      dataDisposable.dispose();
      cancelled = true;
      ws?.close();
      wsRef.current = null;
      term.dispose();
      termRef.current = null;
    };
  }, [buildId, sessionKey]);

  useEffect(() => {
    if (!isActive || !pendingTerminalCommand?.command) return;
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(`${pendingTerminalCommand.command}\r`);
      clearPendingTerminalCommand();
      termRef.current?.focus();
    }
  }, [isActive, pendingTerminalCommand, status, clearPendingTerminalCommand]);

  return (
    <div
      onClick={() => termRef.current?.focus()}
      className={`flex flex-col bg-[#181818] ${
        fullHeight ? 'min-h-0 flex-1' : 'h-60 border-t border-[var(--bm-border)]'
      }`}
    >
      <div className="flex h-6 shrink-0 items-center justify-between border-b border-[var(--bm-border)] px-3 text-[10.5px] text-[var(--bm-text-muted)]">
        <span className="truncate font-mono">
          shell · {buildId}
        </span>
        <div className="flex items-center gap-2">
          {status !== 'connected' && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setSessionKey((k) => k + 1);
              }}
              className="rounded bg-slate-700 px-2 py-0.5 text-[10px] font-medium text-white hover:bg-slate-600"
            >
              Reconnect
            </button>
          )}
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
              status === 'connected'
                ? 'bg-emerald-500/20 text-emerald-300'
                : status === 'error'
                  ? 'bg-rose-500/20 text-rose-300'
                  : 'bg-slate-700 text-slate-300'
            }`}
          >
            {status}
          </span>
        </div>
      </div>
      <div ref={containerRef} className="min-h-0 flex-1 overflow-hidden p-2" />
    </div>
  );
}
